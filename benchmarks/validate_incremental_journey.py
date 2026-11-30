"""Verify an incremental benchmark seed and its private reference patches."""

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent
REPO = ROOT.parent


def evaluate(workspace, paths, xml):
    env = {
        **os.environ,
        "PYTHONPATH": str(workspace / "src"),
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "-p",
            "no:cacheprovider",
            "-o",
            "pythonpath=",
            "-o",
            "junit_family=xunit1",
            f"--rootdir={workspace}",
            f"--junitxml={xml}",
            *map(str, paths),
        ],
        cwd=workspace,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", default="parcel-dispatch")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    manifest = json.loads((ROOT / "manifest.json").read_text())["repositories"][
        args.repo
    ]
    assets = ROOT / "evaluator_assets" / args.repo
    seed = ROOT / "seed_repos" / args.repo
    labels = json.loads((assets / "measurement_labels.json").read_text())["tests"]
    rows = []
    with tempfile.TemporaryDirectory(prefix="gatekeeper-reference-", dir=ROOT) as work:
        scratch = Path(work)
        workspace = scratch / "workspace"
        shutil.copytree(
            seed, workspace, ignore=shutil.ignore_patterns(".git", "__pycache__")
        )
        subprocess.run(["git", "init", "-q"], cwd=workspace, check=True)
        xml = scratch / "results.xml"
        matched_cases = set()
        public = [workspace / "tests"]
        baseline = evaluate(workspace, public, xml)
        if baseline.returncode:
            raise ValueError(baseline.stdout + baseline.stderr)
        baseline_count = len(list(ET.parse(xml).iter("testcase")))
        accumulated = []
        for stage, info in manifest["stages"].items():
            patch = assets / "reference_solutions" / f"{stage}.patch"
            test = assets / "hidden_tests" / f"test_{stage}.py"
            negative = evaluate(workspace, [test], xml)
            if negative.returncode != 1:
                raise ValueError(
                    f"{stage} does not fail as a test before its patch\n{negative.stdout}"
                )
            numstat = subprocess.check_output(
                ["git", "apply", "--numstat", str(patch)], cwd=workspace, text=True
            )
            stats = [line.split("\t") for line in numstat.splitlines()]
            paths = [path for _, _, path in stats]
            if sorted(paths) != sorted(info["touched_source_files"]):
                raise ValueError(f"Unexpected patch paths in {stage}")
            subprocess.run(
                ["git", "apply", "--whitespace=error-all", str(patch)],
                cwd=workspace,
                check=True,
            )
            accumulated.append(test)
            positive = evaluate(workspace, [*public, *accumulated], xml)
            if positive.returncode:
                raise ValueError(
                    f"{stage} reference failed\n{positive.stdout}\n{positive.stderr}"
                )
            cases = list(ET.parse(xml).iter("testcase"))
            current = {
                f"{test.name}::{case.get('name')}"
                for case in cases
                if Path(case.get("file", "")).name == test.name
            }
            if not current or current != set(labels).intersection(current):
                raise ValueError(
                    f"Missing case labels in {stage}: {current - set(labels)}"
                )
            matched_cases.update(current)
            rows.append(
                {
                    "stage": stage,
                    "title": info["title"],
                    "seed_tests": baseline_count,
                    "new_acceptance_tests": len(current),
                    "cumulative_tests_passed": len(cases),
                    "passed_after_patch": True,
                    "failed_before_patch": True,
                    "changed_files": paths,
                    "additions": sum(int(a) for a, _, _ in stats),
                    "deletions": sum(int(b) for _, b, _ in stats),
                }
            )
            print(stage, info["title"], len(paths), len(cases), flush=True)
        if matched_cases != set(labels):
            raise ValueError(f"Unused labels: {set(labels) - matched_cases}")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(
            {
                "repo": args.repo,
                "production_files": manifest["production_files_count"],
                "stages": rows,
            },
            stream,
            indent=2,
        )
        stream.write("\n")


if __name__ == "__main__":
    main()
