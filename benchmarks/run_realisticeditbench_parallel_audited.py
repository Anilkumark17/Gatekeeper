"""Compare the three Ollama workflows on audited RealisticEditBench repair tasks."""

from __future__ import annotations

import fcntl
import json
import os
import platform
import shutil
import subprocess
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from multiprocessing import get_context
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.parse import quote, urlsplit

import httpx

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from benchmarks.evaluator.isolation import SANDBOX, sandbox_command
from benchmarks.evaluator.realistic_campaign import (
    _WorkerLock,
    campaign_plan,
    comparison_parser,
    load_manifest,
    run_configuration,
)
from benchmarks.evaluator.realistic_workflows import (
    gatekeeper_stage,
    plain_opencode,
    setup_opencode,
    wrapped_proposal,
)
from benchmarks.run_realisticeditbench_codex_audited import (
    audit_case,
    checkout,
    suite_verdict,
    syntax_errors,
)
from benchmarks.run_realisticeditbench_parallel import (
    LENGTHS,
    build_test_artifacts,
    case_metadata,
    check_project,
    fetch_seed,
    prepare_test_environment,
    score,
    select_cases,
    source_package,
    task_prompt,
    test_dependencies,
)
from benchmarks.run_synthetic_parallel import (
    campaign_directory,
    endpoint,
    mode_directory,
)
from benchmarks.run_synthetic_pipeline import (
    REPO_ROOT,
    PortUnavailable,
    find_ripgrep,
    native_proposer,
    running_model_settings,
    stage_cells,
    stage_usage,
    write_json,
    write_text,
)

# isort: split
from gatekeeper_graph.failure import workflow, workspace
from gatekeeper_graph.memory.graph import Memory


def prepare_audits(out, inputs, cases, limits, *, cached):
    if cached:
        if not (inputs / "env/bin/python").is_file():
            raise ValueError("--inputs lacks a prepared test Python environment")
    else:
        inputs.mkdir(exist_ok=True)
        prepare_test_environment(inputs, cases)
    audits = {}
    for key, case in cases.items():
        seed = inputs / key
        try:
            if cached and not (seed / ".git").exists():
                raise FileNotFoundError(f"no prepared checkout for {key}")
            fetch_seed(seed, case)
            if not cached:
                build_test_artifacts(inputs, seed, case)
            audits[key] = audit_case(out / "audit" / key, inputs, case, limits)
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
            audits[key] = {
                "case": case_metadata(case),
                "status": "input_unavailable",
                "detail": str(exc),
                "stages": [],
            }
        if audits[key]["status"] != "checked":
            print(
                f"{key} | {audits[key]['status']} | {audits[key]['detail']}", flush=True
            )
    write_json(out / "preflight.json", audits)
    return audits


def repair(root, work, case, prompt, selection, check, arm, identity, adapter, limits):
    package = source_package(case)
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
    public = selection["public"]
    clock = workflow.Clock(limits)
    if arm == "opencode":
        return plain_opencode(
            root,
            work,
            prompt,
            public,
            adapter,
            clock,
            scope=scope,
            check=check,
            before=selection["reproduction"],
        )
    if arm == "full-gatekeeper":
        proposer = partial(
            native_proposer,
            thinking=identity["native_think"],
            ssh_port=urlsplit(identity["endpoint"]).port,
            request_log=work / "native-requests.ndjson",
            remaining=clock.remaining,
        )
    else:
        proposer = partial(wrapped_proposal, root, work, adapter, clock, scope)
    env = {
        "GATEKEEPER_LLM_BASE_URL": identity["endpoint"],
        "GATEKEEPER_LLM_MODEL": identity["name"],
        "GATEKEEPER_LLM_PROVIDER": "ollama_http",
    }
    with patch.dict(os.environ, env):
        return gatekeeper_stage(
            root,
            work,
            prompt,
            public,
            Memory(work / "workspace.sqlite3", root, case["instance_id"]),
            clock,
            proposer=proposer,
            scope=scope,
            check=check,
        )


