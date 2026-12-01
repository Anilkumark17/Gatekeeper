"""Run selected RealisticEditBench checks and return per-test outcomes."""

from __future__ import annotations

import json
import os
import runpy
import sys
import unittest
from pathlib import Path


def django_node(label: str) -> str:
    module, cls, method = label.rsplit(".", 2)
    return f"tests/{module.replace('.', '/')}.py::{cls}::{method}"


def django_label(node: str) -> str:
    file, cls, method = node.split("::")
    module = file.removeprefix("tests/").removesuffix(".py").replace("/", ".")
    return f"{module}.{cls}.{method}"


def django_checks(root: Path, selectors: list[str], results: dict) -> int:
    class Results(unittest.TextTestResult):
        def stopTest(self, test):
            super().stopTest(test)
            node = django_node(test.id())
            failures = [case for case, _ in self.failures + self.errors]
            if any(case is test or getattr(case, "test_case", None) is test for case in failures):
                outcome = "failed"
            elif any(case is test for case, _ in self.skipped):
                outcome = "skipped"
            elif any(case is test for case, _ in self.expectedFailures):
                outcome = "xfail"
            elif test in self.unexpectedSuccesses:
                outcome = "failed"
            else:
                outcome = "passed"
            results[node] = {"setup": "passed", "call": outcome, "teardown": "passed"}

    unittest.TextTestRunner.resultclass = Results
    script = root / "tests/runtests.py"
    sys.path.insert(0, str(script.parent))
    sys.argv = [str(script), "--parallel=1", "--noinput", *map(django_label, selectors)]
    runpy.run_path(str(script), run_name="__main__")
    return 0


def main() -> int:
    project, receipt, bootstrap, *selectors = sys.argv[1:]
    collect_only = selectors[:1] == ["--collect-only"]
    if collect_only:
        selectors = selectors[1:]
    root = Path.cwd()
    sys.path.insert(0, str(root))
    if project == "matplotlib":
        sys.path.insert(0, str(root / "lib"))
    results = {}
    collected = None
    try:
        if project == "django":
            status = django_checks(root, selectors, results)
        else:
            import pytest

            evidence = runpy.run_path(bootstrap)["PublicResults"]()
            plugins = [evidence]
            if project == "astropy":
                plugins.extend(
                    ["pytest_astropy_header.display", "pytest_doctestplus.plugin",
                     "pytest_remotedata.plugin"]
                )
            config = next(
                (
                    name
                    for name in ("pytest.ini", "pyproject.toml", "setup.cfg")
                    if (root / name).is_file()
                ),
                os.devnull,
            )
            status = pytest.main(
                [
                    "-c",
                    config,
                    "-o",
                    "addopts=",
                    "-p",
                    "no:cacheprovider",
                    "--tb=short",
                    "-q",
                    *(["--collect-only"] if collect_only else []),
                    "--",
                    *selectors,
                ],
                plugins=plugins,
            )
            results = evidence.results
            collected = evidence.collected
    finally:
        Path(receipt).write_text(
            json.dumps(
                {
                    "collected": sorted(results) if collected is None else collected,
                    "results": results,
                }
            ),
            encoding="utf-8",
        )
    return int(status)


if __name__ == "__main__":
    raise SystemExit(main())
