"""Observe real Node processes and keep selection at least as conservative as its evidence."""

import json

from gatekeeper_graph.reasoning import Item, save_items
from gatekeeper_graph.regression import CACHE, State, Verifier, execute


def setup(root):
    (root / "src").mkdir()
    (root / "tests").mkdir()
    (root / "src/math.mjs").write_text(
        "export function add(a,b){return a+b;}\nexport function sub(a,b){return a-b;}"
    )
    (root / "src/index.mjs").write_text('export {add,sub} from "./math.mjs";')
    (root / "src/other.mjs").write_text('export function other(){return "unchanged";}')
    for name, symbol, expression in (
        ("add", "add", "add(2,3),5"),
        ("sub", "sub", "sub(5,3),2"),
        ("other", "other", 'other(),"unchanged"'),
    ):
        source = "other" if symbol == "other" else "index"
        (root / f"tests/{name}.test.mjs").write_text(
            'import {test} from "node:test";import assert from "node:assert/strict";'
            f'import {{{symbol}}} from "../src/{source}.mjs";'
            f'test("{name} behavior",()=>assert.equal({expression}));'
        )
    save_items(
        root,
        (
            Item(
                id="addition",
                kind="requirement",
                statement="Addition preserves sums",
                rationale="Arithmetic contract",
                symbols=("src/math.mjs#add",),
                tests=("tests/add.test.mjs",),
            ),
        ),
    )
    verifier = Verifier(root)
    assert verifier.verify(prime=True).passed
    return verifier


def test_function_selection_and_file_control(tmp_path):
    verifier = setup(tmp_path)
    source = tmp_path / "src/math.mjs"
    source.write_text(source.read_text().replace("return a+b", "return a-b"))
    file = verifier.verify("file")
    impact = verifier.verify("impact")
    assert not file.passed and not impact.passed
    assert file.selected == ("tests/add.test.mjs", "tests/sub.test.mjs")
    assert impact.selected == ("tests/add.test.mjs",)
    assert impact.requirements["addition"] == "violated"
    assert not execute(tmp_path).passed
    source.write_text(
        source.read_text().replace("function add(a,b){return a-b", "function add(a,b){return a+b")
    )
    restored = verifier.verify()
    assert restored.passed


def test_cached_evidence_survives_new_verifier_and_mutable_body_length(tmp_path):
    verifier = setup(tmp_path)
    assert Verifier(tmp_path).verify().route == "cached"
    source = tmp_path / "src/math.mjs"
    source.write_text(source.read_text().replace("return a+b", "return (a + b)"))
    report = verifier.verify()
    assert report.passed and report.selected == ("tests/add.test.mjs",)
    assert "tests/sub.test.mjs" in report.reused
    assert Verifier(tmp_path).verify().route == "cached"


def test_top_level_or_config_changes_are_conservative(tmp_path):
    verifier = setup(tmp_path)
    source = tmp_path / "src/math.mjs"
    source.write_text("// a structural change\n" + source.read_text())
    report = verifier.verify()
    assert report.passed and report.selected == ("tests/add.test.mjs", "tests/sub.test.mjs")
    (tmp_path / "package.json").write_text('{"type":"module"}')
    report = verifier.verify()
    assert report.passed and report.route == "full" and report.executed_test_files == 3


def test_dynamic_loading_and_external_code_fall_back(tmp_path):
    verifier = setup(tmp_path)
    source = tmp_path / "src/math.mjs"
    source.write_text('import {readFile} from "node:fs/promises";\n' + source.read_text())
    assert verifier.verify().route == "full"
    source.write_text(source.read_text().replace("return a+b", "return a-b"))
    report = verifier.verify()
    assert not report.passed and report.route == "full"
    assert any("Incomplete static coverage" in r for r in report.reasons)


def test_assertions_cannot_disappear_or_be_skipped(tmp_path):
    verifier = setup(tmp_path)
    test = tmp_path / "tests/add.test.mjs"
    test.write_text(test.read_text().replace('test("add behavior"', 'test.skip("add behavior"'))
    report = verifier.verify()
    assert not report.passed
    assert any("inventory" in reason or "Skipped" in reason for reason in report.reasons)


def test_corrupt_or_changed_runtime_checkpoint_forces_full(tmp_path, monkeypatch):
    verifier = setup(tmp_path)
    checkpoint = tmp_path / CACHE
    checkpoint.write_text("invalid")
    assert verifier.verify().route == "full"
    monkeypatch.setenv("GATEKEEPER_TEST_CONTEXT", "changed")
    assert verifier.verify().route == "full"


def test_new_and_deleted_test_files_do_not_reuse_stale_success(tmp_path):
    verifier = setup(tmp_path)
    added = tmp_path / "tests/new.test.mjs"
    added.write_text('import {test} from "node:test";test("new check",()=>{});')
    assert verifier.verify().route == "full"
    added.unlink()
    report = verifier.verify()
    assert not report.passed and report.route == "full"
    assert any("inventory" in r for r in report.reasons)


