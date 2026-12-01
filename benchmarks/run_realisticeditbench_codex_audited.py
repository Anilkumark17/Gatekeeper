"""Validate RealisticEditBench repair tasks and optionally compare Codex workflows."""

from __future__ import annotations

import argparse
import fcntl
import json
import re
import shutil
import subprocess
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from benchmarks.evaluator.isolation import SANDBOX
from benchmarks.evaluator.realistic_codex import (
    DEFAULT_EFFORT,
    DEFAULT_MODEL,
    Codex,
    candidate_edit,
    stage_usage,
    wrapped_proposal,
)
from benchmarks.evaluator.realistic_workflows import gatekeeper_stage
from benchmarks.run_realisticeditbench_codex import ARMS, UNIQUE_REPO_CASES
from benchmarks.run_realisticeditbench_parallel import (
    LENGTHS,
    PASS,
    XFAIL,
    advance_prefix,
    build_test_artifacts,
    case_metadata,
    check_project,
    fetch_seed,
    prepare_test_environment,
    resolve_selectors,
    score,
    selectors,
    source_package,
    supported_sources,
    task_prompt,
)
from benchmarks.run_synthetic_parallel import archive_interrupted
from benchmarks.run_synthetic_pipeline import REPO_ROOT, write_json, write_text

# isort: split
from gatekeeper_graph.failure import workflow, workspace
from gatekeeper_graph.memory.graph import Memory

ALTERNATE_CASES = {
    3: ("sphinx-doc__sphinx-pull-13391", "sympy__sympy-pull-28613"),
    4: ("django__django-pull-18979", "pydata__xarray-pull-10370"),
    5: ("matplotlib__matplotlib-pull-29388", "scikit-learn__scikit-learn-pull-31094"),
    6: ("astropy__astropy-pull-17800", "django__django-pull-19602"),
}


def dataset(directory: Path):
    for length in LENGTHS:
        path = directory / f"len_{length}.json"
        yield from json.loads(path.read_text(encoding="utf-8"))


def inventory(cases):
    rows = {}
    for case in cases:
        row = rows.setdefault(case["repo"], {"cases": 0, "compatible": []})
        row["cases"] += 1
        if compatible(case):
            row["compatible"].append(case["instance_id"])
    return rows


def compatible(case):
    key, commit = case["instance_id"], case["base_commit"]
    return (
        re.fullmatch(r"[\w.-]+-pull-\d+", key)
        and re.fullmatch(r"[a-f0-9]{40}", commit)
        and supported_sources(case)
        and all(case[field] for field in ("test_patch", "fail_to_pass", "pass_to_pass"))
        and len(case["stages"]) == case["num_stages"]
    )


@contextmanager
def checkout(parent, inputs, case, prefix):
    with TemporaryDirectory(prefix="checkout-", dir=parent) as temporary:
        root = Path(temporary) / "workspace"
        shutil.copytree(inputs / case["instance_id"], root, symlinks=True)
        for index in range(prefix):
            advance_prefix(root, case, index)
        yield root


def complete(run, nodes):
    """Require a receipt from each selected test, including setup and teardown."""
    collected = run["collected"]
    tests = run["tests"]
    return (
        run["status"] in {"passed", "failed"}
        and len(collected) == len(nodes)
        and set(nodes) == set(collected) == set(tests)
        and all(
            "setup" in phase
            and "teardown" in phase
            and (phase["setup"] != "passed" or "call" in phase)
            for phase in tests.values()
        )
    )


def suite_verdict(run, nodes, expected):
    return score(run, nodes, expected) if complete(run, nodes) else None


def syntax_errors(root, files):
    errors = []
    for name in files:
        path = root / name
        if path.is_file() and path.suffix == ".py":
            try:
                compile(path.read_bytes(), name, "exec")
            except SyntaxError as exc:
                errors.append(f"{name}:{exc.lineno}: {type(exc).__name__}: {exc.msg}")
    return errors


