from pathlib import Path

import pytest

from gatekeeper_graph.builder import build_graph
from gatekeeper_graph.cli import main
from gatekeeper_graph.context.expand import expand
from gatekeeper_graph.context.graph_index import GraphIndex
from gatekeeper_graph.context.intent import Confidence, Intent, ProblemType
from gatekeeper_graph.context.rank import rank
from gatekeeper_graph.context.select import Anchor
from gatekeeper_graph.models import EdgeType
from gatekeeper_graph.reverse_index import compute_reverse, dependents
from gatekeeper_graph.store import load_graph, save_graph

SHOP = Path(__file__).parent / "fixtures/shop"
RATE = "src/constants.js#DISCOUNT_RATE"
DISCOUNT = "src/math.js#applyDiscount"
CHECKOUT = "src/main.js#checkout"


@pytest.mark.parametrize("problem", [ProblemType.BUG, ProblemType.IMPACT])
def test_flow_direction_in_impact_and_diagnosis(problem: ProblemType) -> None:
    graph = build_graph(SHOP).graph
    # Isolate the data-flow path so a references edge cannot mask a reversed walk.
    graph.edges = [
        edge
        for edge in graph.edges
        if (edge.type is EdgeType.FLOWS_INTO and edge.source == RATE)
        or (edge.type is EdgeType.CALLS and edge.source == CHECKOUT and edge.target == DISCOUNT)
    ]
    graph.reverse = compute_reverse(graph.edges)
    index = GraphIndex(graph)
    assert dependents(graph, RATE) == [DISCOUNT]
    assert index.dependents(RATE, transitive=True) == [CHECKOUT, DISCOUNT]
    assert RATE not in dependents(graph, DISCOUNT)
    assert RATE not in index.dependents(DISCOUNT)
    assert index.outgoing(RATE, [EdgeType.FLOWS_INTO])[0].target == DISCOUNT

    origin, target = (CHECKOUT, RATE) if problem is ProblemType.BUG else (RATE, CHECKOUT)
    expansion, _ = expand(problem, Confidence.LOW, [origin], index)
    assert target in expansion.nodes
    ranked = rank(
        Intent(
            question="discount behavior",
            problem_type=problem,
            confidence=Confidence.LOW,
            source="rules",
        ),
        [Anchor(node_id=origin, reason="test", via="score")],
        [],
        expansion,
        index,
        set(),
    )
    item = next(item for item in ranked if item.node_id == target)
    assert item.paths[0].node_ids == (
        (CHECKOUT, DISCOUNT, RATE) if problem is ProblemType.BUG else (RATE, DISCOUNT, CHECKOUT)
    )


def test_loading_old_reverse_index_and_cli_impact(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    graph = build_graph(SHOP).graph
    graph.reverse = {DISCOUNT: [RATE]}  # Direction stored by the earlier graph builder.
    path = tmp_path / "graph.json"
    save_graph(graph, path)
    loaded = load_graph(path)
    assert DISCOUNT in dependents(loaded, RATE)
    assert RATE not in dependents(loaded, DISCOUNT)
    assert main(["show", str(path), "--node", RATE]) == 0
    assert DISCOUNT in capsys.readouterr().out.split("dependents\n")[1]


def test_imported_array_method_is_a_reference_and_arrow_function_is_callable(
    tmp_path: Path,
) -> None:
    (tmp_path / "data.mjs").write_text(
        'export const ITEMS = ["tea"];\nexport const transform = (name) => name.toUpperCase();\n'
    )
    (tmp_path / "index.mjs").write_text(
        'export { ITEMS as INVENTORY, transform } from "./data.mjs";\n'
    )
    (tmp_path / "app.mjs").write_text(
        'import { INVENTORY, transform } from "./index.mjs";\n'
        "export function render() { return INVENTORY.map(transform); }\n"
        'export function direct() { return transform("coffee"); }\n'
    )
    graph = build_graph(tmp_path).graph
    edges = graph.edges
    array_edges = [edge for edge in edges if edge.target == "data.mjs#ITEMS"]
    assert any(
        edge.type is EdgeType.REFERENCES
        and edge.source == "app.mjs#render"
        and edge.evidence.file == "app.mjs"
        and edge.evidence.line == 2
        for edge in array_edges
    )
    assert all(edge.type is not EdgeType.CALLS for edge in array_edges)
    call = next(
        edge for edge in edges if edge.source == "app.mjs#direct" and edge.type is EdgeType.CALLS
    )
    assert call.target == "data.mjs#transform"
    assert call.args == ('"coffee"',)
