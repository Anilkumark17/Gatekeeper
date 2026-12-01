import json
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from benchmarks import run_realisticeditbench_codex_audited as audited
from benchmarks.run_realisticeditbench_codex_audited import classify, suite_verdict
from benchmarks.run_realisticeditbench_parallel import PASS
from benchmarks.run_synthetic_pipeline import write_json

FAILED = {**PASS, "call": "failed"}


def receipt(**tests):
    status = "failed" if FAILED in tests.values() else "passed"
    return {"status": status, "collected": list(tests), "tests": tests}


def test_passing_baseline_is_not_a_repair_task(tmp_path):
    def check(*args, **kwargs):
        raise AssertionError("Passing baselines should not schedule a reproducer")

    result = classify(
        tmp_path,
        {},
        check,
        ["target"],
        ["regression"],
        frozenset(),
        receipt(target=PASS, regression=PASS),
    )
    assert result == {"status": "baseline_passes"}


def test_failing_regression_is_a_repair_task_when_targets_pass(tmp_path):
    reproduction = receipt(regression=FAILED)

    def check(root, *, selectors_):
        assert root == tmp_path
        assert selectors_ == ["regression"]
        return reproduction

    result = classify(
        tmp_path,
        {},
        check,
        ["target"],
        ["regression", "guard"],
        frozenset(),
        receipt(target=PASS, regression=FAILED, guard=PASS),
    )
    assert result == {
        "status": "eligible",
        "reproducer_kind": "regression",
        "public": ["guard", "regression"],
        "reproduction": reproduction,
    }


def test_complete_collection_without_all_execution_receipts_is_unscored():
    run = receipt(target=PASS, regression={"setup": "passed"})
    assert suite_verdict(run, ["target", "regression"], frozenset()) is None


def test_broken_python_prefix_is_excluded_before_repair(tmp_path):
    def check(*args, **kwargs):
        raise AssertionError("A broken prefix has no reproducible test failure")

    (tmp_path / "module.py").write_text("if\n", encoding="utf-8")
    result = classify(
        tmp_path,
        {"modified_files": ["module.py"]},
        check,
        ["target"],
        ["regression"],
        frozenset(),
        {"status": "execution_error", "collected": [], "tests": {}},
    )
    assert result["status"] == "invalid_python"
    assert "module.py:1: SyntaxError" in result["detail"][0]


def test_audit_resume_reuses_reference_and_completed_prefix(tmp_path, monkeypatch):
    prefixes = []

    @contextmanager
    def checkout(folder, inputs, case, prefix):
        prefixes.append(prefix)
        if prefixes == [2, 0, 1]:
            raise KeyboardInterrupt
        yield folder

    def check(*args, selectors_, **kwargs):
        return receipt(**dict.fromkeys(selectors_, PASS))

    monkeypatch.setattr(audited, "checkout", checkout)
    monkeypatch.setattr(audited, "check_project", check)
    case = {
        "instance_id": "example__project-pull-1",
        "repo": "example/project",
        "url": "",
        "base_commit": "a" * 40,
        "num_stages": 2,
        "stage_locs": [1, 1],
        "fail_to_pass": ["target"],
        "pass_to_pass": ["regression"],
    }
    limits = audited.workflow.Limits()
    folder = tmp_path / "audit"
    with pytest.raises(KeyboardInterrupt):
        audited.audit_case(folder, tmp_path, case, limits)

    report = audited.audit_case(folder, tmp_path, case, limits)

    assert prefixes == [2, 0, 1, 1]
    assert [stage["status"] for stage in report["stages"]] == ["baseline_passes"] * 2


def test_repair_resume_recovers_results_and_archives_interrupted_arm(
    tmp_path, monkeypatch
):
    calls = []
    key = "example__project-pull-1"
    audits = {key: {"stages": [{"prior_edits": 2, "status": "eligible"}]}}
    cases = {key: {}}

    def repair(folder, inputs, case, audit, stage, arm, codex, limits):
        calls.append(arm)
        folder.mkdir(parents=True)
        if len(calls) == 2:
            (folder / "partial").touch()
            raise KeyboardInterrupt
        row = {
            "case": key,
            "prior_edits": 2,
            "arm": arm,
            "benchmark_verdict": "resolved",
        }
        write_json(folder / "result.json", row)
        return row

    monkeypatch.setattr(audited, "run_repair", repair)
    with pytest.raises(KeyboardInterrupt):
        audited.run_repairs(tmp_path, tmp_path, cases, audits, None, None)
    (tmp_path / "results.json").unlink()

    audited.run_repairs(tmp_path, tmp_path, cases, audits, None, None)

    assert calls == ["codex", "gatekeeper-codex", "gatekeeper-codex"]
    rows = json.loads((tmp_path / "results.json").read_text())
    assert [row["arm"] for row in rows] == list(audited.ARMS)
    assert len(list((tmp_path / "interrupted").rglob("partial"))) == 1


def test_manifest_allows_repair_after_preflight_and_rejects_settings_changes(tmp_path):
    limits = audited.workflow.Limits()
    inputs = tmp_path / "inputs"
    codex = SimpleNamespace(
        binary=tmp_path / "codex", model="model", reasoning_effort="low"
    )
    audited.save_manifest(tmp_path, {}, inputs, limits, None)
    audited.save_manifest(tmp_path, {}, inputs, limits, codex)

    codex.model = "other-model"
    with pytest.raises(ValueError, match="different Codex"):
        audited.save_manifest(tmp_path, {}, inputs, limits, codex)
    with pytest.raises(ValueError, match="different settings: limits"):
        audited.save_manifest(
            tmp_path, {}, inputs, audited.workflow.Limits(test_seconds=5), None
        )
