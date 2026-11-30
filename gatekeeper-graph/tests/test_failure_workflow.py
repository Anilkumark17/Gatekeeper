from __future__ import annotations

import hashlib
import importlib.util
import io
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
from gatekeeper_graph.memory.graph import Memory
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


def test_public_snapshot_excludes_python_bytecode_cache(tmp_path: Path) -> None:
    root = tmp_path / "workspace"
    workspace.write_file(root, "src/pricing.py", b"amount = 10\n")
    before = workspace.snapshot(root, ["src"], lambda: 10)

    cache = root / "src/__pycache__"
    cache.mkdir()
    (cache / "pricing.cpython-312.pyc").write_bytes(b"compiled")
    dest = tmp_path / "snapshot"

    assert workspace.snapshot(root, ["src"], lambda: 10, dest) == before
    assert (dest / "src/pricing.py").is_file()
    assert not (dest / "src/__pycache__").exists()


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
    prompt_path = PACKAGE + "receipt.py"

    def proposer(copy: Path, report: dict, timeout: float, tokens: int) -> dict:
        attempts.append(tokens)
        assert "snapshot" not in copy.parts and tokens > 0 and timeout > 0
        graph = report["diagnosis_graph"]
        assert prompt_path in graph["prompt_seeds"]
        assert any(
            edge["kind"] == "prompt_match"
            and edge["target"] == f"code:{prompt_path}"
            and edge["evidence"] == "inferred"
            for edge in graph["edges"]
        )
        assert "* 100" in (copy / PRICING).read_text()
        if len(attempts) == 1:
            (copy / PRICING).write_text("model tools only change disposable files")
            return {"status": "invalid_model_output", "tokens": 300}
        return {
            "status": "proposed",
            "tokens": 190,
            "edits": [{"file": PRICING, "old": "unit_cents * 100", "new": "unit_cents"}],
        }

    _, _, report = run_case(
        tmp_path / "repair",
        revision=None,
        use_model=True,
        proposer=proposer,
        prompt=f"Review {prompt_path} for the receipt total.",
    )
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


def test_retry_expands_verification_trace_and_includes_callable_definitions(tmp_path: Path) -> None:
    from gatekeeper_graph.failure import model

    root = tmp_path / "checkout"
    (root / "tests").mkdir(parents=True)
    (root / "pytest.ini").write_text("[pytest]\n")
    old = "    return receiver.update(positions=7)"
    (root / "service.py").write_text(
        "from first import First\nfrom second import Second\n\n"
        "def compute(alternate):\n    receiver = First() if alternate else Second()\n"
        f"{old}\n"
    )
    (root / "first.py").write_text(
        "class First:\n    def update(self, coordinates):\n        return coordinates\n"
        + "# filler source\n" * 350
    )
    (root / "second.py").write_text(
        "class Second:\n    def update(self, positions):\n        return positions\n"
        + "# filler source\n" * 350
    )
    (root / "retry_helper.py").write_text("def fail():\n    raise KeyError('coordinate')\n")
    tests = "tests/test_service.py"
    (root / tests).write_text(
        "from service import compute\n\n"
        "def test_alternate():\n    assert compute(True) == 7\n\n"
        "def test_existing():\n    assert compute(False) == 7\n"
    )
    graph = Memory(tmp_path / "workspace.sqlite3", root, "workspace")
    budget = Budget(files=10, depth=2, nodes=60)
    with graph.graph(budget):
        pass

    def proposer(copy: Path, report: dict[str, Any], *_: Any) -> dict[str, Any]:
        assert old in (copy / "service.py").read_text()
        graph_paths = report["diagnosis_graph"]["expanded_paths"]
        prompt = model._add_ranked_source(copy, ["service.py"], report, "", 12000)
        assert "def update(self, coordinates):" in prompt
        assert "def update(self, positions):" in prompt
        if not report["model_attempts"]:
            assert "retry_helper.py" not in graph_paths
            replacement = "    from retry_helper import fail\n    return fail()"
        else:
            assert "retry_helper.py" in graph_paths
            frames = report["retry_frames"]
            assert any(frame["path"] == "retry_helper.py" for frame in frames)
            assert any(
                frame["path"] == "service.py" and frame["line"] == 6 and frame["patched_line"] == 7
                for frame in frames
            )
            prompt = model._add_ranked_source(
                copy, ["retry_helper.py", "service.py"], report, "", 12000
            )
            assert "raise KeyError('coordinate')" in prompt
            replacement = "    return receiver.update(7)"
        return {
            "status": "proposed",
            "tokens": 10,
            "edits": [{"file": "service.py", "old": old, "new": replacement}],
        }

    report = workflow.diagnose(
        root,
        tmp_path / "run",
        graph.path,
        graph.run,
        test=f"{tests}::test_alternate",
        command=None,
        expect=None,
        trace=None,
        regressions=[f"{tests}::test_existing"],
        public_paths=[],
        recent=[],
        revision=None,
        controls=[],
        budget=budget,
        limits=workflow.Limits(probes=0),
        use_model=True,
        proposer=proposer,
    )
    assert report["status"] == "verified", report["gaps"]
    assert [a["verification_status"] for a in report["model_attempts"]] == ["rejected", "verified"]
    diagnosis = Memory(tmp_path / "run/diagnosis.sqlite3", tmp_path / "run/snapshot", "run")
    assert {
        node["text"]: node["details"]["signature"]
        for node in diagnosis.export()["nodes"]
        if node["kind"] == "Callable"
    } == {"First.update": "(self, coordinates)", "Second.update": "(self, positions)"}


