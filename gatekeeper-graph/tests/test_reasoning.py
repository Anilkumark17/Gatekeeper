import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from gatekeeper_graph.benchmark import Edit
from gatekeeper_graph.builder import build_graph
from gatekeeper_graph.models import NodeKind
from gatekeeper_graph.reasoning import Item, assess, save_items
from gatekeeper_graph.repair import check_patch

CASES = json.loads((Path(__file__).parents[1] / "benchmarks/focused/cases.json").read_text())


def setup(root: Path, case: dict) -> Item:
    (root / "src").mkdir(parents=True)
    (root / "checks").mkdir()
    (root / "src/component.mjs").write_text(case["good"])
    (root / "public.test.mjs").write_text('import {test} from "node:test";test("smoke",()=>{});')
    (root / "checks/contract.mjs").write_text(
        'import {test} from "node:test";import assert from "node:assert/strict";'
        'import {EventEmitter} from "node:events";'
        f'import {{ {case["symbol"]} }} from "../src/component.mjs";'
        f'test("linked contract",async()=>{{{case["check"]}}});'
    )
    item = Item(
        id=case["id"],
        kind=case["kind"],
        statement=case["statement"],
        rationale=case["rationale"],
        symbols=(f"src/component.mjs#{case['symbol']}",),
        tests=("checks/contract.mjs",),
    )
    save_items(root, (item,))
    return item


@pytest.mark.parametrize("case", CASES, ids=lambda c: c["id"])
def test_persistence_change_detection_and_gate(tmp_path: Path, case: dict) -> None:
    setup(tmp_path, case)
    assert assess(tmp_path, True, True)[0].status == "verified"
    assert assess(tmp_path)[0].status == "verified"
    assert check_patch(
        tmp_path, (Edit(file="src/component.mjs", old=case["good"], new=case["good"] + "\n"),)
    )
    assert not check_patch(
        tmp_path, (Edit(file="src/component.mjs", old=case["good"], new=case["bad"]),)
    )
    (tmp_path / "src/component.mjs").write_text(case["bad"])
    assert assess(tmp_path)[0].status == "stale"
    assert assess(tmp_path, True, True)[0].status == "violated"
    code = (
        "from pathlib import Path; from gatekeeper_graph.reasoning import assess; "
        'print(assess(Path("."))[0].status)'
    )
    process = subprocess.run(
        [sys.executable, "-c", code],
        cwd=tmp_path,
        env={**os.environ, "PYTHONPATH": str(Path(__file__).parents[1] / "src")},
        capture_output=True,
        text=True,
        check=True,
    )
    assert process.stdout.strip() == "violated"
    graph = build_graph(tmp_path).graph
    assert graph.nodes[f"reasoning:{case['id']}"].kind is NodeKind(case["kind"])


def test_missing_mapping_and_unchecked_assumption(tmp_path: Path) -> None:
    case = CASES[0]
    item = setup(tmp_path, case)
    save_items(tmp_path, (item.model_copy(update={"tests": ()}),))
    assess(tmp_path, True, True)
    (tmp_path / "src/component.mjs").write_text(case["bad"])
    assert assess(tmp_path, True)[0].status == "needs_review"
    (tmp_path / "src/component.mjs").write_text("export function renamed(){}")
    assert assess(tmp_path, True)[0].status == "unmapped"


def test_corrupt_state_fails_closed(tmp_path: Path) -> None:
    setup(tmp_path, CASES[0])
    (tmp_path / ".gatekeeper/evidence.json").write_text("bad")
    with pytest.raises(ValueError):
        assess(tmp_path)


@pytest.mark.parametrize("change", ["record", "test", "dependency"])
def test_evidence_invalidated_when_inputs_change(tmp_path: Path, change: str) -> None:
    item = setup(tmp_path, CASES[0])
    dependency = tmp_path / "src/dependency.mjs"
    dependency.write_text("export const rate = 1;")
    component = tmp_path / "src/component.mjs"
    component.write_text(
        'import {rate} from "./dependency.mjs";\n'
        + component.read_text().replace("if (!base", "if (rate && !base")
    )
    assert assess(tmp_path, True, True)[0].status == "verified"
    if change == "record":
        save_items(tmp_path, (item.model_copy(update={"rationale": "Changed rationale"}),))
    elif change == "test":
        with (tmp_path / "checks/contract.mjs").open("a") as output:
            output.write("\n// changed check\n")
    else:
        dependency.write_text("export const rate = 0;")
    assert assess(tmp_path)[0].status == "stale"


