"""
Master validation and manifest generation script for the 30-stage Gatekeeper benchmark.
"""

import os
import sys
import json
import shutil
import tempfile
import subprocess
import hashlib
from pathlib import Path
from typing import Dict, Any, List

BASE_DIR = Path(__file__).resolve().parent.parent
BENCHMARKS_DIR = BASE_DIR / "benchmarks"
SEED_REPOS_DIR = BENCHMARKS_DIR / "seed_repos"
ASSETS_DIR = BENCHMARKS_DIR / "evaluator_assets"
MANIFEST_PATH = BENCHMARKS_DIR / "manifest.json"
REPORT_PATH = BENCHMARKS_DIR / "VALIDATION_REPORT.json"

sys.path.insert(0, str(BASE_DIR))
from benchmarks.evaluator.run_evaluator import run_evaluation


def count_code_metrics(repo_src_dir: Path):
    file_count = 0
    nonblank_loc = 0
    subsystems = set()

    for root, dirs, files in os.walk(repo_src_dir):
        if "__pycache__" in root:
            continue
        rel_root = Path(root).relative_to(repo_src_dir)
        parts = rel_root.parts
        if len(parts) >= 2:
            subsystems.add(parts[1])
        for f in files:
            if f.endswith(".py"):
                file_count += 1
                fp = Path(root) / f
                with open(fp, "r", encoding="utf-8", errors="ignore") as file_obj:
                    lines = [line.strip() for line in file_obj.readlines()]
                    nonblank_loc += len([line for line in lines if line and not line.startswith("#")])

    return file_count, nonblank_loc, sorted(list(subsystems))


def get_git_commit_hash(repo_dir: Path) -> str:
    res = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo_dir, capture_output=True, text=True, check=True)
    return res.stdout.strip()


def compute_stage_touched_files(prev_stage_dir: Path, curr_stage_dir: Path) -> List[str]:
    touched = []
    # Compare files in curr_stage_dir with prev_stage_dir
    for root, _, files in os.walk(curr_stage_dir / "src"):
        if "__pycache__" in root:
            continue
        for f in files:
            if f.endswith(".py"):
                curr_fp = Path(root) / f
                rel_path = curr_fp.relative_to(curr_stage_dir)
                prev_fp = prev_stage_dir / rel_path
                if not prev_fp.exists():
                    touched.append(str(rel_path))
                else:
                    if curr_fp.read_bytes() != prev_fp.read_bytes():
                        touched.append(str(rel_path))
    return sorted(touched)


