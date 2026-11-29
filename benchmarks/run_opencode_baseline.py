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
from pathlib import Path
from typing import Dict, Any, List

# Ensure repository root is in python path
REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from benchmarks.evaluator.run_evaluator import run_evaluation

sys.path.insert(0, str(REPO_ROOT / "gatekeeper-graph" / "src"))

from gatekeeper_graph.memory.settings import Budget
from gatekeeper_graph.memory.opencode import OpenCode, OpenCodeConfig, add_options, options

def setup_workspace(seed_repo_path: Path, target_dir: Path) -> Path:
    """Creates a fresh isolated copy of the seed repo."""
    if target_dir.exists():
        shutil.rmtree(target_dir)
    target_dir.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(seed_repo_path, target_dir)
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
) -> Dict[str, Any]:
    """
    Runs benchmark stages for a given mode on a repository.
    """
    timestamp = int(time.time())
    run = uuid.uuid4().hex
    workspace_dir = workspaces_root / f"{repo_name}_{mode}_{timestamp}_{run[:8]}"
    seed_repo = seed_repos_dir / repo_name
    setup_workspace(seed_repo, workspace_dir)
    adapter = OpenCode(workspace_dir, workspaces_root / 'memory', run, mode,
                       config or OpenCodeConfig(timeout=timeout_sec), budget, auto=True)
    run_metadata = adapter.metadata()

    print(f"\n=======================================================")
    print(f"STARTING BENCHMARK: {repo_name} | MODE: {mode.upper()}")
    print(f"Workspace: {workspace_dir}")
    print(f"Stages: {stages}")
    print(f"=======================================================\n")

    stages_results = []
    repo_assets = assets_dir / repo_name

    for stage_num in stages:
        stage_id = f"stage_{stage_num:02d}"
        prompt_file = repo_assets / "prompts" / f"prompt_{stage_num:02d}.md"
        with open(prompt_file, "r", encoding="utf-8") as pf:
            prompt_text = pf.read().strip()

        print(f"\n--- [{mode.upper()}] Running Stage {stage_num:02d} ({stage_id}) ---")

        opencode_result = adapter.turn(prompt_text)

        # Evaluate correctness
        print(f"    [Evaluator] Running hidden tests for {stage_id}...")
        eval_report = run_evaluation(
            workspace_path=workspace_dir,
            repo_name=repo_name,
            stage_id=stage_id,
            assets_dir=assets_dir,
            run_regressions=True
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
        stages_results.append(stage_summary)

        print(f"    [Result] Stage {stage_id}: {eval_dict['status']} | Passed: {eval_dict['summary']['passed']}/{eval_dict['summary']['total_tests']} | Iterations: {opencode_result['iterations_count']} | Wall Time: {opencode_result['wall_time_seconds']}s | Tokens: in={opencode_result['totals']['input_tokens']}, out={opencode_result['totals']['output_tokens']}, cache_read={opencode_result['totals']['cache_read_tokens']}")

    return {
        "repo": repo_name,
        "mode": mode,
        "timestamp": timestamp,
        "workspace": str(workspace_dir),
        "run_metadata": run_metadata,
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