def classify(root, case, check, targets, regressions, expected, baseline):
    nodes = list(dict.fromkeys(targets + regressions))
    verdict = suite_verdict(baseline, nodes, expected)
    if verdict is True:
        return {"status": "baseline_passes"}
    if verdict is None:
        errors = syntax_errors(root, case["modified_files"])
        if errors and baseline["status"] == "execution_error":
            return {"status": "invalid_python", "detail": errors}
        return {"status": "baseline_unavailable", "detail": baseline["status"]}

    for node in nodes:
        if score(baseline, [node], expected) is not False:
            continue
        if "failed" not in baseline["tests"][node].values():
            continue
        reproduction = check(root, selectors_=[node])
        if (
            complete(reproduction, [node])
            and reproduction["status"] == "failed"
            and "failed" in reproduction["tests"][node].values()
        ):
            passing = [
                n for n in regressions if n != node and baseline["tests"][n] == PASS
            ]
            return {
                "status": "eligible",
                "reproducer_kind": "target" if node in targets else "regression",
                "public": [*passing[:8], node],
                "reproduction": reproduction,
            }
    return {"status": "no_isolated_failure"}


def audit_case(folder, inputs, case, limits, stop=None):
    key = case["instance_id"]
    folder.mkdir(parents=True, exist_ok=True)
    print(f"Checking {key}", flush=True)
    python = inputs / "env/bin/python"
    case_check = partial(check_project, python, case)
    check = partial(
        case_check, remaining=lambda: limits.test_seconds, timeout=limits.test_seconds
    )
    checkpoint = folder / "checkpoint.json"
    metadata = case_metadata(case)
    if checkpoint.is_file():
        report = json.loads(checkpoint.read_text(encoding="utf-8"))
        if report["case"] != metadata:
            raise ValueError(f"Audit checkpoint does not match {key}")
    else:
        report = {"case": metadata, "stages": []}
        targets = selectors(case, "fail_to_pass")
        regressions = selectors(case, "pass_to_pass")
        try:
            with checkout(folder, inputs, case, case["num_stages"]) as root:
                targets, regressions = resolve_selectors(
                    partial(check, root), targets, regressions
                )
                nodes = list(dict.fromkeys(targets + regressions))
                reference = check(root, selectors_=nodes)
            write_json(folder / "reference.json", reference)
        except (OSError, ValueError, workflow.Exhausted) as exc:
            return report | {"status": "reference_unavailable", "detail": str(exc)}
        expected = frozenset(
            node
            for node in regressions
            if node not in targets and reference["tests"].get(node) == XFAIL
        )
        if suite_verdict(reference, nodes, expected) is not True:
            return report | {
                "status": "reference_unavailable",
                "detail": reference["status"],
            }
        report |= {
            "status": "checked",
            "targets": targets,
            "regressions": regressions,
            "expected_failures": sorted(expected),
        }
        write_json(checkpoint, report)

    targets, regressions = report["targets"], report["regressions"]
    nodes = list(dict.fromkeys(targets + regressions))
    expected = frozenset(report["expected_failures"])
    stages = {stage["prior_edits"]: stage for stage in report["stages"]}
    for prefix in range(case["num_stages"]):
        if prefix in stages and stages[prefix]["status"] != "baseline_unavailable":
            continue
        if stop is not None and stop.is_set():
            break
        try:
            with checkout(folder, inputs, case, prefix) as root:
                baseline = check(root, selectors_=nodes)
                write_json(folder / f"prefix-{prefix:02d}.json", baseline)
                selection = classify(
                    root, case, check, targets, regressions, expected, baseline
                )
        except (OSError, ValueError, workflow.Exhausted) as exc:
            selection = {"status": "baseline_unavailable", "detail": str(exc)}
        stages[prefix] = {"prior_edits": prefix, **selection}
        report["stages"] = [stages[index] for index in sorted(stages)]
        write_json(checkpoint, report)
    counts = Counter(row["status"] for row in report["stages"])
    print(f"{key} {dict(counts)}", flush=True)
    return report


