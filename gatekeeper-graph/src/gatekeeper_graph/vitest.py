"""Vitest JSON input and a local runner for isolated probes."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

from pydantic import BaseModel


class AssertionResult(BaseModel):
    fullName: str
    status: str
    failureMessages: tuple[str, ...] = ()


class SuiteResult(BaseModel):
    name: str
    status: str
    message: str = ""
    assertionResults: tuple[AssertionResult, ...] = ()


class VitestReport(BaseModel):
    success: bool
    testResults: tuple[SuiteResult, ...]
    numFailedTests: int = 0
    numUnhandledErrors: int = 0


class Failure(BaseModel):
    file: str
    name: str
    messages: tuple[str, ...]


def relative_test(name: str, root: Path) -> str:
    path = Path(name)
    return (
        (path if path.is_absolute() else root / path)
        .resolve()
        .relative_to(root.resolve())
        .as_posix()
    )


def failures(report: VitestReport, root: Path) -> list[Failure]:
    return [
        Failure(
            file=relative_test(suite.name, root),
            name=test.fullName,
            messages=test.failureMessages or (suite.message,),
        )
        for suite in report.testResults
        for test in suite.assertionResults
        if test.status == "failed"
    ]


def failure_question(selected: list[Failure], root: Path) -> str:
    text = "\n".join(
        f"Failing test {item.name} in {item.file}\n" + "\n".join(item.messages) for item in selected
    )
    return re.sub(r"\x1b\[[0-9;]*m", "", text).replace(root.resolve().as_posix() + "/", "")


class VitestRunner:
    def __init__(self, required: list[Failure]) -> None:
        self.failures = required
        self.required = {item.name for item in required}
        self.reports: list[dict[str, object]] = []

    def __call__(self, root: Path, test: Path) -> subprocess.CompletedProcess[str]:
        cli = root / "node_modules/vitest/vitest.mjs"
        if not cli.is_file():
            raise ValueError(
                "Vitest is not installed in the repository. Install its dependencies first."
            )
        report_path = root.parent / f"vitest-probe-{len(self.reports)}.json"
        result = subprocess.run(
            ["node", str(cli), "run", str(test), "--reporter=json", f"--outputFile={report_path}"],
            cwd=root,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=60,
            check=False,
        )
        if not report_path.is_file():
            raise ValueError(f"Vitest did not write a JSON report. {result.stdout}")
        report = VitestReport.model_validate_json(report_path.read_bytes())
        selected = [
            suite
            for suite in report.testResults
            if relative_test(suite.name, root) == test.as_posix()
        ]
        assertions = [item for suite in selected for item in suite.assertionResults]
        expected_status = "failed" if not self.reports else "passed"
        matching = {item.fullName for item in assertions if item.status == expected_status}
        valid = self.required.issubset(matching)
        if self.reports and result.returncode == 1:
            present = {item.fullName for item in assertions if item.status in {"passed", "failed"}}
            valid = self.required.issubset(present) and any(
                item.status == "failed" for item in assertions
            )
        # A zero exit code must include all original assertions passing.
        # A first-run failure must reproduce the failures from the input report.
        valid = valid and not report.numUnhandledErrors
        if result.returncode == 0:
            valid = valid and report.success and not report.numFailedTests
        self.reports.append(
            {
                "success": report.success,
                "test": test.as_posix(),
                "assertions": [item.model_dump(mode="json") for item in assertions],
                "exit_code": result.returncode,
                "outcome_valid": bool(valid),
            }
        )
        if not valid:
            return subprocess.CompletedProcess(
                result.args, 2, result.stdout + "\nRequired test outcomes were not reproduced."
            )
        return result

    def regression(self, root: Path) -> subprocess.CompletedProcess[str]:
        path = root.parent / "vitest-regression.json"
        result = subprocess.run(
            [
                "node",
                str(root / "node_modules/vitest/vitest.mjs"),
                "run",
                "--reporter=json",
                f"--outputFile={path}",
            ],
            cwd=root,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        report = VitestReport.model_validate_json(path.read_bytes())
        passed = {
            item.fullName
            for suite in report.testResults
            for item in suite.assertionResults
            if item.status == "passed"
        }
        if not report.success or report.numUnhandledErrors or not self.required.issubset(passed):
            return subprocess.CompletedProcess(result.args, 1, result.stdout, result.stderr)
        return result
