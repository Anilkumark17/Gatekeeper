"""Vitest report validation, probe safeguards, and the real shop workflow."""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from gatekeeper_graph.cli import main
from gatekeeper_graph.diagnosis import _write_report
from gatekeeper_graph.vitest import Failure, VitestReport, VitestRunner, failure_question, failures

FIXTURES = Path(__file__).parent / "fixtures"
TEST = "tests/discount.vitest.test.mjs"
TITLE = "checkout applies the advertised discount before tax"


def _report(root: Path, status: str = "failed") -> dict[str, object]:
    return {
        "success": status == "passed",
        "numFailedTests": int(status == "failed"),
        "testResults": [
            {
                "name": str(root / TEST),
                "status": status,
                "assertionResults": [
                    {
                        "fullName": TITLE,
                        "status": status,
                        "failureMessages": [
                            f"AssertionError: wrong total\n    at {root}/{TEST}:5:36"
                        ],
                    }
                ],
            }
        ],
    }


def test_failure_report_preserves_error_and_normalizes_stack(tmp_path: Path) -> None:
    report = VitestReport.model_validate(_report(tmp_path))
    failed = failures(report, tmp_path)
    assert failed[0].file == TEST
    assert failed[0].name == TITLE
    question = failure_question(failed, tmp_path)
    assert f"at {TEST}:5:36" in question
    assert "AssertionError: wrong total" in question


@pytest.mark.parametrize("invalid", ["passing", "outside-root", "multiple-files", "malformed"])
def test_invalid_report_cli(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], invalid: str
) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    data = _report(root, "passed" if invalid == "passing" else "failed")
    if invalid == "outside-root":
        data = _report(tmp_path / "elsewhere")
    if invalid == "multiple-files":
        other = _report(root / "other")
        data["testResults"] += other["testResults"]
    report = tmp_path / "input.json"
    report.write_text("broken json" if invalid == "malformed" else json.dumps(data))
    output = tmp_path / "suggestions.json"
    assert (
        main(
            [
                "diagnose",
                "--vitest-report",
                str(report),
                "--graph",
                str(tmp_path / "graph.json"),
                "--root",
                str(root),
                "--baseline",
                str(root),
                "--out",
                str(output),
            ]
        )
        == 2
    )
    assert capsys.readouterr().err
    assert not output.exists()