def run_repair(folder, inputs, case, audit, stage, arm, codex, limits):
    folder.mkdir(parents=True)
    prefix = stage["prior_edits"]
    targets, regressions = audit["targets"], audit["regressions"]
    nodes = list(dict.fromkeys(targets + regressions))
    expected = frozenset(audit["expected_failures"])
    check = partial(check_project, inputs / "env/bin/python", case)
    public = stage["public"]
    with checkout(folder, inputs, case, prefix) as root:
        package = source_package(case)
        prior = workspace.git(root, lambda: 30, "diff", "HEAD", "--", package).decode()
        workspace.git(root, lambda: 30, "add", "--update", "--", package)
        prompt = task_prompt(case, prefix, prior)
        write_text(folder / "prompt.txt", prompt + "\n")
        paths = [
            package,
            "tests",
            "conftest.py",
            "README.md",
            "README.rst",
            "pyproject.toml",
            "pytest.ini",
        ]
        if package == "lib/matplotlib":
            paths.append("lib/mpl_toolkits")
        scope = [path for path in paths if (root / path).exists()]
        clock = workflow.Clock(limits)
        started = time.monotonic()
        reason = "no_patch"
        try:
            if arm == "codex":
                request = (
                    f"{prompt}\n\nEdit production Python to fix the observed failure.\n\n"
                    f"{stage['reproduction']['output'][-2500:]}"
                )
                turn, changes = candidate_edit(
                    codex, root, folder / "codex-turn.json", request, clock, scope
                )
                if changes:
                    diff = workspace.make_diff(root, changes, clock.remaining)
                    workspace.apply_diff(root, diff, clock.remaining)
                    reason = "patch_produced"
                elif turn["status"] != "completed":
                    reason = turn["status"]
            else:
                result = gatekeeper_stage(
                    root,
                    folder,
                    prompt,
                    public,
                    Memory(folder / "workspace.sqlite3", root, case["instance_id"]),
                    clock,
                    proposer=partial(
                        wrapped_proposal, codex, root, folder, clock, scope
                    ),
                    scope=scope,
                    check=check,
                )
                reason = result["termination_reason"]
        except workflow.Exhausted:
            reason = "stage_deadline"
        repair_seconds = round(time.monotonic() - started, 3)
        diff = workspace.git(
            root, lambda: 30, "diff", "--no-ext-diff", "--", package
        ).decode()
        syntax = []
        if diff:
            write_text(folder / "response.diff", diff)
            changed = workspace.git(
                root, lambda: 30, "diff", "--name-only", "-z", "--", package
            )
            syntax = syntax_errors(root, changed.decode().rstrip("\0").split("\0"))
        after = check(
            root, lambda: limits.test_seconds, limits.test_seconds, selectors_=nodes
        )
    write_json(folder / "evaluation.json", after)
    passed = suite_verdict(after, nodes, expected)
    verdict = {True: "resolved", False: "unresolved", None: "unscored"}[passed]
    if syntax:
        verdict = "unresolved"
    elif passed is True and not diff:
        verdict = "unscored"
        reason = "baseline_changed"
    row = {
        "case": case["instance_id"],
        "prior_edits": prefix,
        "arm": arm,
        "reproducer_kind": stage["reproducer_kind"],
        "workflow_outcome": reason,
        "benchmark_verdict": verdict,
        "candidate_syntax_errors": syntax,
        "target_tests_passed": score(after, targets) if passed is not None else None,
        "regression_tests_passed": score(after, regressions, expected)
        if passed is not None
        else None,
        "repair_seconds": repair_seconds,
        "usage": stage_usage(folder),
    }
    write_json(folder / "result.json", row)
    print(f"{row['case']} prefix {prefix} {arm} {row['benchmark_verdict']}", flush=True)
    return row