@pytest.mark.parametrize("mutation", ["disappear", "skip"])
def test_gate_requires_original_assertions(tmp_path: Path, mutation: str) -> None:
    setup(tmp_path, CASES[0])
    source = tmp_path / "src/component.mjs"
    source.write_text("export const enabled = true;")
    (tmp_path / "public.test.mjs").write_text(
        'import {test} from "node:test";import {enabled} from "./src/component.mjs";'
        'test("stable",()=>{});'
        + (
            'if(enabled)test("behavior",()=>{});'
            if mutation == "disappear"
            else 'test("behavior",{skip:!enabled},()=>{});'
        )
    )
    (tmp_path / ".gatekeeper/reasoning.json").unlink()
    assert not check_patch(tmp_path, (Edit(file="src/component.mjs", old="true", new="false"),))


def test_unrelated_unchecked_item_does_not_block(tmp_path: Path) -> None:
    item = setup(tmp_path, CASES[0])
    (tmp_path / "src/other.mjs").write_text("export function other(){return 1;}")
    unrelated = item.model_copy(
        update={"id": "other", "symbols": ("src/other.mjs#other",), "tests": ()}
    )
    save_items(tmp_path, (item, unrelated))
    assert check_patch(
        tmp_path,
        (Edit(file="src/component.mjs", old=CASES[0]["good"], new=CASES[0]["good"] + "\n"),),
    )


def test_inputs_changed_by_check_are_not_verified(tmp_path: Path) -> None:
    setup(tmp_path, CASES[0])
    with (tmp_path / "checks/contract.mjs").open("a") as output:
        output.write(
            'import {appendFileSync} from "node:fs";'
            'appendFileSync("src/component.mjs","\\n// changed");'
        )
    assert assess(tmp_path, True, True)[0].status == "stale"


def test_reasoning_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    from gatekeeper_graph.cli import main

    item = setup(tmp_path, CASES[0])
    item_path = tmp_path / "item.json"
    item_path.write_text(item.model_dump_json())
    assert main(["reasoning", "add", "--root", str(tmp_path), "--item", str(item_path)]) == 0
    assert main(["reasoning", "check", "--root", str(tmp_path)]) == 0
    assert main(["reasoning", "inspect", "--root", str(tmp_path)]) == 0
    assert '"verified"' in capsys.readouterr().out


def test_diagnosis_uses_linked_acceptance_gate(tmp_path: Path) -> None:
    from gatekeeper_graph.diagnosis import Candidate, probe

    case = CASES[0]
    setup(tmp_path, case)
    current = case["good"] + "\nexport const enabled = false;"
    replacement = case["bad"] + "\nexport const enabled = true;"
    (tmp_path / "src/component.mjs").write_text(current)
    (tmp_path / "public.test.mjs").write_text(
        'import {test} from "node:test";import assert from "node:assert/strict";'
        'import {enabled} from "./src/component.mjs";'
        'test("enabled",()=>assert.equal(enabled,true));'
    )
    candidate = Candidate(
        "src/component.mjs#fullPath", "src/component.mjs", 1, 2, 1, current, replacement
    )
    result = probe(tmp_path, Path("public.test.mjs"), candidate)
    assert result["after_exit_code"] == 0
    assert not result["verified"]
    assert result["regression_exit_code"] == 1


def test_linked_vitest_check(tmp_path: Path) -> None:
    import shutil

    modules = os.environ.get("GATEKEEPER_TEST_VITEST_MODULES")
    if not modules:
        pytest.skip("set GATEKEEPER_TEST_VITEST_MODULES to installed Vitest")
    item = setup(tmp_path, CASES[0])
    shutil.copytree(modules, tmp_path / "node_modules", symlinks=True)
    check = tmp_path / "checks/contract.vitest.test.mjs"
    check.write_text(
        'import {test,expect} from "vitest";'
        'import {fullPath} from "../src/component.mjs";'
        'test("optional base",()=>expect(fullPath(undefined,"https://example.test",false))'
        '.toBe("https://example.test"));'
    )
    save_items(
        tmp_path,
        (
            item.model_copy(
                update={"tests": ("checks/contract.vitest.test.mjs",), "runner": "vitest"}
            ),
        ),
    )
    assert assess(tmp_path, True, True)[0].status == "verified"
    (tmp_path / "src/component.mjs").write_text(CASES[0]["bad"])
    assert assess(tmp_path)[0].status == "stale"
    assert assess(tmp_path, True)[0].status == "violated"
