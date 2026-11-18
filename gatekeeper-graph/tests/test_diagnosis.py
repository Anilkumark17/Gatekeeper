import json
import shutil
from pathlib import Path

import pytest

from gatekeeper_graph.cli import main

SHOP = Path(__file__).parent / "fixtures" / "shop"


@pytest.mark.skipif(shutil.which("node") is None, reason="Node is required for the probe")
def test_diagnose_discount_from_vague_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "shop"
    shutil.copytree(SHOP, root)
    constants = root / "src" / "constants.js"
    broken = constants.read_text().replace("DISCOUNT_RATE = 0.1;", "DISCOUNT_RATE = 0.01;")
    constants.write_text(broken)
    (root / "discount.test.js").write_text(
        """
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { checkout } from './src/main.js';

test('checkout applies the advertised discount and tax', () => {
  assert.equal(checkout('total', [100]), 'Till: $97.20 Total');
});
"""
    )
    monkeypatch.setenv("GATEKEEPER_LLM_PROVIDER", "ollama_http")
    monkeypatch.setenv("GATEKEEPER_LLM_BASE_URL", "http://127.0.0.1:1")
    graph = str(tmp_path / "graph.json")
    pack = str(tmp_path / "context.json")
    assert main(["build", str(root), "--out", graph]) == 0
    assert (
        main(["context", graph, "the discount is too small", "--root", str(root), "--out", pack])
        == 0
    )
    capsys.readouterr()

    assert (
        main(
            [
                "diagnose",
                pack,
                "--root",
                str(root),
                "--baseline",
                str(SHOP),
                "--test",
                "discount.test.js",
            ]
        )
        == 0
    )
    report = json.loads(capsys.readouterr().out)
    assert report["candidates"][0]["id"] == "src/constants.js#DISCOUNT_RATE"
    assert report["probe"]["before_exit_code"] == 1
    assert report["probe"]["after_exit_code"] == 0
    assert report["suggested_fix"]["replacement"] == "export const DISCOUNT_RATE = 0.1;\n"
    assert constants.read_text() == broken
