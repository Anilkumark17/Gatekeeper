from pathlib import Path

import pytest

from gatekeeper_graph.benchmark import Case, Edit, Suite, Trial, prepare, summarize, verify_edits
from gatekeeper_graph.builder import build_graph

SUITE = Path(__file__).parents[1] / "benchmarks/suite.json"
CASES = Suite.model_validate_json(SUITE.read_bytes()).cases


@pytest.mark.parametrize("case", CASES, ids=lambda case: case.id)
def test_seeded_case_fails_and_exact_repair_passes(tmp_path: Path, case: Case) -> None:
    root = tmp_path / "app"
    _, good = prepare(case, SUITE, root)
    relative = case.cause.split("#")[0]
    assert case.old in (good / relative).read_text()
    current = build_graph(root).graph.nodes[case.cause]
    previous = build_graph(good).graph.nodes[case.cause]
    assert current.range is not None and previous.range is not None
    before = "".join(
        (root / relative)
        .read_text()
        .splitlines(keepends=True)[current.range.start - 1 : current.range.end]
    )
    after = "".join(
        (good / relative)
        .read_text()
        .splitlines(keepends=True)[previous.range.start - 1 : previous.range.end]
    )
    assert verify_edits(root, (Edit(file=relative, old=before, new=after),))
    assert case.new in (root / relative).read_text()


@pytest.mark.parametrize(
    ("assisted_correct", "seconds", "incomplete", "expected"),
    [
        (True, 5, False, "continue"),
        (True, 30, False, "stop"),
        (False, 5, False, "stop"),
        (True, 5, True, "incomplete"),
    ],
)
def test_stop_rule_uses_accuracy_and_paired_time(
    assisted_correct: bool, seconds: float, incomplete: bool, expected: str
) -> None:
    rows = [
        Trial(
            case="one",
            app="shop",
            arm=arm,
            status="complete",
            top_three=assisted_correct if arm == "gatekeeper" else True,
            seconds=seconds if arm == "gatekeeper" else 20,
        )
        for arm in ("agent", "documented", "gatekeeper")
    ]
    if incomplete:
        rows.pop()
    assert summarize(rows, 1)["proposal_stop_rule"] == expected


def test_repair_cannot_modify_the_test(tmp_path: Path) -> None:
    (tmp_path / "benchmark.test.mjs").write_text("assert.equal(1,2);")
    assert not verify_edits(tmp_path, (Edit(file="benchmark.test.mjs", old="1,2", new="1,1"),))
