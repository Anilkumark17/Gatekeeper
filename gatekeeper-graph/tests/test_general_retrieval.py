from pathlib import Path

from gatekeeper_graph.builder import build_graph
from gatekeeper_graph.context.analyse import analyse
from gatekeeper_graph.llm import FakeClient
from gatekeeper_graph.memory.graph import Memory
from gatekeeper_graph.memory.settings import Budget
from gatekeeper_graph.models import EdgeType


def test_empty_model_intent_preserves_search_terms() -> None:
    graph = build_graph(Path(__file__).parent / "fixtures/shipping").graph
    client = FakeClient(
        [
            '{"problem_type":"change","observed":null,"expected":null,'
            '"key_phrases":[],"confidence":"high"}'
        ]
    )
    result = analyse("Invoices show an unexpected surcharge", graph, client)
    assert result.intent.key_phrases
    assert result.intent.confidence.value == "low"


def test_nested_producer_flows_to_consumer(tmp_path: Path) -> None:
    (tmp_path / "app.mjs").write_text(
        "export function make(){return 1;}\n"
        "export function consume(items){return items;}\n"
        "consume([{value: make()}]);\n"
    )
    graph = build_graph(tmp_path).graph
    assert any(
        edge.type is EdgeType.FLOWS_INTO
        and edge.source == "app.mjs#make"
        and edge.target == "app.mjs#consume"
        for edge in graph.edges
    )


def test_memory_keeps_dependencies_when_a_lookup_match_is_invalid(tmp_path: Path) -> None:
    root = tmp_path / "checkout"
    root.mkdir()
    (root / "app.js").write_text(
        "import {value} from './other.js';\n"
        'const message = "import \'not a package\'";\n'
    )
    (root / "other.js").write_text("export const value = 1;\n")
    with Memory(tmp_path / "graph.sqlite3", root, "test").graph(Budget()) as graph:
        assert graph.approximate["app.js"] == {"other.js"}
