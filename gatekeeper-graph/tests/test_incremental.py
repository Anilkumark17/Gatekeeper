"""Incremental parsing must preserve full-rebuild graph semantics."""

import json
import os
from pathlib import Path

import pytest

import gatekeeper_graph.incremental as incremental
from gatekeeper_graph.builder import build_graph
from gatekeeper_graph.cli import main
from gatekeeper_graph.incremental import IncrementalBuilder
from gatekeeper_graph.models import EdgeType, graph_to_json
from gatekeeper_graph.reasoning import Item, save_items
from gatekeeper_graph.store import load_graph


def project(root: Path) -> Path:
    (root / "src").mkdir()
    (root / "src/rate.mjs").write_text("export const rate = 1;\n")
    (root / "src/index.mjs").write_text('export {rate} from "./rate.mjs";\n')
    (root / "src/main.mjs").write_text(
        'import {rate} from "./index.mjs"; export function total(){return rate;}\n'
    )
    return root


def equal_to_full(indexer: IncrementalBuilder):
    result = indexer.build()
    full = build_graph(indexer.root)
    assert graph_to_json(result.graph) == graph_to_json(full.graph)
    assert result.stats.nodes == full.stats.nodes
    assert result.stats.edges == full.stats.edges
    assert result.stats.dropped_calls == full.stats.dropped_calls
    return result


def test_content_hash_hits_and_one_edit_without_mtime_change(tmp_path, monkeypatch):
    root = project(tmp_path)
    calls = []
    parse = incremental.parse_source

    def counted(raw, path):
        calls.append(path)
        return parse(raw, path)

    monkeypatch.setattr(incremental, "parse_source", counted)
    indexer = IncrementalBuilder(root)
    cold = equal_to_full(indexer)
    assert cold.stats.files_parsed == 3 and len(calls) == 3
    calls.clear()
    warm = equal_to_full(indexer)
    assert warm.stats.files_parsed == 0 and warm.stats.files_reused == 3 and not calls
    source = root / "src/rate.mjs"
    original = source.stat()
    source.write_text(source.read_text().replace("= 1", "= 2"))
    os.utime(source, ns=(original.st_atime_ns, original.st_mtime_ns))
    result = equal_to_full(indexer)
    assert result.stats.files_parsed == 1 and result.stats.files_reused == 2
    assert calls == ["src/rate.mjs"]
    calls.clear()
    os.utime(source, None)
    assert equal_to_full(indexer).stats.files_parsed == 0 and not calls


def test_add_delete_and_rename_relink_unchanged_importers(tmp_path):
    root = project(tmp_path)
    main_source = root / "src/main.mjs"
    main_source.write_text(
        'import {extra} from "./extra.mjs"; export function total(){return extra();}'
    )
    indexer = IncrementalBuilder(root)
    equal_to_full(indexer)
    extra = root / "src/extra.mjs"
    extra.write_text("export function extra(){return 3;}")
    added = equal_to_full(indexer)
    assert added.stats.files_parsed == 1 and added.stats.files_reused == 3
    assert any(
        e.type is EdgeType.CALLS and e.target == "src/extra.mjs#extra" for e in added.graph.edges
    )
    extra.rename(root / "src/renamed.mjs")
    renamed = equal_to_full(indexer)
    assert renamed.stats.files_parsed == 1 and renamed.stats.files_removed == 1
    assert "src/extra.mjs#extra" not in renamed.graph.nodes
    assert not any(e.target == "src/extra.mjs#extra" for e in renamed.graph.edges)
    (root / "src/renamed.mjs").unlink()
    deleted = equal_to_full(indexer)
    assert deleted.stats.files_parsed == 0 and deleted.stats.files_removed == 1
    assert deleted.stats.files_reused == 3


def test_barrel_export_edit_refreshes_unchanged_consumer(tmp_path):
    root = project(tmp_path)
    (root / "src/other.mjs").write_text("export const rate = 8;")
    indexer = IncrementalBuilder(root)
    equal_to_full(indexer)
    (root / "src/index.mjs").write_text('export {rate} from "./other.mjs";')
    changed = equal_to_full(indexer)
    assert changed.stats.files_parsed == 1 and changed.stats.files_reused == 3
    assert any(
        e.source == "src/main.mjs#total" and e.target == "src/other.mjs#rate"
        for e in changed.graph.edges
    )


def test_alias_change_needs_no_source_parse(tmp_path):
    root = project(tmp_path)
    (root / "src/other.mjs").write_text("export const rate = 8;")
    (root / "src/main.mjs").write_text(
        'import {rate} from "@rate"; export function total(){return rate;}'
    )
    config = root / "jsconfig.json"
    config.write_text(json.dumps({"compilerOptions": {"paths": {"@rate": ["src/rate.mjs"]}}}))
    indexer = IncrementalBuilder(root)
    equal_to_full(indexer)
    config.write_text(json.dumps({"compilerOptions": {"paths": {"@rate": ["src/other.mjs"]}}}))
    result = equal_to_full(indexer)
    assert result.stats.files_parsed == 0 and result.stats.files_reused == 4
    assert any(
        e.source == "src/main.mjs#total" and e.target == "src/other.mjs#rate"
        for e in result.graph.edges
    )