@pytest.mark.parametrize(
    ("status", "errors", "exit_code"),
    [("passed", 0, 0), ("skipped", 0, 2), ("missing", 0, 2), ("passed", 1, 2), ("failed", 0, 1)],
)
def test_probe_requires_original_assertions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, status: str, errors: int, exit_code: int
) -> None:
    cli = tmp_path / "node_modules/vitest/vitest.mjs"
    cli.parent.mkdir(parents=True)
    cli.touch()
    responses = [_report(tmp_path), _report(tmp_path, status)]
    if status == "missing":
        responses[1]["testResults"] = []
    responses[1]["numUnhandledErrors"] = errors

    def run(command: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        data = responses.pop(0)
        path = Path(
            next(arg.split("=", 1)[1] for arg in command if arg.startswith("--outputFile="))
        )
        path.write_text(json.dumps(data))
        return subprocess.CompletedProcess(command, 0 if data["success"] else 1, "Vitest output")

    monkeypatch.setattr("gatekeeper_graph.vitest.subprocess.run", run)
    runner = VitestRunner([Failure(file=TEST, name=TITLE, messages=("wrong total",))])
    assert runner(tmp_path, Path(TEST)).returncode == 1
    assert runner(tmp_path, Path(TEST)).returncode == exit_code


def test_atomic_output_keeps_previous_result_on_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "suggestions.json"
    path.write_text("previous result")

    def fail(source: object, destination: object) -> None:
        raise OSError("write failed")

    monkeypatch.setattr("gatekeeper_graph.diagnosis.os.replace", fail)
    with pytest.raises(OSError, match="write failed"):
        _write_report(path, "new result")
    assert path.read_text() == "previous result"
    assert list(tmp_path.iterdir()) == [path]


def test_vitest_discount_diagnosis(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    modules = os.environ.get("GATEKEEPER_TEST_VITEST_MODULES")
    if not modules or not (Path(modules) / "vitest/vitest.mjs").is_file():
        pytest.skip("set GATEKEEPER_TEST_VITEST_MODULES to installed Vitest node_modules")
    root = tmp_path / "shop"
    shutil.copytree(FIXTURES / "shop", root)
    shutil.copytree(FIXTURES / "shop_vitest", root, dirs_exist_ok=True)
    shutil.copytree(modules, root / "node_modules", symlinks=True)
    constants = root / "src/constants.js"
    constants.write_text(
        constants.read_text().replace("DISCOUNT_RATE = 0.1;", "DISCOUNT_RATE = 0.01;")
    )
    original = constants.read_bytes()
    report = tmp_path / "vitest.json"
    run = subprocess.run(
        [
            "node",
            str(root / "node_modules/vitest/vitest.mjs"),
            "run",
            TEST,
            "--reporter=json",
            f"--outputFile={report}",
        ],
        cwd=root,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert run.returncode == 1, run.stdout + run.stderr
    graph = tmp_path / "graph.json"
    monkeypatch.setenv("GATEKEEPER_LLM_PROVIDER", "ollama_http")
    monkeypatch.setenv("GATEKEEPER_LLM_BASE_URL", "http://127.0.0.1:1")
    assert main(["build", str(root), "--out", str(graph)]) == 0
    capsys.readouterr()
    monkeypatch.chdir(tmp_path)
    assert (
        main(
            [
                "diagnose",
                "--vitest-report",
                str(report),
                "--graph",
                str(graph),
                "--root",
                str(root),
                "--baseline",
                str(FIXTURES / "shop"),
            ]
        )
        == 0
    )
    result = json.loads((tmp_path / "suggestions.json").read_text())
    assert result == json.loads(capsys.readouterr().out)
    assert result["suggested_fix"]["id"] == "src/constants.js#DISCOUNT_RATE"
    assert result["contracts"][0]["status"] == "failing"
    assert result["contracts"][0]["probe_status"] == "verified"
    before, after = result["vitest"]["runs"]
    assert before["assertions"][0]["status"] == "failed"
    assert after["assertions"][0]["status"] == "passed"
    assert result["probe"]["verified"] is True
    assert f"at {TEST}:5:36" in result["vitest"]["question"]
    assert constants.read_bytes() == original


def test_conditional_vitest_regression_gate(tmp_path: Path) -> None:
    from gatekeeper_graph.benchmark import Edit
    from gatekeeper_graph.repair import check_patch, conditional_repair

    modules = os.environ.get("GATEKEEPER_TEST_VITEST_MODULES")
    if not modules:
        pytest.skip("installed Vitest dependencies required")
    baseline = tmp_path / "baseline"
    shutil.copytree(FIXTURES / "shop", baseline)
    shutil.copytree(FIXTURES / "shop_vitest", baseline, dirs_exist_ok=True)
    root = tmp_path / "app"
    shutil.copytree(baseline, root)
    shutil.copytree(modules, root / "node_modules", symlinks=True)
    constants = root / "src/constants.js"
    constants.write_text(
        constants.read_text().replace("DISCOUNT_RATE = 0.1;", "DISCOUNT_RATE = 0.01;")
    )
    result = conditional_repair(
        root, "discount is wrong", baseline, "git", tmp_path / "work", runner="vitest"
    )
    assert result.accepted and not result.agent_called
    (root / "tests/additional.vitest.test.mjs").write_text(
        'import {test,expect} from "vitest";\n'
        'import {checkout} from "../src/main.js";\n'
        'test("larger cart",()=>expect(checkout("total",[200])).toBe("Till: $194.40 Total"));\n'
    )
    source = (root / "src/main.js").read_text()
    start = source.index("  const subtotal")
    end = source.index("\n}", start)
    assert not check_patch(
        root,
        (Edit(file="src/main.js", old=source[start:end], new='  return "Till: $97.20 Total";'),),
        runner="vitest",
    )