def save_manifest(out, cases, inputs, limits, codex):
    path = out / "manifest.json"
    plan = {
        "benchmark": "realisticeditbench-codex-audited",
        "schema_version": 1,
        "cases": [[key, case_metadata(case)] for key, case in cases.items()],
        "inputs": str(inputs),
        "limits": vars(limits),
    }
    if path.is_file():
        manifest = json.loads(path.read_text(encoding="utf-8"))
        changed = [key for key, value in plan.items() if manifest.get(key) != value]
        if changed:
            raise ValueError(
                f"Cannot resume with different settings: {', '.join(changed)}"
            )
    else:
        if any(p.name not in {".campaign.lock", "manifest.tmp"} for p in out.iterdir()):
            raise ValueError(f"{out} has artifacts but no resumable campaign manifest")
        manifest = plan
    if codex:
        repair = {
            "arms": list(ARMS),
            "model": codex.model,
            "reasoning_effort": codex.reasoning_effort,
            "codex_binary": str(codex.binary),
        }
        if manifest.get("repair", repair) != repair:
            raise ValueError(
                "Cannot resume with a different Codex binary, model, or reasoning effort"
            )
        manifest["repair"] = repair
    write_json(path, manifest)


def run_repairs(out, inputs, cases, audits, codex, limits):
    jobs = {}
    rows = {}
    for key, audit in audits.items():
        for stage in audit["stages"]:
            if stage["status"] != "eligible":
                continue
            for arm in ARMS:
                prefix = stage["prior_edits"]
                folder = out / "runs" / key / arm / f"prefix-{prefix:02d}"
                job = {"case": key, "prior_edits": prefix, "arm": arm}
                jobs[folder] = (job, audit, stage)
                result = folder / "result.json"
                if result.is_file():
                    row = json.loads(result.read_text(encoding="utf-8"))
                    if any(row.get(field) != value for field, value in job.items()):
                        raise ValueError(
                            f"Repair result does not match its job at {folder}"
                        )
                    rows[folder] = row

    def publish():
        write_json(
            out / "results.json", [rows[folder] for folder in jobs if folder in rows]
        )

    print(f"Reusing {len(rows)} completed workflow results", flush=True)
    publish()
    for folder, (job, audit, stage) in jobs.items():
        if folder in rows:
            continue
        archive_interrupted(out, folder)
        try:
            row = run_repair(
                folder,
                inputs,
                cases[job["case"]],
                audit,
                stage,
                job["arm"],
                codex,
                limits,
            )
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
            row = job | {
                "benchmark_verdict": "unscored",
                "workflow_outcome": "error",
                "detail": str(exc),
            }
            write_json(folder / "result.json", row)
            print(f"{job['case']} {job['arm']} {exc}", file=sys.stderr)
        rows[folder] = row
        publish()


