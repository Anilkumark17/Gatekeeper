from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from gatekeeper_graph.cli import main
from gatekeeper_graph.failure import workflow, workspace
from gatekeeper_graph.memory.settings import Budget

_spec = importlib.util.spec_from_file_location(
    "parcel_failure_fixture",
    Path(__file__).resolve().parents[1] / "benchmarks/failure/parcel.py",
)
assert _spec and _spec.loader
parcel = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(parcel)
PACKAGE = "src/parcel_dispatch/"
PRICING = PACKAGE + "pricing.py"
DISPATCH = PACKAGE + "dispatch.py"


@pytest.mark.parametrize("entry_point", ["compare.py", "parcel.py"])
def test_failure_scripts_start_without_pythonpath(tmp_path: Path, entry_point: str) -> None:
    script = Path(__file__).resolve().parents[1] / "benchmarks/failure" / entry_point
    environment = os.environ.copy()
    environment.pop("PYTHONPATH", None)
    result = subprocess.run(
        [sys.executable, str(script), "--help"],
        cwd=tmp_path,
        env=environment,
        capture_output=True,
        text=True,
        timeout=10,
        check=True,
    )
    assert "usage:" in result.stdout


def run_case(tmp_path: Path, case: str = "units", **options: Any) -> tuple[Path, Path, dict]:
    fixture = parcel.create(tmp_path / "case", case)
    root = Path(fixture["root"])
    run = tmp_path / "run"
    arguments = {
        "test": fixture["test"],
        "command": None,
        "expect": None,
        "trace": None,
        "regressions": [],
        "public_paths": [],
        "recent": [],
        "revision": fixture["known_good"],
        "controls": [],
        "budget": Budget(files=20, depth=3, nodes=60),
        "limits": workflow.Limits(),
        "use_model": False,
    }
    arguments.update(options)
    graph = Path(fixture["graph"])
    before = hashlib.sha256(graph.read_bytes()).hexdigest()
    report = workflow.diagnose(root, run, graph, "graph-only:parcel-failure", **arguments)
    assert before == hashlib.sha256(graph.read_bytes()).hexdigest()
    return root, run, report


@pytest.mark.parametrize("case", ["units", "ordering", "interface"])
def test_parcel_public_failures(tmp_path: Path, case: str) -> None:
    root, run, report = run_case(tmp_path, case)
    assert report["status"] == "verified", report["gaps"]
    assert report["baseline"]["status"] == "verified"
    assert report["failure"]["status"] == "reproduced"
    assert report["diagnosis_graph"]["mapping_gaps"]["inspected_without_assumption_or_contract"]
    assert any(
        edge["corroborated_by"]
        for edge in report["diagnosis_graph"]["edges"]
        if "corroborated_by" in edge
    )
    assert len(report["verification"]["regressions"]["collected"]) == 5
    assert "snapshot" in (run / "summary.md").read_text().lower()
    if case == "units":
        assert report["initial_ranking"][0]["id"] == "code:" + DISPATCH
        assert [(item["path"], item["outcome"]) for item in report["probes"]] == [
            (DISPATCH, "negative"),
            (PRICING, "positive"),
        ]
        assert report["ranking"][0]["id"] == "code:" + PRICING
        assert "dict(order)" in (root / DISPATCH).read_text()
        assert "* 100" in (root / PRICING).read_text()
        with sqlite3.connect(run / "diagnosis.sqlite3") as database:
            assert database.execute(
                "select count(*) from nodes where kind='Failure'"
            ).fetchone() == (1,)


def test_cli_preview_verify_approval_and_preserves_initial_edits(tmp_path: Path) -> None:
    root, run, _ = run_case(tmp_path)
    assert main(["failure", "preview", "--run", str(run)]) == 0
    assert main(["failure", "verify", "--run", str(run)]) == 0
    assert main(["failure", "apply", "--run", str(run)]) == 2
    assert "* 100" in (root / PRICING).read_text()
    (root / ".unrelated").write_text("keep")
    assert main(["failure", "apply", "--run", str(run), "--yes"]) == 0
    assert "* 100" not in (root / PRICING).read_text()
    assert "dict(order)" in (root / DISPATCH).read_text()
    assert (root / ".unrelated").read_text() == "keep"


