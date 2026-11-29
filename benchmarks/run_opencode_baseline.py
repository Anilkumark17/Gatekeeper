#!/usr/bin/env python3
"""
OpenCode benchmark runner for Gatekeeper.

Runs sequential feature development against seeded repositories in independent,
continued, graph-only, or hybrid mode.

Measures:
- Correctness (evaluated via hidden test suite)
- Iteration count (steps/turns taken)
- Token consumption per step & total (input, output, reasoning, cache)
- Wall-clock time per step & total
- Tool usage breakdowns
"""

import sys
import json
import time
import shutil
import argparse
import uuid
import subprocess
import hashlib
from collections.abc import Callable
from contextlib import nullcontext
from pathlib import Path
from typing import Dict, Any, List

# Ensure repository root is in python path
REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from benchmarks.evaluator.run_evaluator import run_evaluation

sys.path.insert(0, str(REPO_ROOT / "gatekeeper-graph" / "src"))

from gatekeeper_graph.memory.settings import Budget
from gatekeeper_graph.memory.opencode import OpenCode, OpenCodeConfig, add_options, options
from gatekeeper_graph.memory.runner import cost, sample
from benchmarks.evaluator.measurement import correctness, model_measurement
from benchmarks.resource_sampling import ResourceSampler, summarize


def source_hashes(workspace: Path) -> dict[str, str]:
    return {
        p.relative_to(workspace).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in (workspace / "src").rglob("*.py")
        if p.is_file() and not p.is_symlink()
    }


def graph_bytes(path: Path) -> int:
    return sum(p.stat().st_size for p in path.parent.glob(path.name + "*") if p.is_file())


def observed_session(turn: dict) -> str | None:
    if turn["session_id"]:
        return turn["session_id"]
    ids = {event["session"] for event in turn["model_telemetry"]["events"]
           if event["type"] == "request" and event.get("session")
           and event.get("kind") in {"primary", "compaction"}}
    return next(iter(ids)) if len(ids) == 1 else None