def run_stage(
    stage,
    key,
    arm,
    identity,
    stages,
    trial,
    expected,
    *,
    binary,
    ripgrep,
    limits,
    cases,
    inputs,
    out,
):
    case = cases[key]
    if expected != case_metadata(case) or stages != case["num_stages"]:
        raise ValueError(f"Benchmark inputs changed for {key}")
    prefix = int(stage.name.removeprefix("stage_")) - 1
    audit = json.loads((out / "preflight.json").read_text(encoding="utf-8"))[key]
    selection = next(s for s in audit["stages"] if s["prior_edits"] == prefix)
    if audit["case"] != expected or selection["status"] != "eligible":
        raise ValueError(f"Stage is missing an eligible preflight receipt: {stage}")
    targets, regressions = audit["targets"], audit["regressions"]
    nodes = list(dict.fromkeys(targets + regressions))
    expected_failures = frozenset(audit["expected_failures"])
    check = partial(check_project, inputs / "env/bin/python", case)
    work = stage / "repair"
    work.mkdir(parents=True)
    shorthand = f"{key} | {arm} | trial {trial} | {stage.name}"
    print(f"{shorthand} | started on {identity['endpoint']}", flush=True)
    shutil.copy2(
        out / "audit" / key / f"prefix-{prefix:02d}.json", stage / "before.json"
    )
    adapter = None
    if arm != "full-gatekeeper":
        adapter = setup_opencode(stage, key, identity, binary, ripgrep, limits)
    with checkout(stage, inputs, case, prefix) as root:
        package = source_package(case)
        prior = workspace.git(
            root, lambda: 30, "diff", "HEAD", "--no-ext-diff", "--", package
        ).decode()
        if prior:
            workspace.git(root, lambda: 30, "add", "--update", "--", package)
        prompt = task_prompt(case, prefix, prior)
        write_text(stage / "prompt.txt", prompt + "\n")
        started = time.monotonic()
        try:
            result = repair(
                root,
                work,
                case,
                prompt,
                selection,
                check,
                arm,
                identity,
                adapter,
                limits,
            )
        except workflow.Exhausted as exc:
            result = {
                "public_passed": None,
                "termination_reason": "stage_deadline",
                "detail": str(exc),
            }
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
            result = {
                "public_passed": None,
                "termination_reason": "execution_error",
                "detail": str(exc),
            }
        repair_seconds = time.monotonic() - started
        usage = stage_usage(work, identity, arm)
        running = (
            running_model_settings(identity) if usage["observed_requests"] else None
        )
        if running and running["error"]:
            raise PortUnavailable(running["error"])
        if running and (
            running["loaded_context"] not in (None, identity["model_context"])
            or running["digest"] not in (None, identity["digest"])
        ):
            usage["request_settings_verified"] = False
        diff = workspace.git(
            root, lambda: 30, "diff", "--no-ext-diff", "--", package
        ).decode()
        syntax = []
        if diff:
            write_text(stage / "response.diff", diff)
            changed = workspace.git(
                root, lambda: 30, "diff", "--name-only", "-z", "--", package
            )
            syntax = syntax_errors(root, changed.decode().rstrip("\0").split("\0"))
        after = check(
            root, lambda: limits.test_seconds, limits.test_seconds, selectors_=nodes
        )
    write_json(stage / "evaluation.json", after)
    passed = suite_verdict(after, nodes, expected_failures)
    verdict = {True: "resolved", False: "unresolved", None: "unscored"}[passed]
    if syntax:
        passed, verdict = False, "unresolved"
    elif passed is True and not diff:
        passed, verdict = None, "unscored"
        result["termination_reason"] = "baseline_changed"
    row = {
        "model": identity["name"],
        "dataset": key,
        "repo": case["repo"],
        "arm": arm,
        "endpoint": identity["endpoint"],
        "trial": trial,
        "stage": stage.name,
        "thinking": identity["native_think"] is not False,
        "chain_length": stages,
        "prior_edits": prefix,
        "input_sha256": expected["sha256"],
        **result,
        "reproducer_kind": selection["reproducer_kind"],
        "benchmark_verdict": verdict,
        "candidate_syntax_errors": syntax,
        "stage_hidden_passed": score(after, targets)
        if passed is not None and not syntax
        else None,
        "all_suites_passed": passed,
        "repair_seconds": round(repair_seconds, 3),
        "hidden_evaluation_seconds": round(after["seconds"], 3),
        "usage": usage,
        "running_model": running,
        "reported_tokens": usage["tokens"]["total_tokens"],
    }
    if usage["request_settings_verified"] is False:
        raise ValueError(
            f"Observed provider settings differ from the campaign | {stage}"
        )
    write_json(stage / "result.json", row)
    print(f"{shorthand} | {verdict} | {result['termination_reason']}", flush=True)


def stage_jobs(out, manifest, audits, name, thinking):
    root = (
        out / mode_directory(thinking) if len(manifest["thinking_modes"]) > 1 else out
    )
    model = quote(name, safe="")
    return {
        root
        / f"trial-{trial:03d}"
        / model
        / key
        / arm
        / f"stage_{stage['prior_edits'] + 1:02d}": {
            "trial": trial,
            "dataset": key,
            "arm": arm,
            "prior_edits": stage["prior_edits"],
        }
        for trial in range(1, manifest["trials"] + 1)
        for key, audit in audits.items()
        for stage in audit["stages"]
        if stage["status"] == "eligible"
        for arm in manifest["arms"]
    }