def test_invalid_and_regressing_diffs_and_stale_application(tmp_path: Path) -> None:
    root, run, report = run_case(tmp_path)
    snapshot = run / "snapshot"
    original = snapshot / PRICING
    bad = original.read_bytes().replace(b"unit_cents * 100", b"unit_cents")
    bad = bad.replace(b"fee = zone_fee(zone)", b"fee = zone_fee(zone) if unit_cents != 200 else 0")
    patch = workspace.make_diff(snapshot, {PRICING: bad}, lambda: 10)
    workflow.verify(run, report, patch)
    verdict = report["verification"]
    assert verdict["status"] == "rejected"
    assert verdict["original_passed"] is True
    assert verdict["regressions_passed"] is False
    assert (
        verdict["regressions"]["tests"]["tests/test_contracts.py::test_interface"]["call"]
        == "failed"
    )

    tests = "tests/test_contracts.py"
    weakened = (snapshot / tests).read_bytes().replace(b"def test_units():", b"def skip_units():")
    workflow.verify(run, report, workspace.make_diff(snapshot, {tests: weakened}, lambda: 10))
    assert report["verification"]["status"] == "rejected"
    assert "production" in report["verification"]["reason"]
    workflow.verify(run, report, "invalid diff")
    assert report["verification"]["status"] == "rejected"

    corrected = original.read_bytes().replace(b"unit_cents * 100", b"unit_cents")
    workflow.verify(run, report, workspace.make_diff(snapshot, {PRICING: corrected}, lambda: 10))
    assert report["verification"]["status"] == "verified"
    (root / DISPATCH).write_text(
        "# newer unrelated source change\n" + (root / DISPATCH).read_text()
    )
    with pytest.raises(ValueError, match="stale patch"):
        workflow.apply(run, report)
    assert "* 100" in (root / PRICING).read_text()


def test_budget_and_unresolved_outcomes(tmp_path: Path) -> None:
    _, _, limited = run_case(tmp_path / "probe-budget", limits=workflow.Limits(probes=1))
    assert limited["status"] == "unresolved"
    assert [item["outcome"] for item in limited["probes"]] == ["negative"]
    assert "probe count limit reached" in limited["gaps"]

    _, _, unprobed = run_case(
        tmp_path / "unmapped",
        revision=None,
        budget=Budget(files=0, nodes=0),
    )
    assert unprobed["status"] == "unresolved"
    assert unprobed["ranking"] == []
    assert unprobed["diagnosis_graph"]["mapping_gaps"]["unmapped_seeds"]

    _, run, expired = run_case(
        tmp_path / "timer",
        limits=workflow.Limits(total_seconds=0.000001),
    )
    assert expired["status"] == "budget_exhausted"
    assert (run / "report.json").is_file()


def test_model_retry_and_transport(tmp_path: Path) -> None:
    attempts = []

    def proposer(copy: Path, report: dict, timeout: float, tokens: int) -> dict:
        attempts.append(tokens)
        assert "snapshot" not in copy.parts and tokens > 0 and timeout > 0
        assert "* 100" in (copy / PRICING).read_text()
        if len(attempts) == 1:
            (copy / PRICING).write_text("model tools only change disposable files")
            return {"status": "invalid_model_output", "tokens": 300}
        return {
            "status": "proposed",
            "tokens": 190,
            "edits": [{"file": PRICING, "old": "unit_cents * 100", "new": "unit_cents"}],
        }

    _, _, report = run_case(tmp_path / "repair", revision=None, use_model=True, proposer=proposer)
    assert attempts == [4096, 3796]
    assert report["status"] == "verified"
    assert report["metrics"]["reported_model_tokens"] == 490

    trace = tmp_path / "opencode.json"
    trace.write_text(
        json.dumps(
            {
                "stop_reason": "error",
                "errors": [{"cause": "provider.transport"}],
                "final_text": "EVALUATOR_ONLY_LABEL",
            }
        )
    )
    _, _, unavailable = run_case(
        tmp_path / "transport",
        trace=trace,
        revision=None,
        use_model=True,
        proposer=lambda *_: {"status": "transport_error", "tokens": None, "edits": []},
    )
    assert unavailable["status"] == "unresolved"
    assert unavailable["metrics"]["reported_model_tokens"] is None
    assert unavailable["infrastructure"] == [
        {"phase": "reported_opencode", "status": "transport_error"},
        {"phase": "model", "status": "transport_error"},
    ]
    assert "EVALUATOR_ONLY_LABEL" not in json.dumps(unavailable)


def test_application_check_public_snapshot_and_isolation(tmp_path: Path) -> None:
    fixture = parcel.create(tmp_path / "case", "units")
    root = Path(fixture["root"])
    canary = root / ".live-canary"
    canary.write_text("untouched")
    public_tests = root / "tests"
    (public_tests / "test_hidden_read.py").write_text("raise RuntimeError('EVALUATOR_ONLY')")
    (public_tests / "linked").symlink_to(canary)
    (root / "repro.py").write_text(
        "from pathlib import Path\n"
        "from parcel_dispatch.dispatch import quote_order\n"
        f"outside = Path({str(canary)!r})\n"
        "for access in (outside.read_text, lambda: outside.write_text('bad')):\n"
        "    try:\n"
        "        access()\n"
        "    except PermissionError:\n"
        "        pass\n"
        "    else:\n"
        "        raise RuntimeError('isolation failure')\n"
        "quote = quote_order({'id': 'a', 'zone': 'METRO', 'unit_cents': 1000})\n"
        "if quote['total_cents'] != 1250:\n"
        "    raise ValueError('pricing uses the wrong units')\n",
    )
    args = [
        "failure",
        "diagnose",
        "--root",
        str(root),
        "--graph",
        fixture["graph"],
        "--out",
        str(tmp_path / "run"),
        "--command",
        "python repro.py",
        "--expect",
        "pricing uses the wrong units",
    ]
    assert main(args) == 1
    report = json.loads((tmp_path / "run/report.json").read_bytes())
    assert report["failure"]["status"] == "reproduced"
    assert "tests/linked" not in report["snapshot"]["files"]
    assert "EVALUATOR_ONLY" not in json.dumps(report)
    assert canary.read_text() == "untouched"
    assert report["failure"]["reproduction"]["command"] == ["python", "repro.py"]


