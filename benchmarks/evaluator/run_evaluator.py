"""
Independent Benchmark Evaluator CLI and runner.
"""

import sys
import os
import json
import argparse
import subprocess
import time
from pathlib import Path
from typing import Dict, Any, List

from benchmarks.evaluator.models import EvaluationReport, TestSummary, TestFailure
from benchmarks.evaluator.isolation import verify_workspace_isolation, IsolationViolationError


def run_evaluation(
    workspace_path: Path,
    repo_name: str,
    stage_id: str,
    assets_dir: Path,
    run_regressions: bool = True
) -> EvaluationReport:
    start_time = time.time()
    workspace_path = workspace_path.resolve()
    assets_dir = assets_dir.resolve()
    repo_assets = assets_dir / repo_name

    if not repo_assets.exists():
        raise FileNotFoundError(f"Evaluator assets for repo {repo_name} not found at {repo_assets}")

    # 1. Enforce strict isolation
    is_isolated, violations = verify_workspace_isolation(workspace_path, assets_dir)
    if not is_isolated:
        duration = round(time.time() - start_time, 3)
        return EvaluationReport(
            status="FAIL",
            repo=repo_name,
            stage_id=stage_id,
            summary=TestSummary(total_tests=0, passed=0, failed=1, skipped=0, duration_seconds=duration),
            requirements={"active": [], "superseded": [], "results": {}},
            baseline_regressions=[],
            failures=[{"test_id": "isolation_check", "error": f"Isolation violations: {violations}"}]
        )

    # 2. Load requirements metadata
    req_file = repo_assets / "requirements.json"
    with open(req_file, "r", encoding="utf-8") as f:
        req_data = json.load(f)

    stage_metadata = req_data["stages"].get(stage_id)
    if not stage_metadata:
        raise ValueError(f"Stage {stage_id} not defined in {req_file}")

    active_reqs = stage_metadata.get("active_requirements", [])
    superseded_reqs = stage_metadata.get("superseded_requirements", [])

    # 3. Determine test files to run
    # Format of stage_id: "stage_01" -> 1
    stage_num = int(stage_id.split("_")[-1])
    hidden_dir = repo_assets / "hidden_tests"

    tests_to_run = []
    # If run_regressions is True, run stages 1..stage_num
    # Handling superseded stages:
    start_stage = 1 if run_regressions else stage_num
    for s in range(start_stage, stage_num + 1):
        # Check if stage requirements were fully superseded
        t_file = hidden_dir / f"test_stage_{s:02d}.py"
        if t_file.exists():
            tests_to_run.append((s, t_file))

    # 4. Run tests against workspace
    src_dir = workspace_path / "src"
    env = os.environ.copy()
    env["PYTHONPATH"] = str(src_dir)

    passed_count = 0
    failed_count = 0
    failures = []
    regressions = []
    req_results = {}

    for s_num, t_file in tests_to_run:
        cmd = [sys.executable, "-m", "pytest", str(t_file), "-q", "--tb=short"]
        proc = subprocess.run(cmd, env=env, cwd=str(workspace_path), capture_output=True, text=True)
        is_pass = (proc.returncode == 0)

        # Record pass/fail
        if is_pass:
            passed_count += 1
            if s_num == stage_num:
                for r in active_reqs:
                    if r not in req_results:
                        req_results[r] = "PASS"
        else:
            failed_count += 1
            f_detail = {
                "test_file": t_file.name,
                "stage": f"stage_{s_num:02d}",
                "output": proc.stdout + "\n" + proc.stderr
            }
            failures.append(f_detail)
            if s_num < stage_num:
                regressions.append(f"stage_{s_num:02d}")
            else:
                for r in active_reqs:
                    req_results[r] = "FAIL"

    duration = round(time.time() - start_time, 3)
    total_tests = passed_count + failed_count
    overall_status = "PASS" if (failed_count == 0 and passed_count > 0) else "FAIL"

    return EvaluationReport(
        status=overall_status,
        repo=repo_name,
        stage_id=stage_id,
        summary=TestSummary(
            total_tests=total_tests,
            passed=passed_count,
            failed=failed_count,
            skipped=0,
            duration_seconds=duration
        ),
        requirements={
            "active": active_reqs,
            "superseded": superseded_reqs,
            "results": req_results
        },
        baseline_regressions=regressions,
        failures=failures
    )


def main():
    parser = argparse.ArgumentParser(description="Gatekeeper Benchmark Evaluator")
    parser.add_argument("--workspace", required=True, type=Path, help="Path to workspace snapshot")
    parser.add_argument("--repo", required=True, type=str, help="Repository name (e.g. cafe-management)")
    parser.add_argument("--stage", required=True, type=str, help="Stage ID (e.g. stage_01)")
    parser.add_argument("--assets-dir", type=Path, default=Path(__file__).resolve().parent.parent / "evaluator_assets")
    parser.add_argument("--out", type=Path, default=None, help="Output JSON path")
    parser.add_argument("--no-regressions", action="store_true", help="Only run target stage test")

    args = parser.parse_args()

    report = run_evaluation(
        workspace_path=args.workspace,
        repo_name=args.repo,
        stage_id=args.stage,
        assets_dir=args.assets_dir,
        run_regressions=not args.no_regressions
    )

    report_json = json.dumps(report.to_dict(), indent=2)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(report_json)
    else:
        print(report_json)

    if report.status != "PASS":
        sys.exit(1)


if __name__ == "__main__":
    main()
