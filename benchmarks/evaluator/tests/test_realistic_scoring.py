import json
from types import SimpleNamespace

import pytest

from benchmarks.run_realisticeditbench_parallel import (
    PASS,
    XFAIL,
    XPASS,
    score,
    stage_selectors,
)

# isort: split
from gatekeeper_graph.failure._check import PublicResults


@pytest.mark.parametrize(
    ("outcomes", "accepted"),
    [
        (PASS, True),
        (XFAIL, True),
        (XPASS, True),
        ({**PASS, "call": "failed"}, False),
        ({**PASS, "call": "skipped"}, False),
        ({**XFAIL, "teardown": "failed"}, False),
        (None, False),
    ],
)
def test_only_reference_expected_failures_can_satisfy_a_regression_check(outcomes, accepted):
    tests = {"target": PASS}
    if outcomes is not None:
        tests["regression"] = outcomes
    run = {"status": "passed", "tests": tests}
    nodes = ["target", "regression"]
    expected_failures = frozenset({"regression"})

    assert score(run, nodes, expected_failures) is accepted
    assert score(run, nodes) is (outcomes == PASS)

    tests["target"] = XFAIL
    assert score(run, nodes, expected_failures) is False


def test_pytest_reports_expected_failures_and_unexpected_passes_separately():
    results = PublicResults()
    results.pytest_runtest_logreport(
        SimpleNamespace(nodeid="a", when="call", outcome="skipped", wasxfail="known bug")
    )
    results.pytest_runtest_logreport(
        SimpleNamespace(nodeid="b", when="call", outcome="passed", wasxfail="known bug")
    )

    assert results.results == {"a": {"call": "xfail"}, "b": {"call": "xpass"}}


def test_stage_selectors_reuse_older_passing_reference_reports(tmp_path):
    case = {
        "instance_id": "example-pull-1",
        "repo": "example/project",
        "fail_to_pass": ["test_target"],
        "pass_to_pass": ["test_regression"],
    }
    report = tmp_path / "example-pull-1-reference.json"
    report.write_text(json.dumps({"passed": True}), encoding="utf-8")

    assert stage_selectors(tmp_path, case) == (["test_target"], ["test_regression"], frozenset())