def main():
    print("=" * 70)
    print("Starting Gatekeeper 30-Stage Benchmark Validation")
    print("=" * 70)

    repositories = [
        {"name": "cafe-management", "stages_count": 5, "public_cmd": "pytest"},
        {"name": "ecommerce-platform", "stages_count": 10, "public_cmd": "pytest"},
        {"name": "banking-system", "stages_count": 15, "public_cmd": "pytest"},
    ]

    manifest = {
        "version": "1.0.0",
        "evaluator_version": "1.0.0",
        "language": "python",
        "evaluator_command": "python3 benchmarks/evaluator/run_evaluator.py --workspace {workspace} --repo {repo} --stage {stage}",
        "repositories": {}
    }

    validation_results = {
        "timestamp": "2026-11-29T11:00:00Z",
        "total_repositories": 3,
        "total_stages": 30,
        "seed_tests_passed": True,
        "all_stages_passed": True,
        "negative_tests_passed": True,
        "repositories": {}
    }

    for repo_info in repositories:
        repo_name = repo_info["name"]
        stages_count = repo_info["stages_count"]
        seed_path = SEED_REPOS_DIR / repo_name
        repo_assets = ASSETS_DIR / repo_name

        print(f"\n---> Validating {repo_name} ({stages_count} stages)...")

        # 1. Run public tests on seed commit
        seed_test_proc = subprocess.run([sys.executable, "-m", "pytest"], cwd=seed_path, capture_output=True, text=True)
        if seed_test_proc.returncode != 0:
            print(f"FAILED seed public tests for {repo_name}!\n{seed_test_proc.stdout}\n{seed_test_proc.stderr}")
            validation_results["seed_tests_passed"] = False
            sys.exit(1)
        print(f"  [x] Seed public tests passed.")

        seed_commit_hash = get_git_commit_hash(seed_path)
        src_files, nonblank_loc, modules_list = count_code_metrics(seed_path / "src")

        # Load requirements
        req_path = repo_assets / "requirements.json"
        with open(req_path, "r", encoding="utf-8") as rf:
            req_data = json.load(rf)

        repo_manifest = {
            "name": repo_name,
            "seed_commit": seed_commit_hash,
            "public_test_command": repo_info["public_cmd"],
            "production_files_count": src_files,
            "nonblank_source_loc": nonblank_loc,
            "subsystems_count": len(modules_list),
            "subsystems": modules_list,
            "stages": {}
        }

        repo_val_report = {
            "seed_commit": seed_commit_hash,
            "metrics": {
                "production_files": src_files,
                "nonblank_loc": nonblank_loc,
                "subsystems": modules_list
            },
            "stages": {}
        }

        cumulative_touched = set()

        for s_idx in range(1, stages_count + 1):
            stage_id = f"stage_{s_idx:02d}"
            prompt_file = repo_assets / "prompts" / f"prompt_{s_idx:02d}.md"
            hidden_test_file = repo_assets / "hidden_tests" / f"test_{stage_id}.py"
            ref_stage_dir = repo_assets / "reference_solutions" / stage_id
            prev_dir = repo_assets / "reference_solutions" / f"stage_{s_idx-1:02d}" if s_idx > 1 else seed_path

            # Compute touched files
            touched = compute_stage_touched_files(prev_dir, ref_stage_dir)
            cumulative_touched.update(touched)

            # Compute patch hash
            patch_content = "\n".join([f"{f}: {(ref_stage_dir / f).stat().st_size}" for f in touched]).encode("utf-8")
            patch_hash = hashlib.sha256(patch_content).hexdigest()[:16]

            # 1. Run positive evaluation in an isolated workspace snapshot
            with tempfile.TemporaryDirectory() as tmp_dir:
                workspace_copy = Path(tmp_dir) / f"{repo_name}_{stage_id}"
                shutil.copytree(ref_stage_dir, workspace_copy)

                report = run_evaluation(
                    workspace_path=workspace_copy,
                    repo_name=repo_name,
                    stage_id=stage_id,
                    assets_dir=ASSETS_DIR,
                    run_regressions=True
                )

                if report.status != "PASS":
                    print(f"  [!] Stage {stage_id} FAILED positive evaluation!\n{report.failures}")
                    validation_results["all_stages_passed"] = False
                    sys.exit(1)

            # 2. Run negative check: test_stage_{s} on prev stage
            neg_proc = subprocess.run(
                [sys.executable, "-m", "pytest", str(hidden_test_file), "-q"],
                cwd=str(prev_dir),
                env=dict(os.environ, PYTHONPATH=str(prev_dir / "src")),
                capture_output=True,
                text=True
            )
            if neg_proc.returncode == 0:
                print(f"  [!] Stage {stage_id} hidden test unexpectedly PASSED on previous stage!")
                validation_results["negative_tests_passed"] = False
                sys.exit(1)

            stage_meta = req_data["stages"][stage_id]
            repo_manifest["stages"][stage_id] = {
                "prompt_id": f"prompt_{s_idx:02d}",
                "prompt_file": f"evaluator_assets/{repo_name}/prompts/prompt_{s_idx:02d}.md",
                "active_requirements": stage_meta.get("active_requirements", []),
                "superseded_requirements": stage_meta.get("superseded_requirements", []),
                "expected_relevant_modules": stage_meta.get("expected_relevant_modules", []),
                "reference_patch_id": f"patch_{stage_id}",
                "reference_patch_hash": patch_hash,
                "touched_source_files": touched
            }

            repo_val_report["stages"][stage_id] = {
                "status": "PASS",
                "negative_check": "PASS (properly rejected by previous stage)",
                "active_requirements": stage_meta.get("active_requirements", []),
                "touched_files_count": len(touched),
                "touched_files": touched
            }

            print(f"  [x] Stage {stage_id}: Positive PASS, Negative PASS (touched {len(touched)} files)")

        repo_manifest["cumulative_touched_files_count"] = len(cumulative_touched)
        manifest["repositories"][repo_name] = repo_manifest
        validation_results["repositories"][repo_name] = repo_val_report
        print(f"  [x] {repo_name} fully validated! Cumulative touched files: {len(cumulative_touched)} / {src_files}")

    # Freeze manifest
    with open(MANIFEST_PATH, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2)
    print(f"\nManifest successfully written and frozen to {MANIFEST_PATH}")

    # Write report
    with open(REPORT_PATH, "w", encoding="utf-8") as f:
        json.dump(validation_results, f, indent=2)
    print(f"Validation report written to {REPORT_PATH}")

    print("\n" + "=" * 70)
    print("ALL 30 STAGES ACROSS 3 REPOSITORIES SUCCESSFULLY VALIDATED!")
    print("=" * 70)


if __name__ == "__main__":
    main()