def test_inputs_modified_by_test_are_not_cached(tmp_path):
    verifier = setup(tmp_path)
    test = tmp_path / "tests/add.test.mjs"
    test.write_text(
        test.read_text() + 'import {appendFileSync} from "node:fs";'
        'appendFileSync("src/other.mjs","\\n// wrote during test");'
    )
    before = State.model_validate_json((tmp_path / CACHE).read_bytes()).files
    report = verifier.verify()
    assert not report.passed and "Inputs changed during verification" in report.reasons
    after = State.model_validate_json((tmp_path / CACHE).read_bytes()).files
    assert before == after


def test_cli_primes_and_reuses(tmp_path, capsys):
    from gatekeeper_graph.cli import main

    setup(tmp_path)
    assert main(["verify", "--root", str(tmp_path)]) == 0
    assert json.loads(capsys.readouterr().out)["route"] == "cached"


def test_shared_callback_factory_does_not_join_unrelated_entry_files(tmp_path):
    verifier = setup(tmp_path)
    (tmp_path / "src/call.mjs").write_text("export function call(fn,a,b){return fn(a,b);}")
    for name, symbol, args in (("add", "add", "2,3),5"), ("sub", "sub", "5,3),2")):
        (tmp_path / f"tests/{name}.test.mjs").write_text(
            'import {test} from "node:test";import assert from "node:assert/strict";'
            'import {call} from "../src/call.mjs";'
            f'import {{{symbol}}} from "../src/index.mjs";'
            f'test("{name} behavior",()=>assert.equal(call({symbol},{args}));'
        )
    assert verifier.verify(prime=True).passed
    source = tmp_path / "src/math.mjs"
    source.write_text(source.read_text().replace("return a+b", "return a-b"))
    report = verifier.verify()
    assert not report.passed and report.selected == ("tests/add.test.mjs",)


def test_graph_failure_runs_full_suite_without_advancing_checkpoint(tmp_path, monkeypatch):
    verifier = setup(tmp_path)
    before = (tmp_path / CACHE).read_bytes()

    def fail():
        raise ValueError("Graph unavailable")

    monkeypatch.setattr(verifier.indexer, "build", fail)
    report = verifier.verify()
    assert report.route == "full" and not report.passed and report.executed_test_files == 3
    assert report.requirements == {"addition": "needs_review"}
    assert (tmp_path / CACHE).read_bytes() == before
    save_items(tmp_path, ())
    assert verifier.verify().passed
    (tmp_path / "tests/add.test.mjs").unlink()
    assert not verifier.verify().passed
    assert (tmp_path / CACHE).read_bytes() == before


def test_removed_source_and_function_signature_force_full(tmp_path):
    verifier = setup(tmp_path)
    source = tmp_path / "src/math.mjs"
    source.write_text(source.read_text().replace("add(a,b)", "renamed(a,b)"))
    report = verifier.verify()
    assert report.route == "full" and not report.passed
    source.unlink()
    assert verifier.verify().route == "full"


def test_vitest_literal_config_and_alias_base_url(tmp_path):
    from gatekeeper_graph.resolver.config import load_config
    from gatekeeper_graph.resolver.vitest_config import read_config

    (tmp_path / "src").mkdir()
    (tmp_path / "src/index.js").write_text("export const value=1;")
    (tmp_path / "jsconfig.json").write_text('{"compilerOptions":{"baseUrl":"src"}}')
    config = tmp_path / "vitest.config.js"
    config.write_text(
        'import {defineConfig} from "vitest/config";'
        'export default defineConfig({resolve:{alias:{"app":"src/index.js"}},'
        'test:{include:["test/*-test.js"]}});'
    )
    aliases, files, issues = read_config(tmp_path)
    assert aliases == {"app": ("src/index.js",)} and files == ("vitest.config.js",) and not issues
    assert load_config(tmp_path).paths["app"] == ("index.js",)
    config.write_text('export default {test:{setupFiles:["./hidden-setup.js"]}};')
    assert read_config(tmp_path)[2]


def test_vitest_executes_selected_files_with_same_inventory(tmp_path):
    import os

    import pytest

    from gatekeeper_graph.reasoning import load_items

    modules = os.environ.get("GATEKEEPER_TEST_VITEST_MODULES")
    if not modules:
        pytest.skip("Set installed Vitest modules for integration")
    setup(tmp_path)
    (tmp_path / "node_modules").symlink_to(modules, target_is_directory=True)
    for test in (tmp_path / "tests").glob("*.test.mjs"):
        test.write_text(test.read_text().replace('"node:test"', '"vitest"'))
    save_items(
        tmp_path,
        tuple(item.model_copy(update={"runner": "vitest"}) for item in load_items(tmp_path)),
    )
    verifier = Verifier(tmp_path, "vitest")
    assert verifier.verify(prime=True).passed
    source = tmp_path / "src/math.mjs"
    source.write_text(source.read_text().replace("return a+b", "return a-b"))
    report = verifier.verify()
    assert not report.passed and report.selected == ("tests/add.test.mjs",)
    assert report.requirements["addition"] == "violated"