def read_stage(folder, name, thinking, job, manifest, *, assigned_endpoint=None):
    path = folder / "result.json"
    row = json.loads(path.read_text(encoding="utf-8"))
    expected = {
        field: job[field] for field in ("trial", "dataset", "arm", "prior_edits")
    } | {
        "model": name,
        "thinking": thinking,
        "stage": folder.name,
        "input_sha256": manifest["inputs"][job["dataset"]]["sha256"],
    }
    identities = (
        manifest["model_identity"].get(name, {}).get(mode_directory(thinking), {})
    )
    endpoints = {identity["endpoint"] for identity in identities.values()}
    if assigned_endpoint is not None:
        endpoints &= {assigned_endpoint}
    if (
        any(row.get(field) != value for field, value in expected.items())
        or row.get("endpoint") not in endpoints
    ):
        raise ValueError(f"Stage result does not match the campaign | {path}")
    if row["usage"]["request_settings_verified"] is False:
        raise ValueError(
            f"Observed provider settings differ from the campaign | {path}"
        )
    return row


def summarize(out, rows, audits):
    rows = sorted(
        rows,
        key=lambda r: (
            r["model"],
            r["thinking"],
            r["trial"],
            r["dataset"],
            r["prior_edits"],
            r["arm"],
        ),
    )
    write_json(out / "results.json", rows)
    lines = [
        "# RealisticEditBench Ollama comparison",
        "",
        "Only prefixes with a reproducible test failure enter the repair comparison.",
        "",
        "| Case | Eligible | Baseline passes | Invalid Python | Other exclusions |",
        "| --- | ---: | ---: | ---: | --- |",
    ]
    for key, audit in audits.items():
        counts = Counter(stage["status"] for stage in audit["stages"])
        eligible = counts.pop("eligible", 0)
        passing = counts.pop("baseline_passes", 0)
        syntax = counts.pop("invalid_python", 0)
        other = (
            ", ".join(f"{reason} ({count})" for reason, count in sorted(counts.items()))
            or "—"
        )
        if audit["status"] != "checked":
            other = audit["status"]
        lines.append(f"| {key} | {eligible} | {passing} | {syntax} | {other} |")
    columns = (
        "Model",
        "Workflow",
        "Trial",
        "Thinking",
        "Prior edits",
        "Reproducer",
        "Public subset",
        "Target tests",
        "Verdict",
        "Repair time (s)",
        "Input tokens",
        "Output tokens",
        "Cached tokens",
        "Total tokens",
        "Workflow outcome",
    )
    grouped = {key: [] for key in audits}
    for row in rows:
        grouped[row["dataset"]].append(row)
    for key, group in grouped.items():
        if not group:
            continue
        lines += [
            "",
            f"## {key}",
            "",
            "| " + " | ".join(columns) + " |",
            "| " + " | ".join(["---"] * len(columns)) + " |",
        ]
        for row in group:
            public, targets, _, *metrics = stage_cells(row)
            cells = (
                f"`{row['model']}`",
                row["arm"],
                str(row["trial"]),
                "On" if row["thinking"] else "Off",
                str(row["prior_edits"]),
                row["reproducer_kind"],
                public,
                targets,
                row["benchmark_verdict"],
                *metrics,
            )
            lines.append("| " + " | ".join(cells) + " |")
    write_text(out / "comparison.md", "\n".join(lines) + "\n")


def run_campaign(out, manifest, audits, worker, lock):
    rows = []
    configurations = []
    for name in manifest["models"]:
        for thinking in manifest["thinking_modes"]:
            pending = {}
            for folder, job in stage_jobs(
                out, manifest, audits, name, thinking
            ).items():
                if (folder / "result.json").is_file():
                    rows.append(read_stage(folder, name, thinking, job, manifest))
                else:
                    pending[folder] = job
            if pending:
                root = (
                    out / mode_directory(thinking)
                    if len(manifest["thinking_modes"]) > 1
                    else out
                )
                config = root / "model-configs" / quote(name, safe="")
                configurations.append((name, thinking, config, pending))
    summarize(out, rows, audits)
    if not any(audit["status"] == "checked" for audit in audits.values()):
        raise ValueError(
            f"No cases passed reference validation. See {out / 'preflight.json'}"
        )
    if not configurations:
        return
    ctx = get_context("spawn")

    def complete(name, thinking, folder, job):
        rows.append(
            read_stage(
                folder,
                name,
                thinking,
                job,
                manifest,
                assigned_endpoint=endpoint(job["port"]),
            )
        )
        summarize(out, rows, audits)

    with ThreadPoolExecutor(max_workers=len(manifest["ports"])) as probes:
        for name, thinking, config, pending in configurations:
            run_configuration(
                ctx,
                probes,
                out,
                config,
                name,
                thinking,
                pending,
                manifest,
                worker,
                partial(complete, name, thinking),
                lock,
            )


