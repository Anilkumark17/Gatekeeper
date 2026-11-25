"""Test execution evidence shared by repair and persistent reasoning checks."""

from __future__ import annotations

import re
import subprocess
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from gatekeeper_graph.vitest import VitestReport


@dataclass(frozen=True)
class SuiteEvidence:
    passed: bool
    names: Counter[str]
    skipped: int


def run_suite(
    root: Path, runner: str, report_path: Path, tests: tuple[str, ...] = ()
) -> SuiteEvidence:
    command = ["node", "--test", "--test-reporter=tap", *tests]
    if runner == "vitest":
        command = [
            "node",
            str(root / "node_modules/vitest/vitest.mjs"),
            "run",
            *tests,
            "--reporter=json",
            f"--outputFile={report_path}",
        ]
    result = subprocess.run(
        command, cwd=root, capture_output=True, text=True, timeout=30, check=False
    )
    if runner == "vitest":
        report = VitestReport.model_validate_json(report_path.read_bytes())
        assertions = [test for suite in report.testResults for test in suite.assertionResults]
        names = Counter(test.fullName for test in assertions if test.status in {"passed", "failed"})
        skipped = sum(test.status not in {"passed", "failed"} for test in assertions)
        passed = (
            result.returncode == 0
            and report.success
            and not report.numUnhandledErrors
            and not report.numFailedTests
        )
    else:
        labels = re.findall(r"(?m)^\s*# Subtest: (.+)", result.stdout)
        names = Counter(name for name in labels if not (root / name).is_file())
        omitted = re.findall(r"(?m)^\s*(?:not )?ok \d+ - (.*?) # (?:SKIP|TODO)\b", result.stdout)
        names.subtract(omitted)
        names = +names
        skipped = sum(map(int, re.findall(r"(?m)^# (?:skipped|todo) (\d+)", result.stdout)))
        passed = result.returncode == 0
    return SuiteEvidence(bool(passed and names), names, skipped)