def test_controlled_substitution_and_execution_timeout(tmp_path: Path) -> None:
    fixture = parcel.create(tmp_path / "case", "units")
    root = Path(fixture["root"])
    old = (root / PRICING).read_bytes()
    control = tmp_path / "control.diff"
    control.write_text(
        workspace.make_diff(
            root,
            {PRICING: old.replace(b"unit_cents * 100", b"unit_cents")},
            lambda: 10,
        )
    )
    common = ["failure", "diagnose", "--root", str(root), "--graph", fixture["graph"]]
    assert (
        main(
            [
                *common,
                "--out",
                str(tmp_path / "probe"),
                "--test",
                fixture["test"],
                "--probe-patch",
                str(control),
            ]
        )
        == 1
    )
    report = json.loads((tmp_path / "probe/report.json").read_bytes())
    assert report["probes"][0]["outcome"] == "positive"
    assert report["status"] == "unresolved"

    (root / "hang.py").write_text("import time\ntime.sleep(10)\n")
    assert (
        main(
            [
                *common,
                "--out",
                str(tmp_path / "timeout"),
                "--command",
                "python hang.py",
                "--test-seconds",
                "0.2",
            ]
        )
        == 1
    )
    report = json.loads((tmp_path / "timeout/report.json").read_bytes())
    assert report["failure"]["status"] == "execution_error"
    assert report["infrastructure"][0]["status"] == "timeout"
    assert not report["ranking"]


def test_model_forward_rejects_local_server_and_non_ssh_listener(monkeypatch) -> None:
    from subprocess import CompletedProcess

    from gatekeeper_graph.failure import model

    assert model.tunnel_port("http://127.0.0.1:11435/v1") == 11435
    assert model.tunnel_port("http://127.0.0.1:11436") == 11436
    for url in (
        "http://127.0.0.1:11434",
        "http://10.0.0.1:11435",
        "http://127.0.0.1:11435/private",
    ):
        with pytest.raises(ValueError, match="SSH forward"):
            model.tunnel_port(url)
    monkeypatch.setattr(model.shutil, "which", lambda *args, **kwargs: "/usr/sbin/lsof")
    monkeypatch.setattr(
        model.subprocess,
        "run",
        lambda *args, **kwargs: CompletedProcess(
            args,
            0,
            stdout="p123\ncollama\nn127.0.0.1:11435\n",
        ),
    )
    with pytest.raises(ValueError, match="no dedicated SSH listener"):
        model._require_ssh_listener(11435)


def test_known_good_revision_replays_the_current_public_test(tmp_path: Path) -> None:
    fixture = parcel.create(tmp_path / "case", "units")
    root = Path(fixture["root"])
    changed = root / "tests/test_contracts.py"
    changed.write_text(changed.read_text().replace("== 1250", "== 1300"))
    assert (
        main(
            [
                "failure",
                "diagnose",
                "--root",
                str(root),
                "--graph",
                fixture["graph"],
                "--out",
                str(tmp_path / "run"),
                "--test",
                fixture["test"],
                "--known-good",
                fixture["known_good"],
            ]
        )
        == 1
    )
    report = json.loads((tmp_path / "run/report.json").read_bytes())
    assert report["failure"]["status"] == "reproduced"
    assert report["baseline"]["status"] == "unverified"
    assert report["baseline"]["original"]["status"] == "failed"
    assert not report["probes"]


def test_model_can_propose_after_a_verified_probe(tmp_path: Path) -> None:
    def proposer(_copy: Path, report: dict, _timeout: float, _tokens: int) -> dict:
        assert [probe["outcome"] for probe in report["probes"]] == ["negative", "positive"]
        return {
            "status": "proposed",
            "tokens": 80,
            "edits": [{"file": PRICING, "old": "unit_cents * 100", "new": "unit_cents"}],
        }

    _, _, report = run_case(tmp_path, use_model=True, model_after_probes=True, proposer=proposer)
    assert report["status"] == "verified"
    assert report["proposal"]["origin"] == "model attempt 1"
