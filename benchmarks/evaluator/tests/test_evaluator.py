"""
Unit tests for the benchmark evaluator and negative isolation proofs.
"""

import os
import shutil
import tempfile
import pytest
from pathlib import Path

from benchmarks.evaluator.isolation import verify_workspace_isolation, assert_isolated, IsolationViolationError
from benchmarks.evaluator.run_evaluator import run_evaluation

BASE_DIR = Path(__file__).resolve().parent.parent.parent
ASSETS_DIR = BASE_DIR / "evaluator_assets"
SEED_DIR = BASE_DIR / "seed_repos"


def test_evaluator_valid_stage_pass():
    # Evaluate stage_01 reference solution in an isolated workspace snapshot outside assets
    with tempfile.TemporaryDirectory() as tmp_dir:
        workspace_snapshot = Path(tmp_dir) / "cafe-snapshot"
        shutil.copytree(ASSETS_DIR / "cafe-management" / "reference_solutions" / "stage_01", workspace_snapshot)

        report = run_evaluation(
            workspace_path=workspace_snapshot,
            repo_name="cafe-management",
            stage_id="stage_01",
            assets_dir=ASSETS_DIR
        )
        assert report.status == "PASS"
        assert report.summary.passed >= 1
        assert report.summary.failed == 0
        assert len(report.baseline_regressions) == 0
        assert "CAFE-REQ-001" in report.requirements["active"]
        assert report.requirements["results"]["CAFE-REQ-001"] == "PASS"


def test_evaluator_negative_stage_check():
    # Evaluate seed workspace for stage_01 -> must fail because feature is absent
    seed_workspace = SEED_DIR / "cafe-management"
    report = run_evaluation(
        workspace_path=seed_workspace,
        repo_name="cafe-management",
        stage_id="stage_01",
        assets_dir=ASSETS_DIR
    )
    assert report.status == "FAIL"
    assert report.summary.failed >= 1


def test_negative_isolation_leak_detection():
    # Prove that an agent workspace containing leaked hidden_tests or evaluator assets is rejected
    with tempfile.TemporaryDirectory() as tmp_dir:
        fake_workspace = Path(tmp_dir) / "agent_workspace"
        fake_workspace.mkdir()

        # Legitimate source file
        (fake_workspace / "src").mkdir()
        (fake_workspace / "src" / "app.py").write_text("print('hello')")

        # 1. Clean workspace passes isolation
        is_isolated, violations = verify_workspace_isolation(fake_workspace, ASSETS_DIR)
        assert is_isolated is True
        assert len(violations) == 0

        # 2. Leaked hidden_tests folder inside workspace -> must be rejected
        leaked_dir = fake_workspace / "hidden_tests"
        leaked_dir.mkdir()
        is_isolated, violations = verify_workspace_isolation(fake_workspace, ASSETS_DIR)
        assert is_isolated is False
        assert any("hidden_tests" in v for v in violations)

        with pytest.raises(IsolationViolationError):
            assert_isolated(fake_workspace, ASSETS_DIR)

        shutil.rmtree(leaked_dir)

        # 3. Symlink targeting evaluator assets -> must be detected and rejected
        symlink_target = fake_workspace / "sneaky_symlink"
        os.symlink(ASSETS_DIR / "cafe-management" / "hidden_tests", symlink_target)
        is_isolated, violations = verify_workspace_isolation(fake_workspace, ASSETS_DIR)
        assert is_isolated is False
        assert any("Symlink" in v for v in violations)


def test_negative_isolation_inside_assets():
    # If a workspace path is set directly to an evaluator asset directory, fail isolation
    bad_workspace = ASSETS_DIR / "cafe-management" / "hidden_tests"
    is_isolated, violations = verify_workspace_isolation(bad_workspace, ASSETS_DIR)
    assert is_isolated is False
    assert any("inside evaluator assets" in v for v in violations)
