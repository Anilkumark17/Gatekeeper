"""Check the declared contract through build, context, and executable diagnosis."""

import json
import shutil
from pathlib import Path

import pytest

from gatekeeper_graph.builder import build_graph
from gatekeeper_graph.cli import main
from gatekeeper_graph.contracts import MANIFEST, contract_traces
from gatekeeper_graph.models import EdgeType, NodeKind
from gatekeeper_graph.store import load_graph
from gatekeeper_graph.summarizer import apply_summaries

SHOP = Path(__file__).parent / "fixtures" / "shop"
CONTRACT = "contract:checkout-discount"
CAUSE = "src/constants.js#DISCOUNT_RATE"
TEST = "tests/discount.test.mjs"


@pytest.mark.skipif(shutil.which("node") is None, reason="Node is required for the probe")
@pytest.mark.parametrize("broken", [False, True], ids=["passing-contract", "failing-contract"])
def test_contract_trace_through_cli(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    broken: bool,
) -> None:
    root = tmp_path / "shop"
    shutil.copytree(SHOP, root)
    constants = root / "src/constants.js"
    if broken:
        constants.write_text(
            constants.read_text().replace("DISCOUNT_RATE = 0.1;", "DISCOUNT_RATE = 0.01;")
        )
    original = constants.read_bytes()
    graph_path = tmp_path / "graph.json"
    pack_path = tmp_path / "pack.json"
    monkeypatch.setenv("GATEKEEPER_LLM_PROVIDER", "ollama_http")
    monkeypatch.setenv("GATEKEEPER_LLM_BASE_URL", "http://127.0.0.1:1")

    assert main(["build", str(root), "--out", str(graph_path)]) == 0
    graph = load_graph(graph_path)
    assert graph.nodes[CONTRACT].kind is NodeKind.CONTRACT
    assert any(
        edge.source == CONTRACT and edge.target == CAUSE and edge.type is EdgeType.GOVERNS
        for edge in graph.edges
    )
    assert (
        main(
            [
                "context",
                str(graph_path),
                "The discount is too small.",
                "--root",
                str(root),
                "--out",
                str(pack_path),
                "--json",
            ]
        )
        == 0
    )
    pack = json.loads(pack_path.read_text())
    nodes = {node["id"]: node for node in pack["nodes"]}
    assert nodes[CONTRACT]["summary"].startswith("Checkout applies")
    assert {CAUSE, TEST, "src/main.js#checkout"}.issubset(nodes)
    assert any(
        edge["from"] == CONTRACT and edge["to"] == TEST and edge["type"] == "tested_by"
        for edge in pack["edges"]
    )
    capsys.readouterr()

    code = main(
        [
            "diagnose",
            str(pack_path),
            "--root",
            str(root),
            "--baseline",
            str(SHOP),
            "--test",
            TEST,
        ]
    )
    report = json.loads(capsys.readouterr().out)
    assert code == (0 if broken else 1)
    assert report["contract_mapping"] == "mapped"
    (trace,) = report["contracts"]
    assert trace["status"] == ("failing" if broken else "verified")
    assert trace["probe_status"] == ("verified" if broken else None)
    assert CAUSE in trace["symbols"]
    assert trace["tests"] == [TEST]
    if broken:
        assert report["suggested_fix"]["id"] == CAUSE
        assert report["probe"]["before_exit_code"] == 1
        assert report["probe"]["after_exit_code"] == 0
    assert constants.read_bytes() == original


@pytest.mark.parametrize(
    ("test", "before", "after", "expected", "probe"),
    [
        ("another.test.mjs", 0, 0, "declared", "declared"),
        (TEST, 2, None, "declared", None),
        (TEST, 1, 1, "failing", "failing"),
    ],
)
def test_contract_requires_matching_successful_test(
    test: str, before: int, after: int | None, expected: str, probe: str | None
) -> None:
    graph = build_graph(SHOP).graph
    (trace,) = contract_traces(graph, {CAUSE}, test, before, after)
    assert trace.status == expected
    assert trace.probe_status == probe


def test_all_contract_tests_must_pass(tmp_path: Path) -> None:
    root = tmp_path / "shop"
    shutil.copytree(SHOP, root)
    shutil.copyfile(root / TEST, root / "tests/other.test.mjs")
    manifest_path = root / MANIFEST
    manifest = json.loads(manifest_path.read_text())
    manifest["contracts"][0]["tests"].append("tests/other.test.mjs")
    manifest_path.write_text(json.dumps(manifest))
    graph = build_graph(root).graph
    (trace,) = contract_traces(graph, {CAUSE}, TEST, 0, 0)
    assert trace.status == "declared"
    assert trace.probe_status == "declared"


def test_summary_updates_preserve_declared_contract() -> None:
    graph = build_graph(SHOP).graph
    contract = graph.nodes[CONTRACT].model_copy(deep=True)
    apply_summaries(graph, SHOP, None, None)
    assert graph.nodes[CONTRACT] == contract


@pytest.mark.parametrize("missing", ["symbol", "test", "duplicate"])
def test_invalid_contract_mapping_is_rejected(
    tmp_path: Path, missing: str, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "shop"
    shutil.copytree(SHOP, root)
    manifest_path = root / MANIFEST
    manifest = json.loads(manifest_path.read_text())
    declaration = manifest["contracts"][0]
    if missing == "symbol":
        declaration["symbols"] = ["src/main.js#missing"]
    elif missing == "test":
        declaration["tests"] = ["tests/missing.test.mjs"]
    else:
        manifest["contracts"].append(declaration)
    manifest_path.write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match=r"missing|duplicate"):
        build_graph(root)
    assert main(["build", str(root), "--out", str(tmp_path / "graph.json")]) == 2
    assert CONTRACT in capsys.readouterr().err
