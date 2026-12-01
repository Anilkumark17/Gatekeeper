"""Compare native Codex and Gatekeeper-wrapped Codex on RealisticEditBench."""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import shutil
import subprocess
import sys
import time
from functools import partial
from multiprocessing import get_context
from pathlib import Path
from tempfile import TemporaryDirectory

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from benchmarks.evaluator.isolation import SANDBOX, sandbox_command
from benchmarks.evaluator.realistic_campaign import load_manifest, run_worker
from benchmarks.evaluator.realistic_codex import (
    DEFAULT_EFFORT,
    DEFAULT_MODEL,
    Codex,
    candidate_edit,
    stage_usage,
    wrapped_proposal,
)
from benchmarks.evaluator.realistic_workflows import gatekeeper_stage
from benchmarks.run_realisticeditbench_parallel import (
    LENGTHS,
    PASS,
    advance_prefix,
    case_metadata,
    check_project,
    prepare,
    score,
    select_cases,
    source_package,
    stage_selectors,
    task_prompt,
    test_dependencies,
)
from benchmarks.run_synthetic_parallel import archive_interrupted, campaign_directory, run_jobs
from benchmarks.run_synthetic_pipeline import (
    REPO_ROOT,
    TIMEOUT,
    stage_cells,
    write_json,
    write_text,
)

# isort: split
from gatekeeper_graph.failure import workflow, workspace
from gatekeeper_graph.memory.graph import Memory

ARMS = ("codex", "gatekeeper-codex")
UNIQUE_REPO_CASES = {
    3: ("django__django-pull-20471", "matplotlib__matplotlib-pull-30096"),
    4: ("sympy__sympy-pull-28869", "scikit-learn__scikit-learn-pull-31107"),
    5: ("astropy__astropy-pull-17943", "pydata__xarray-pull-10205"),
    6: ("sphinx-doc__sphinx-pull-13799", "pylint-dev__pylint-pull-10546"),
}


def settings(codex: Codex) -> dict:
    return {"model": codex.model, "reasoning_effort": codex.reasoning_effort}


def repair(root, stage, case, prompt, before, targets, regressions, check, arm, codex, limits):
    if score(before, targets) is True:
        return "already_passes", targets
    target = next(
        (node for node in targets if "failed" in before["tests"].get(node, {}).values()), None
    )
    if target is None or before["status"] != "failed":
        return f"test_{before['status']}", []
    passing = [node for node in regressions if before["tests"].get(node) == PASS]
    public = [*passing[:8], target]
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
    clock = workflow.Clock(limits)
    try:
        if arm == "codex":
            reproduction = check(root, clock.remaining, limits.test_seconds, selectors_=[target])
            request = (
                f"{prompt}\n\nEdit production Python files to fix the observed failure.\n\n"
                f"Observed failure\n{reproduction['output'][-2500:]}"
            )
            result, changes = candidate_edit(
                codex, root, stage / "codex-turn.json", request, clock, scope
            )
            if changes:
                diff = workspace.make_diff(root, changes, clock.remaining)
                workspace.apply_diff(root, diff, clock.remaining)
                return "submitted", public
            reason = "no_patch" if result["status"] == "completed" else result["status"]
            return reason, public

        memory = Memory(stage / "workspace.sqlite3", root, case["instance_id"])
        result = gatekeeper_stage(
            root,
            stage,
            prompt,
            public,
            memory,
            clock,
            proposer=partial(wrapped_proposal, codex, root, stage, clock, scope),
            scope=scope,
            check=check,
        )
        return result["termination_reason"], public
    except workflow.Exhausted:
        return "stage_deadline", public