def run_campaign(out, inputs, prepared, cases, codex, limits, workers):
    save_manifest(out, cases, inputs, limits, codex)
    if prepared:
        if not (inputs / "env/bin/python").is_file():
            raise ValueError("--inputs lacks a prepared test Python environment")
    else:
        inputs.mkdir(exist_ok=True)
        prepare_test_environment(inputs, cases)

    stop = Event()

    def validate(case):
        key = case["instance_id"]
        try:
            if stop.is_set():
                return
            if prepared and not (inputs / key / ".git").exists():
                raise FileNotFoundError(f"no prepared checkout for {key}")
            fetch_seed(inputs / key, case)
            if not prepared:
                build_test_artifacts(inputs, inputs / key, case)
            if not stop.is_set():
                return audit_case(out / "audit" / key, inputs, case, limits, stop)
        except (
            OSError,
            ValueError,
            RuntimeError,
            workflow.Exhausted,
            subprocess.SubprocessError,
        ) as exc:
            return {
                "case": case_metadata(case),
                "status": "input_unavailable",
                "detail": str(exc),
                "stages": [],
            }

    with ThreadPoolExecutor(max_workers=workers) as pool:
        try:
            audits = dict(zip(cases, pool.map(validate, cases.values()), strict=True))
        except KeyboardInterrupt:
            stop.set()
            pool.shutdown(wait=True, cancel_futures=True)
            raise
    write_json(out / "preflight.json", audits)
    for key, audit in audits.items():
        if audit["status"] != "checked":
            print(f"{key} {audit['status']} {audit['detail']}")
    if codex:
        run_repairs(out, inputs, cases, audits, codex, limits)
    print(f"Audit saved to {out / 'preflight.json'}")
    return 0 if any(audit["status"] == "checked" for audit in audits.values()) else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--dataset-dir", type=Path, default=REPO_ROOT / "realisticeditbench_filtered"
    )
    parser.add_argument(
        "--list-cases", action="store_true", help="list local compatible case IDs"
    )
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument(
        "--case", action="append", help="case ID, repeat for multiple cases"
    )
    selection.add_argument(
        "--alternate-repos",
        action="store_true",
        help="use two different repositories per length from the local dataset",
    )
    parser.add_argument(
        "--length", type=int, choices=LENGTHS, help="restrict to this chain length"
    )
    parser.add_argument(
        "--out", type=Path, help="directory for audit and repair results"
    )
    parser.add_argument(
        "--resume", action="store_true", help="create or resume the campaign at --out"
    )
    parser.add_argument(
        "--inputs", type=Path, help="read-only prepared inputs from an earlier run"
    )
    parser.add_argument("--workers", type=int, default=2, help="concurrent case audits")
    parser.add_argument("--test-timeout", type=float, default=180)
    parser.add_argument("--timeout", type=float, default=600)
    parser.add_argument(
        "--run", action="store_true", help="invoke Codex after auditing"
    )
    parser.add_argument("--codex-bin", default="codex")
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--reasoning-effort", default=DEFAULT_EFFORT)
    args = parser.parse_args()
    lengths = (args.length,) if args.length else LENGTHS
    available = [
        case for case in dataset(args.dataset_dir) if case["num_stages"] in lengths
    ]
    if args.list_cases:
        print(json.dumps(inventory(available), indent=2, sort_keys=True))
        return 0
    if args.out is None or args.workers < 1:
        parser.error("supply --out and positive --workers")
    if args.out.exists() and not args.resume:
        parser.error("use a new --out directory or pass --resume")
    if sys.platform != "darwin" or not SANDBOX.is_file():
        parser.error("the repository checks require macOS sandbox-exec")
    defaults = ALTERNATE_CASES if args.alternate_repos else UNIQUE_REPO_CASES
    ids = args.case or [key for length in lengths for key in defaults[length]]
    cases = {case["instance_id"]: case for case in available if compatible(case)}
    missing = set(ids) - cases.keys()
    if missing:
        parser.error(f"unknown or incompatible cases: {', '.join(sorted(missing))}")
    cases = {key: cases[key] for key in ids}
    out = args.out.resolve()
    inputs = args.inputs.resolve() if args.inputs else out / "inputs"
    codex = None
    if args.run:
        binary = shutil.which(args.codex_bin)
        if binary is None:
            parser.error("--run requires the Codex CLI")
        codex = Codex(Path(binary).resolve(), args.model, args.reasoning_effort)
    limits = workflow.Limits(
        total_seconds=args.timeout, test_seconds=args.test_timeout, model_tokens=0
    )
    try:
        out.mkdir(parents=True, exist_ok=args.resume)
        with (out / ".campaign.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise ValueError(
                    f"Another process is running the campaign at {out}"
                ) from None
            return run_campaign(
                out, inputs, args.inputs is not None, cases, codex, limits, args.workers
            )
    except KeyboardInterrupt:
        print(
            "Interrupted. Resume with --resume at the same --out directory.",
            file=sys.stderr,
        )
        return 130
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        parser.exit(1, f"Campaign stopped: {exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())