@pytest.mark.parametrize("kind", ["reasoning", "contract"])
def test_declaration_edits_and_removal_refresh_without_parsing(tmp_path, kind):
    root = project(tmp_path)
    (root / "public.test.mjs").write_text('import {test} from "node:test";test("smoke",()=>{});')
    indexer = IncrementalBuilder(root)
    equal_to_full(indexer)
    if kind == "reasoning":
        item = Item(
            id="price",
            kind="requirement",
            statement="Use the configured rate",
            rationale="Pricing policy",
            symbols=("src/main.mjs#total",),
            tests=("public.test.mjs",),
        )
        save_items(root, (item,))
        path = root / ".gatekeeper/reasoning.json"
        identity = "reasoning:price"
    else:
        path = root / "gatekeeper.contracts.json"
        path.write_text(
            json.dumps(
                {
                    "version": 1,
                    "contracts": [
                        {
                            "id": "price",
                            "statement": "Use the configured rate",
                            "symbols": ["src/main.mjs#total"],
                            "tests": ["public.test.mjs"],
                        }
                    ],
                }
            )
        )
        identity = "contract:price"
    added = equal_to_full(indexer)
    assert identity in added.graph.nodes and added.stats.files_parsed == 0
    old_hash = added.graph.nodes[identity].hash
    path.write_text(
        path.read_text().replace("Use the configured rate", "Preserve the configured rate")
    )
    changed = equal_to_full(indexer)
    assert changed.stats.files_parsed == 0 and changed.graph.nodes[identity].hash != old_hash
    path.unlink()
    removed = equal_to_full(indexer)
    assert removed.stats.files_parsed == 0 and identity not in removed.graph.nodes


@pytest.mark.parametrize(
    "value",
    [b"x" * 5001, b"x\n" * 500001, b"\xef\xbb\xbfexport const rate = 2;", b"export const rate = ("],
)
def test_eligibility_bom_and_partial_edit_match_full(tmp_path, value):
    root = project(tmp_path)
    indexer = IncrementalBuilder(root)
    equal_to_full(indexer)
    source = root / "src/rate.mjs"
    source.write_bytes(value)
    equal_to_full(indexer)
    source.write_text("export const rate = 3;")
    assert equal_to_full(indexer).stats.files_parsed == 1


def test_unreadable_file_is_not_reused_and_recovers(tmp_path, monkeypatch):
    root = project(tmp_path)
    indexer = IncrementalBuilder(root)
    equal_to_full(indexer)
    source = root / "src/rate.mjs"
    original_read = Path.read_bytes

    def read(path):
        if path == source:
            raise PermissionError("temporarily unreadable")
        return original_read(path)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "read_bytes", read)
        result = equal_to_full(indexer)
        assert result.stats.files_skipped == 1
        assert "src/rate.mjs#rate" not in result.graph.nodes
    assert equal_to_full(indexer).stats.files_parsed == 1


def test_ignored_and_declaration_files_do_not_enter_cache(tmp_path):
    root = project(tmp_path)
    indexer = IncrementalBuilder(root)
    equal_to_full(indexer)
    (root / "node_modules").mkdir()
    (root / "node_modules/ignored.js").write_text("export const secret = 1;")
    (root / "src/types.d.ts").write_text("export declare const rate: number;")
    result = equal_to_full(indexer)
    assert result.stats.files_found == 3 and result.stats.files_parsed == 0


def test_failed_update_does_not_commit_cache_and_result_mutation_is_isolated(tmp_path):
    root = project(tmp_path)
    indexer = IncrementalBuilder(root)
    previous = equal_to_full(indexer)
    previous.graph.nodes["src/rate.mjs#rate"].summary = "Should not enter cache"
    previous.extractions["src/rate.mjs"].nodes[0].summary = "Also external state"
    assert equal_to_full(indexer).graph.nodes["src/rate.mjs#rate"].summary is None
    (root / "src/rate.mjs").write_text("export const rate = 2;")
    invalid = root / ".gatekeeper/reasoning.json"
    invalid.parent.mkdir()
    invalid.write_text("not JSON")
    with pytest.raises(ValueError):
        indexer.build()
    invalid.unlink()
    assert equal_to_full(indexer).stats.files_parsed == 1


def test_watch_uses_one_cache_and_no_model_when_summaries_disabled(tmp_path, monkeypatch, capsys):
    root = project(tmp_path)
    output = tmp_path.parent / (tmp_path.name + ".graph.json")

    def no_model():
        raise AssertionError("A deterministic watch update must not construct a model")

    def watch(source, callback):
        assert source == root
        (root / "src/rate.mjs").write_text("export const rate = 2;")
        callback()
        callback()

    monkeypatch.setattr("gatekeeper_graph.cli._summary_client", no_model)
    monkeypatch.setattr("gatekeeper_graph.cli.watch", watch)
    assert main(["watch", str(root), "--out", str(output), "--no-summaries"]) == 0
    text = capsys.readouterr().out
    assert (
        "parsed=3 reused=0" in text and "parsed=1 reused=2" in text and "parsed=0 reused=3" in text
    )
    assert graph_to_json(load_graph(output)) == graph_to_json(build_graph(root).graph)


def test_constant_receiver_self_reference_keeps_recursive_calls(tmp_path):
    root = project(tmp_path)
    (root / "src/recursive.mjs").write_text(
        "export const registry = {run(){return registry.get();}};"
        "export function recurse(){return recurse();}"
    )
    indexer = IncrementalBuilder(root)
    result = equal_to_full(indexer)
    assert not any(
        e.source == e.target and e.type is not EdgeType.CALLS for e in result.graph.edges
    )
    assert any(
        e.source == e.target == "src/recursive.mjs#recurse" and e.type is EdgeType.CALLS
        for e in result.graph.edges
    )