def setup_workspace(seed_repo_path: Path, target_dir: Path) -> Path:
    """Creates a fresh isolated copy of the seed repo."""
    target_dir.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(seed_repo_path, target_dir,
                    ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache"))
    if not (target_dir / ".git").exists():
        subprocess.run(["git", "init", "--quiet"], cwd=target_dir, check=True)
        subprocess.run(["git", "add", "--all"], cwd=target_dir, check=True)
        subprocess.run(
            ["git", "-c", "user.name=Gatekeeper Benchmark", "-c",
             "user.email=benchmark@example.invalid", "-c", "commit.gpgsign=false",
             "-c", "core.hooksPath=/dev/null", "commit", "--quiet", "-m", "Benchmark seed"],
            cwd=target_dir, check=True,
        )
    return target_dir


def run_benchmark_for_mode(
    repo_name: str,
    mode: str,
    stages: List[int],
    assets_dir: Path,
    seed_repos_dir: Path,
    workspaces_root: Path,
    timeout_sec: float = 400,
    *,
    config: OpenCodeConfig | None = None,
    budget: Budget = Budget(),
    record_metrics: bool = False,
    sample_interval: float = 1.0,
    test_timeout: float = 60,
    on_start: Callable[[dict], None] | None = None,
    on_stage: Callable[[dict], None] | None = None,
    before_turn: Callable[[], None] | None = None,
    resume: tuple[dict, list[dict]] | None = None,
) -> Dict[str, Any]:
    """
    Runs benchmark stages for a given mode on a repository.
    """
    timestamp = int(time.time())
    seed_repo = seed_repos_dir / repo_name
    if resume:
        saved, earlier = resume
        workspace_dir = Path(saved["workspace"]).resolve(strict=True)
        if not workspace_dir.is_relative_to(workspaces_root.resolve()) or saved["mode"] != mode:
            raise ValueError("Saved trajectory is outside its original workspace or mode")
        run = saved["run_metadata"]["run"].split(":", 1)[1]
        snapshots = earlier[-1].get("source_snapshot_after") if earlier else None
        if snapshots is not None and source_hashes(workspace_dir) != snapshots:
            raise ValueError("Saved workspace contents changed since the last checkpoint")
    else:
        run = uuid.uuid4().hex
        workspace_dir = (workspaces_root / f"{repo_name}_{mode}_{timestamp}_{run[:8]}").resolve()
        setup_workspace(seed_repo, workspace_dir)
        earlier = []
    adapter = OpenCode(workspace_dir, workspaces_root / 'memory', run, mode,
                       config or OpenCodeConfig(timeout=timeout_sec), budget,
                       auto=True, trace_context=record_metrics)
    run_metadata = adapter.metadata()
    if resume:
        for key in ("revision", "model", "budget", "opencode_version", "run"):
            if run_metadata[key] != saved["run_metadata"][key]:
                raise ValueError(f"Saved trajectory has a different {key}")

    print(f"\n=======================================================")
    print(f"STARTING BENCHMARK: {repo_name} | MODE: {mode.upper()}")
    print(f"Workspace: {workspace_dir}")
    print(f"Stages: {stages}")
    print(f"=======================================================\n")

    stages_results = list(earlier)
    repo_assets = assets_dir / repo_name
    labels_file = repo_assets / "measurement_labels.json"
    labels = json.loads(labels_file.read_text()) if record_metrics and labels_file.is_file() else {}
    initial = saved["initial_graph"] if resume else None
    production = source_hashes(workspace_dir) if record_metrics else {}
    if record_metrics and adapter.memory is not None and not resume:
        started = time.monotonic()
        resources = sample()
        with ResourceSampler(sample_interval) as sampler:
            with adapter.memory.graph(budget) as graph:
                initial = graph.metrics()
            initial["store_bytes"] = graph_bytes(adapter.store_path)
        initial.update(seconds=time.monotonic() - started, resources=cost(resources),
                       sampled_resources=summarize(sampler.samples), samples=sampler.samples)
    if on_start and not resume:
        on_start({"repo": repo_name, "mode": mode, "workspace": str(workspace_dir),
                  "run_metadata": run_metadata, "initial_graph": initial,
                  "production_files_in_seed": len(production), "diagnosis_enabled": False,
                  "planned_stages": stages})
    previous_metrics = earlier[-1]["correctness"] if earlier else {}
    sessions = [sid for result in earlier if (sid := observed_session(result["opencode"]))]
    if resume and sessions and mode in {"continued", "hybrid"}:
        if not adapter.session_file.is_file() or adapter.session_file.read_text().strip() != sessions[0]:
            raise ValueError("Saved native session differs from the observed journey")

    for stage_num in stages:
        if before_turn:
            before_turn()
        stage_id = f"stage_{stage_num:02d}"
        prompt_file = repo_assets / "prompts" / f"prompt_{stage_num:02d}.md"
        with open(prompt_file, "r", encoding="utf-8") as pf:
            prompt_text = pf.read().strip()

        print(f"\n--- [{mode.upper()}] Running Stage {stage_num:02d} ({stage_id}) ---")

        started = time.monotonic()
        resources = sample()
        sampler = ResourceSampler(sample_interval) if record_metrics else None
        with sampler if sampler is not None else nullcontext():
            before = source_hashes(workspace_dir) if record_metrics else {}
            opencode_result = adapter.turn(prompt_text)
            after = source_hashes(workspace_dir) if record_metrics else {}
            eval_report = run_evaluation(
                workspace_path=workspace_dir,
                repo_name=repo_name,
                stage_id=stage_id,
                assets_dir=assets_dir,
                run_regressions=True,
                detailed=record_metrics,
                timeout=test_timeout if record_metrics else None,
                baseline_dir=seed_repo / "tests" if record_metrics else None,
            )
        eval_dict = eval_report.to_dict()

        # Check git changes
        git_diff_proc = subprocess.run(
            ["git", "status", "--short"],
            cwd=str(workspace_dir),
            capture_output=True,
            text=True
        )
        changed_files = [line.strip() for line in git_diff_proc.stdout.splitlines() if line.strip()]

        stage_summary = {
            "stage_id": stage_id,
            "stage_num": stage_num,
            "mode": mode,
            "evaluation_status": eval_dict["status"],
            "tests_summary": eval_dict["summary"],
            "failures": eval_dict["failures"],
            "regressions": eval_dict["baseline_regressions"],
            "opencode": opencode_result,
            "changed_files": changed_files
        }
        if record_metrics:
            sid = observed_session(opencode_result)
            expected_reuse = mode in {"continued", "hybrid"}
            consistent = bool(sid) and (
                sid == sessions[0] if expected_reuse and sessions else sid not in sessions
            )
            if sid:
                sessions.append(sid)
            previous_metrics = correctness(eval_dict, labels, previous_metrics)
            graph_result = opencode_result["graph"]
            graph_update = graph_result.get("update", {})
            materialized = set(graph_update.get("materialized_paths", ()))
            reads = set()
            for tool in opencode_result["tools"]:
                if tool["tool"] != "read" or tool["status"] != "completed":
                    continue
                args = tool.get("input") or {}
                name = args.get("path") or args.get("filePath")
                if isinstance(name, str):
                    path = (workspace_dir / name).resolve()
                    if path.is_relative_to(workspace_dir):
                        relative = path.relative_to(workspace_dir).as_posix()
                        if relative in before or relative in after:
                            reads.add(relative)
            assert sampler is not None
            stage_summary.update(
                evaluation=eval_dict,
                correctness=previous_metrics,
                model=model_measurement(opencode_result, labels.get("facts", {}).get(stage_id, {})),
                session_verified=consistent,
                prompt_hash=hashlib.sha256(prompt_text.encode()).hexdigest(),
                experiment_wall_seconds=time.monotonic() - started,
                resources=cost(resources),
                sampled_resources=summarize(sampler.samples),
                resource_samples=sampler.samples,
                graph_store_bytes=graph_bytes(adapter.store_path) if adapter.memory else None,
                source_snapshot_after=after,
                source_files_read=sorted(reads),
                source_files_changed=sorted(p for p in before.keys() | after.keys()
                                            if before.get(p) != after.get(p)),
                materialized_production_files=len(materialized & after.keys()) if graph_update else None,
                production_files=len(after),
                production_coverage=len(materialized & after.keys()) / len(after)
                if graph_update and after else None,
            )
            for step in opencode_result["steps"]:
                step["sampled_resources"] = summarize(sampler.samples, step["start_wall_time"],
                                                       step["finish_wall_time"])
        stages_results.append(stage_summary)
        if on_stage:
            on_stage(stage_summary)

        print(f"    [Result] Stage {stage_id}: {eval_dict['status']} | Passed: {eval_dict['summary']['passed']}/{eval_dict['summary']['total_tests']} | Iterations: {opencode_result['iterations_count']} | Wall Time: {opencode_result['wall_time_seconds']}s | Tokens: in={opencode_result['totals']['input_tokens']}, out={opencode_result['totals']['output_tokens']}, cache_read={opencode_result['totals']['cache_read_tokens']}")
        if record_metrics and (opencode_result["stop_reason"] in {"error", "unknown"} or
                               (not stage_summary["session_verified"] and
                                opencode_result["stop_reason"] != "timeout")):
            break

    return {
        "repo": repo_name,
        "mode": mode,
        "timestamp": timestamp,
        "workspace": str(workspace_dir),
        "run_metadata": run_metadata,
        "initial_graph": initial,
        "stages": stages_results
    }


def main():
    parser = argparse.ArgumentParser(description="Run OpenCode benchmarks")
    repositories = json.loads((REPO_ROOT / "benchmarks/manifest.json").read_text())["repositories"]
    parser.add_argument("--repo", default="cafe-management", choices=list(repositories))
    parser.add_argument("--mode", default="both",
                        choices=["independent", "continued", "both", "graph-only", "hybrid", "all"])
    parser.add_argument("--stages", default="1,2,3,4,5", help="Comma-separated stage numbers, e.g. 1,2,3,4,5")
    add_options(parser)
    parser.add_argument("--output-dir", default=str(REPO_ROOT / "benchmarks" / "results"))
    args = parser.parse_args()
    config, budget = options(args)

    stages = [int(s.strip()) for s in args.stages.split(",") if s.strip()]
    assets_dir = REPO_ROOT / "benchmarks" / "evaluator_assets"
    seed_repos_dir = REPO_ROOT / "benchmarks" / "seed_repos"
    workspaces_root = Path("/tmp/benchmarks_workspaces")
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    modes_to_run = {
        "both": ["independent", "continued"],
        "all": ["independent", "continued", "graph-only", "hybrid"],
    }.get(args.mode, [args.mode])
    all_results = {}

    for mode in modes_to_run:
        res = run_benchmark_for_mode(
            repo_name=args.repo,
            mode=mode,
            stages=stages,
            assets_dir=assets_dir,
            seed_repos_dir=seed_repos_dir,
            workspaces_root=workspaces_root,
            config=config,
            budget=budget
        )
        all_results[mode] = res
        out_file = output_dir / f"benchmark_{args.repo}_{mode}_{int(time.time())}.json"
        with open(out_file, "w", encoding="utf-8") as f:
            json.dump(res, f, indent=2)
        print(f"\n[Saved] Results written to {out_file}")

    # Comparative Summary
    print("\n" + "="*80)
    print(f"BENCHMARK COMPARISON SUMMARY: {args.repo}")
    print("="*80)
    print(f"{'Stage':<10} | {'Mode':<12} | {'Status':<6} | {'Pass/Total':<10} | {'Steps':<6} | {'Time(s)':<8} | {'In Tok':<8} | {'Out Tok':<8} | {'Cache Read':<10}")
    print("-" * 80)

    for mode in modes_to_run:
        for st in all_results[mode]["stages"]:
            s_id = st["stage_id"]
            stat = st["evaluation_status"]
            pt = f"{st['tests_summary']['passed']}/{st['tests_summary']['total_tests']}"
            steps = st["opencode"]["iterations_count"]
            wall = st["opencode"]["wall_time_seconds"]
            in_t = st["opencode"]["totals"]["input_tokens"]
            out_t = st["opencode"]["totals"]["output_tokens"]
            c_read = st["opencode"]["totals"]["cache_read_tokens"]
            print(f"{s_id:<10} | {mode:<12} | {stat:<6} | {pt:<10} | {steps:<6} | {wall:<8.1f} | {in_t:<8} | {out_t:<8} | {c_read:<10}")

    comparison_file = output_dir / f"comparison_{args.repo}_{int(time.time())}.json"
    with open(comparison_file, "w", encoding="utf-8") as f:
        json.dump(all_results, f, indent=2)
    print(f"\n[Saved] Full comparison written to {comparison_file}")


if __name__ == "__main__":
    main()