@pytest.mark.parametrize("regresses", [False, True])
def test_complete_source_backed_import_before_model_retry(tmp_path: Path, regresses: bool) -> None:
    root = tmp_path / "checkout"
    root.mkdir()
    (root / "pytest.ini").write_text("[pytest]\n")
    old = "    return value + 1"
    service = root / "service.py"
    service.write_text(
        "def earlier_use(value):\n"
        "    from helper import double as transform\n"
        "    return transform(value)\n\n"
        "def calculate(value):\n"
        '    """Calculate a number."""\n'
        f"{old}\n"
    )
    (root / "helper.py").write_text("def double(value):\n    return value * 2\n")
    stable = "calculate(0) == 1" if regresses else "calculate(1) == 2"
    (root / "test_service.py").write_text(
        "from service import calculate\n"
        "def test_target():\n    assert calculate(3) == 6\n"
        f"def test_existing():\n    assert {stable}\n"
    )
    graph = Memory(tmp_path / "workspace.sqlite3", root, "workspace")
    budget = Budget()
    with graph.graph(budget):
        pass

    def proposer(copy: Path, report: dict[str, Any], *_: Any) -> dict[str, Any]:
        assert old in (copy / "service.py").read_text()
        replacement = "    return transform(value)"
        if report["model_attempts"]:
            assert regresses
            assert report["model_attempts"][-1]["completion"]["status"] == "rejected"
            assert "NameError" in report["verification"]["original"]["output"]
            replacement = "    return 1 if value == 0 else value * 2"
        return {
            "status": "proposed",
            "tokens": 10,
            "edits": [{"file": "service.py", "old": old, "new": replacement}],
        }

    report = workflow.diagnose(
        root,
        tmp_path / "run",
        graph.path,
        graph.run,
        test="test_service.py::test_target",
        command=None,
        expect=None,
        trace=None,
        regressions=["test_service.py::test_existing"],
        public_paths=[],
        recent=[],
        revision=None,
        controls=[],
        budget=budget,
        limits=workflow.Limits(probes=0),
        use_model=True,
        proposer=proposer,
    )
    assert report["status"] == "verified", report["gaps"]
    assert len(report["model_attempts"]) == (2 if regresses else 1)
    assert old in service.read_text()
    diff = report["proposal"]["diff"]
    if regresses:
        assert "+    from helper import double as transform" not in diff
    else:
        assert '     """Calculate a number."""\n' in diff
        assert "+    from helper import double as transform\n+    return transform(value)" in diff
        assert report["model_attempts"][0]["completion"]["status"] == "verified"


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
    assert model.tunnel_port("http://127.0.0.1:11437/v1", allowed_port=11437) == 11437
    with pytest.raises(ValueError, match="SSH forward"):
        model.tunnel_port("http://127.0.0.1:11438/v1", allowed_port=11437)
    with pytest.raises(ValueError, match="SSH forward"):
        model.tunnel_port("http://10.0.0.1:11437/v1", allowed_port=11437)
    for url in (
        "http://127.0.0.1:11434",
        "http://127.0.0.1:11437",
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


def test_repair_proposer_uses_configured_output_budget_and_retry_feedback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from gatekeeper_graph.failure import model
    from gatekeeper_graph.failure.runner import Execution
    from gatekeeper_graph.llm.config import LLMConfig

    config = LLMConfig(base_url="http://127.0.0.1:11437/v1", num_ctx=32768, num_predict=2048)
    requests = []

    def execute(*args, stdin: bytes, **kwargs) -> Execution:
        requests.append(json.loads(stdin))
        return Execution(0, '{"status":"invalid_model_output","tokens":512,"edits":[]}', 0)

    monkeypatch.setenv("GATEKEEPER_LLM_BASE_URL", config.base_url)
    monkeypatch.setattr(model, "load_config", lambda: config.model_copy())
    monkeypatch.setattr(model, "execute", execute)
    (tmp_path / "source.py").write_text("def read(record, key):\n    return record.read(key)\n")
    (tmp_path / "record.py").write_text(
        "class Record:\n    def read(self, key: str = '', /) -> str:\n        return key\n"
    )
    (tmp_path / "unrelated.py").write_text("unrelated = True\n")
    report = {
        "task_prompt": (
            "Keep the result a string.\n\n"
            "### Relevant log output\n\n" + "log line\n" * 400 + "\n"
            "### Reproduction\n\n```python\nRecord().read('x')\n```\n\n"
            "### Environment\n\nPython 3.x and machine details\n"
        ),
        "ranking": [{"paths": ["source.py", "unrelated.py"]}],
        "failure": {
            "reproduction": {"output": "AssertionError"},
            "frames": [{"path": "source.py", "line": 2}],
        },
        "diagnosis_graph": {
            "callable_sites": [
                {
                    "path": "record.py",
                    "receiver": "Record",
                    "method": "read",
                    "signature": "(self, key: str = '', /) -> str",
                    "start": 2,
                    "end": 3,
                }
            ]
        },
    }
    attempt = model.propose(tmp_path, report, 30, 60_000, thinking=True, ssh_port=11437)
    model.propose(tmp_path, {**report, "model_attempts": [attempt]}, 30, 59_488, ssh_port=11437)
    assert all(req["ssh_port"] == 11437 for req in requests)
    assert all(req["config"]["base_url"] == "http://127.0.0.1:11437" for req in requests)
    assert requests[0]["thinking"] is True
    assert requests[1]["thinking"] is None
    assert requests[0]["config"]["num_predict"] == 2048
    assert requests[1]["config"]["num_predict"] == 2048
    prompt = requests[0]["prompt"]
    assert "Keep the result a string." in prompt
    assert "```python\nRecord().read('x')\n```" in prompt
    assert "Record.read(self, key: str = '', /) -> str [record.py:2]" in prompt
    assert "return record.read(key)" in prompt
    assert "return key" in prompt
    assert "machine details" not in prompt
    assert "log line" not in prompt
    assert "unrelated.py" not in prompt
    assert "previous response failed JSON validation" in requests[1]["prompt"]
    assert requests[0]["prompt"] != requests[1]["prompt"]


def test_repair_prompt_includes_traceback_excerpt_and_failed_regressions(tmp_path: Path) -> None:
    from gatekeeper_graph.failure import model

    (tmp_path / "large.py").write_text(
        "# unrelated source\n" * 300 + "return failing_call()\n" + "# distant source\n" * 300
    )
    evidence = {
        "failure": {"frames": [{"path": "large.py", "line": 301}]},
        "model_attempts": [{"status": "proposed", "verification_status": "rejected"}],
        "verification": {
            "original": {"status": "passed"},
            "regressions": {"output": "TypeError: an unrelated caller failed"},
        },
    }
    prompt = model._add_ranked_source(
        tmp_path, ["large.py"], evidence, model._retry_feedback(evidence), 64_000
    )
    assert "FILE large.py (lines 277-316)" in prompt
    assert "return failing_call()" in prompt
    assert "TypeError: an unrelated caller failed" in prompt
    assert prompt.count("# distant source") == 15
    assert len(prompt) < 1800


def test_missing_name_retry_shows_runtime_import_context(tmp_path: Path) -> None:
    from gatekeeper_graph.failure import model

    source = (
        "from typing import TYPE_CHECKING\n"
        "from .other import RuntimeType\n"
        "if TYPE_CHECKING:\n"
        "    from .dataset import Dataset\n"
        + "# distant source\n" * 300
        + "def combine(value):\n    return value\n"
    )
    (tmp_path / "groupby.py").write_text(source)
    evidence = {
        "failure": {},
        "retry_frames": [{"path": "groupby.py", "line": 306}],
        "model_attempts": [{"status": "proposed", "verification_status": "rejected"}],
        "verification": {
            "original": {"status": "failed", "output": "NameError: name 'Dataset' is not defined"}
        },
    }
    feedback = model._retry_feedback(evidence)
    prompt = model._add_ranked_source(tmp_path, ["groupby.py"], evidence, feedback, 12000)
    assert "NameError: name 'Dataset' is not defined in the prior patch" in feedback
    assert "including a valid import or binding in scope" in feedback
    assert "FILE groupby.py (module imports)" in prompt
    assert "from .other import RuntimeType" in prompt
    assert "from .dataset import Dataset" not in prompt
    assert "def combine(value):" in prompt


@pytest.mark.parametrize(
    ("name", "thinking", "expected"),
    [
        ("qwen3:14b", None, False),
        ("qwen2.5-coder:3b", None, None),
        ("bonsai-2:27b", True, True),
        ("qwen3:14b", False, False),
    ],
)
def test_repair_worker_records_invalid_json(monkeypatch, capsys, name, thinking, expected) -> None:
    from gatekeeper_graph.failure import model
    from gatekeeper_graph.llm.config import LLMConfig
    from gatekeeper_graph.llm.ollama_http import OllamaHttpClient

    config = LLMConfig(base_url="http://127.0.0.1:11437", model=name, num_predict=2048)
    raw = '{"edits":['
    requests = []
    listeners = []

    def post(self, body):
        requests.append(body)
        return {"response": raw, "prompt_eval_count": 10, "eval_count": 2048}

    monkeypatch.setattr(
        sys,
        "stdin",
        io.StringIO(
            json.dumps(
                {
                    "config": config.model_dump(),
                    "prompt": "Fix the source.",
                    "thinking": thinking,
                    "ssh_port": 11437,
                }
            )
        ),
    )
    monkeypatch.setattr(model, "_require_ssh_listener", listeners.append)
    monkeypatch.setattr(OllamaHttpClient, "_post", post)
    model._worker()

    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "invalid_model_output"
    assert result["raw_output"] == raw
    assert result["validation_errors"][0]["type"] == "json_invalid"
    assert result["output_token_limit"] == 2048
    assert result["usage"]["output_tokens"] == 2048
    assert listeners == [11437]
    assert len(requests) == 1
    assert ("think" in requests[0]) is (expected is not None)
    assert requests[0].get("think") is expected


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