def run_stage(
    stage: Path, job: dict, case: dict, codex: Codex, limits: workflow.Limits, inputs: Path
):
    stage.mkdir(parents=True)
    prefix = job["prior_edits"]
    targets, regressions, expected_failures = stage_selectors(inputs, case)
    nodes = list(dict.fromkeys([*targets, *regressions]))
    check = partial(check_project, inputs / "env/bin/python", case)
    print(
        f"{job['dataset']} | {job['arm']} | trial {job['trial']} | {prefix} prior edits", flush=True
    )

    with TemporaryDirectory(prefix="realistic-codex-", dir=stage) as temporary:
        root = Path(temporary) / "workspace"
        shutil.copytree(inputs / job["dataset"], root, symlinks=True)
        for index in range(prefix):
            advance_prefix(root, case, index)
        package = source_package(case)
        prior = workspace.git(
            root, lambda: 30, "diff", "HEAD", "--no-ext-diff", "--", package
        ).decode()
        if prior:
            workspace.git(root, lambda: 30, "add", "--update", "--", package)
        prompt = task_prompt(case, prefix, prior)
        write_text(stage / "prompt.txt", prompt + "\n")
        evaluate = partial(
            check,
            remaining=lambda: limits.test_seconds,
            timeout=limits.test_seconds,
            selectors_=nodes,
        )
        before = evaluate(root)
        write_json(stage / "before.json", before)
        started = time.monotonic()
        reason, public = repair(
            root,
            stage,
            case,
            prompt,
            before,
            targets,
            regressions,
            check,
            job["arm"],
            codex,
            limits,
        )
        seconds = time.monotonic() - started
        diff = workspace.git(root, lambda: 30, "diff", "--no-ext-diff", "--", package).decode()
        after = before
        if diff:
            write_text(stage / "response.diff", diff)
            after = evaluate(root)
        write_json(stage / "evaluation.json", after)

    usage = stage_usage(stage)
    row = {
        **job,
        **settings(codex),
        "stage": stage.name,
        "repo": case["repo"],
        "chain_length": case["num_stages"],
        "termination_reason": reason,
        "baseline_passed": score(before, nodes, expected_failures),
        "public_passed": score(after, public) if public else None,
        "stage_hidden_passed": score(after, targets),
        "all_suites_passed": score(after, nodes, expected_failures),
        "repair_seconds": round(seconds, 3),
        "evaluation_seconds": round(after["seconds"], 3) if diff else 0,
        "usage": usage,
        "reported_tokens": usage["tokens"]["total_tokens"],
    }
    write_json(stage / "result.json", row)
    print(f"{stage.name} | {job['dataset']} | {job['arm']} | {reason}", flush=True)


def publish(out: Path, manifest: dict, rows: list[dict]) -> None:
    rows.sort(
        key=lambda row: (row["dataset"], row["trial"], row["prior_edits"], ARMS.index(row["arm"]))
    )
    write_json(out / "results.json", rows)
    lines = [
        "# RealisticEditBench Codex comparison",
        "",
        f"Model `{manifest['model']}` with `{manifest['reasoning_effort']}` reasoning effort.",
        "Each stage uses the same reference prefix in both arms. "
        "Resolved requires all target tests to pass and each regression test to pass or match "
        "an expected failure observed on the reference solution. "
        "† marks partial token counts.",
        "",
        "| Workflow | Resolved | Scored | Codex turns |",
        "| --- | ---: | ---: | ---: |",
    ]
    for arm in manifest["arms"]:
        results = [row for row in rows if row["arm"] == arm]
        passed = sum(row["all_suites_passed"] is True for row in results)
        scored = sum(row["all_suites_passed"] is not None for row in results)
        turns = sum(row["usage"]["codex_turns"] for row in results)
        lines.append(f"| {arm} | {passed} | {scored} | {turns} |")
    columns = (
        "Workflow",
        "Trial",
        "Prior edits",
        "Public pass",
        "Targets pass",
        "All tests pass",
        "Repair seconds",
        "Input",
        "Output",
        "Cached input",
        "Total tokens",
        "Stop reason",
    )
    for key, case in manifest["inputs"].items():
        lines += [
            "",
            f"## {key} · {case['length']} stages",
            "",
            "| " + " | ".join(columns) + " |",
            "| " + " | ".join(["---"] * len(columns)) + " |",
        ]
        for row in rows:
            if row["dataset"] == key:
                cells = (row["arm"], str(row["trial"]), str(row["prior_edits"]), *stage_cells(row))
                lines.append("| " + " | ".join(cells) + " |")
    write_text(out / "comparison.md", "\n".join(lines) + "\n")


