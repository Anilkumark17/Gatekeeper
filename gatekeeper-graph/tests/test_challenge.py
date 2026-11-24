import json
import subprocess
from pathlib import Path

import pytest

from gatekeeper_graph.benchmark import Edit
from gatekeeper_graph.challenge import prepare
from gatekeeper_graph.repair import check_patch

SUITE = Path(__file__).parents[1] / "benchmarks/challenge/suite.json"
CASES = json.loads(SUITE.read_text())["cases"]


@pytest.mark.parametrize("case", CASES, ids=lambda c: c["id"])
def test_challenge_truth_and_regression_guards(tmp_path: Path, case) -> None:
    assert len(case["mutations"]) == (2 if case["mode"] == "interacting" else 1)
    root = tmp_path / "app"
    baseline = prepare(case, root)
    assert (baseline is None) == (case["mode"] == "no-history")
    assert (
        subprocess.run(["node", "--test"], cwd=root, capture_output=True, timeout=30).returncode
        == 1
    )
    repairs = tuple(Edit(file=m["file"], old=m["new"], new=m["old"]) for m in case["mutations"])
    assert check_patch(root, repairs)
    assert check_patch(root, repairs, case["oracle"])
    if case["mode"] == "interacting":
        for repair in repairs:
            assert not check_patch(root, (repair,), case["oracle"])
    assert not check_patch(root, (Edit(file="public.test.mjs", old="x", new="y"),))


def test_overfit_fails_regression(tmp_path: Path) -> None:
    case = CASES[0]
    root = tmp_path / "app"
    prepare(case, root)
    source = (root / "src/wallet.mjs").read_text()
    old = "Number(bill(normalise(raw)).toFixed(4))"
    new = "16.25"
    assert old in source
    assert not check_patch(root, (Edit(file="src/wallet.mjs", old=old, new=new),))


def test_verified_repair_returns_without_agent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from gatekeeper_graph.repair import conditional_repair

    root = tmp_path / "app"
    baseline = prepare(CASES[0], root)

    def forbidden(*args, **kwargs):
        raise AssertionError("agent called after verified repair")

    monkeypatch.setattr("gatekeeper_graph.repair._agent", forbidden)
    result = conditional_repair(root, "incorrect total", baseline, "git", tmp_path / "work")
    assert result.accepted
    assert not result.agent_called


def test_node_gate_preserves_installed_dependencies(tmp_path: Path) -> None:
    (tmp_path / "src").mkdir()
    package = tmp_path / "node_modules/example"
    package.mkdir(parents=True)
    (package / "package.json").write_text('{"exports":"./index.mjs","type":"module"}')
    (package / "index.mjs").write_text("export const value = 7;")
    (tmp_path / "src/calc.mjs").write_text(
        'import {value} from "example"; export function calculate(){return value+1;}'
    )
    (tmp_path / "public.test.mjs").write_text(
        'import {test} from "node:test"; import assert from "node:assert/strict";'
        'import {calculate} from "./src/calc.mjs";'
        'test("dependency",()=>assert.equal(calculate(),7));'
    )
    assert check_patch(tmp_path, (Edit(file="src/calc.mjs", old="value+1", new="value"),))