def run_cli(parser, args, plan, cases):
    executable = shutil.which(args.opencode_bin)
    if executable is None or sys.platform != "darwin" or not SANDBOX.is_file():
        parser.error("This comparison requires OpenCode and macOS sandbox-exec")
    binary = Path(executable).resolve()
    out = args.out.resolve()
    try:
        with TemporaryDirectory(prefix="realistic-sandbox-") as temporary:
            root = Path(temporary).resolve()
            subprocess.run(
                sandbox_command(
                    [sys.executable, "-I", "-B", "-c", "pass"],
                    readable=(root,),
                    writable=(root,),
                ),
                cwd=root,
                env={"PATH": os.defpath, "HOME": str(root), "TMPDIR": str(root)},
                check=True,
                timeout=5,
            )
        ripgrep = find_ripgrep(args.rg_bin)
        revision = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=REPO_ROOT, text=True, timeout=10
        ).strip()
        out = campaign_directory(args.out, resume=args.resume)
        inputs = args.inputs.resolve() if args.inputs else out / "inputs"
        provenance = {
            "git_revision": revision,
            "python": platform.python_version(),
            "platform": platform.platform(),
        }
        plan = plan | {
            "opencode_binary": str(binary),
            "rg_binary": str(ripgrep),
        }
        limits = workflow.Limits(**plan["limits"])
        with (out / ".campaign.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise ValueError(
                    f"A benchmark controller or worker is still using {out}"
                ) from None
            manifest = load_manifest(out, plan, provenance)
            manifest.setdefault("assignments", [])
            manifest["errors"].clear()
            write_json(out / "manifest.json", manifest)
            print(f"Campaign output: {out}", flush=True)
            try:
                audits = prepare_audits(
                    out, inputs, cases, limits, cached=args.inputs is not None
                )
                worker = partial(
                    run_stage,
                    binary=binary,
                    ripgrep=ripgrep,
                    limits=limits,
                    cases=cases,
                    inputs=inputs,
                    out=out,
                )
                run_campaign(out, manifest, audits, worker, _WorkerLock(lock.fileno()))
            except (
                OSError,
                ValueError,
                KeyError,
                RuntimeError,
                httpx.HTTPError,
                subprocess.SubprocessError,
            ) as exc:
                manifest["errors"]["campaign"] = f"{type(exc).__name__}: {exc}"
                write_json(out / "manifest.json", manifest)
                raise
        print(f"Results saved to {out / 'comparison.md'}", flush=True)
    except KeyboardInterrupt:
        print(f"Interrupted | campaign output: {out}", file=sys.stderr, flush=True)
        return 130
    except (
        OSError,
        ValueError,
        KeyError,
        RuntimeError,
        httpx.HTTPError,
        subprocess.SubprocessError,
    ) as exc:
        parser.exit(1, f"Campaign stopped | {exc}\n")
    return 0


def main():
    parser = comparison_parser(__doc__, LENGTHS)
    parser.add_argument(
        "--dataset-dir",
        type=Path,
        default=REPO_ROOT / "realisticeditbench_filtered",
        help="directory containing the filter's len_N.json outputs",
    )
    parser.add_argument(
        "--distinct-repos",
        action="store_true",
        help="select two repositories per length, with a different pair at each length",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="print selected instances without running them",
    )
    parser.add_argument(
        "--inputs", type=Path, help="reuse read-only inputs from a prepared campaign"
    )
    args = parser.parse_args()
    try:
        cases = select_cases(
            args.dataset_dir,
            (args.stages,) if args.stages else LENGTHS,
            distinct_repos=args.distinct_repos,
        )
        metadata = {key: case_metadata(case) for key, case in cases.items()}
    except (OSError, ValueError, KeyError) as exc:
        parser.error(str(exc))
    plan = campaign_plan(parser, args, metadata)
    plan.update(
        benchmark="realisticeditbench-ollama-audited",
        test_dependencies=list(test_dependencies(cases)),
        cached_inputs=str(args.inputs.resolve()) if args.inputs else None,
    )
    if args.dry_run:
        print(
            json.dumps(
                {
                    "instances": metadata,
                    "models": plan["models"],
                    "arms": plan["arms"],
                    "trials": plan["trials"] or 1,
                    "thinking_modes": plan["thinking_modes"],
                },
                indent=2,
            )
        )
        return 0
    return run_cli(parser, args, plan, cases)


if __name__ == "__main__":
    raise SystemExit(main())