def run_campaign(out, manifest, cases, codex, workers):
    rows, pending = [], {}
    inputs = manifest["inputs"]
    limits = workflow.Limits(**manifest["limits"])
    slots = tuple(range(workers))

    def read_result(stage, job):
        row = json.loads((stage / "result.json").read_text())
        expected = job | settings(codex) | {"stage": stage.name}
        if any(row.get(key) != value for key, value in expected.items()):
            raise ValueError(f"Result does not match the campaign at {stage}")
        rows.append(row)

    def complete(stage, scheduled):
        read_result(stage, scheduled["job"])
        publish(out, manifest, rows)

    for trial in range(1, manifest["trials"] + 1):
        for key, case in inputs.items():
            for prefix in range(case["length"]):
                for arm in manifest["arms"]:
                    job = {
                        "dataset": key,
                        "arm": arm,
                        "trial": trial,
                        "prior_edits": prefix,
                        "input_sha256": case["sha256"],
                    }
                    stage = out / f"trial-{trial:03d}" / key / arm / f"stage_{prefix + 1:02d}"
                    if (stage / "result.json").is_file():
                        read_result(stage, job)
                    else:
                        batch, position = divmod(len(pending), workers)
                        pending[stage] = {"port": slots[(batch + position) % workers], "job": job}

    publish(out, manifest, rows)
    if not pending:
        return
    prepare(out, limits, cases=cases)
    ctx = get_context("spawn")

    def make_worker(stage, scheduled):
        archive_interrupted(out, stage)
        job = scheduled["job"]
        args = (stage, job, cases[job["dataset"]], codex, limits, out / "inputs")
        return ctx.Process(target=run_worker, args=(out, run_stage, args))

    # The shared queue uses its port keys as worker slots here.
    print(f"{len(pending)} stages remaining across {workers} workers", flush=True)
    run_jobs(pending, slots, lambda: None, make_worker, complete)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="campaign output directory")
    parser.add_argument("--resume", action="store_true", help="reuse completed stages at --out")
    parser.add_argument(
        "--dataset-dir", type=Path, default=REPO_ROOT / "realisticeditbench_filtered"
    )
    parser.add_argument("--stages", type=int, choices=LENGTHS, help="chain length (default: all)")
    parser.add_argument(
        "--distinct-repos", action="store_true",
        help="select two repositories per length with no repository reused",
    )
    parser.add_argument("--arm", choices=ARMS, action="append", help="workflow (default: both)")
    parser.add_argument("--model", default=DEFAULT_MODEL, help="Codex model (default: %(default)s)")
    parser.add_argument("--reasoning-effort", default=DEFAULT_EFFORT, help="default: %(default)s")
    parser.add_argument("--codex-bin", default="codex", help="Codex CLI path or name")
    parser.add_argument("--trials", type=int, help="independent trials (default: 1)")
    parser.add_argument(
        "--workers", default=2, type=int, help="concurrent stages (default: %(default)s)"
    )
    parser.add_argument("--timeout", type=float, default=TIMEOUT, help="repair seconds per stage")
    parser.add_argument("--test-timeout", type=float, default=90, help="seconds per test suite")
    parser.add_argument("--dry-run", action="store_true", help="print the planned comparison")
    args = parser.parse_args()
    if args.workers < 1 or (args.trials is not None and args.trials < 1):
        parser.error("--workers and --trials must be positive")
    try:
        limits = workflow.Limits(
            total_seconds=args.timeout, test_seconds=args.test_timeout, model_tokens=0
        )
        cases = select_cases(
            args.dataset_dir,
            (args.stages,) if args.stages else LENGTHS,
            case_ids=UNIQUE_REPO_CASES if args.distinct_repos else None,
        )
    except (OSError, ValueError, KeyError) as exc:
        parser.error(str(exc))
    plan = {
        "benchmark": "realisticeditbench-codex",
        "schema_version": 1,
        "trials": args.trials,
        "model": args.model,
        "reasoning_effort": args.reasoning_effort,
        "arms": list(dict.fromkeys(args.arm or ARMS)),
        "limits": vars(limits),
        "inputs": {key: case_metadata(case) for key, case in cases.items()},
        "test_dependencies": list(test_dependencies(cases)),
    }
    if args.dry_run:
        print(json.dumps(plan | {"trials": args.trials or 1, "workers": args.workers}, indent=2))
        return 0
    executable = shutil.which(args.codex_bin)
    if executable is None or sys.platform != "darwin" or not SANDBOX.is_file():
        parser.error("This comparison requires the Codex CLI and macOS sandbox-exec")
    codex = Codex(Path(executable).resolve(), args.model, args.reasoning_effort)
    try:
        version = subprocess.check_output(
            [str(codex.binary), "--version"], timeout=10, text=True
        ).strip()
        with TemporaryDirectory(prefix="realistic-sandbox-") as temporary:
            root = Path(temporary).resolve()
            subprocess.run(
                sandbox_command(
                    [sys.executable, "-I", "-B", "-c", "pass"], readable=(root,), writable=(root,)
                ),
                cwd=root,
                env={"PATH": os.defpath, "HOME": str(root), "TMPDIR": str(root)},
                check=True,
                timeout=5,
            )
        out = campaign_directory(args.out, resume=args.resume)
        with (out / ".campaign.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            manifest = load_manifest(
                out, plan | {"codex_version": version}, {"codex_binary": str(codex.binary)}
            )
            write_json(out / "manifest.json", manifest)
            print(f"Campaign output: {out}", flush=True)
            run_campaign(out, manifest, cases, codex, args.workers)
    except KeyboardInterrupt:
        print("Interrupted. Completed stages can be resumed with --resume.", file=sys.stderr)
        return 130
    except (OSError, RuntimeError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        parser.exit(1, f"Campaign stopped | {exc}\n")
    print(f"Results saved to {out / 'comparison.md'}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
