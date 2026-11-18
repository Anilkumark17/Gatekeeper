import json
import shutil
from collections.abc import Callable
from pathlib import Path

import pytest

from gatekeeper_graph.cli import main
from gatekeeper_graph.context.eval_context import (
    _break_discount,
    _break_title_case,
    _shrink_rate,
    _throw_line_for,
)

SHOP = Path(__file__).parent / "fixtures" / "shop"


@pytest.mark.skipif(shutil.which("node") is None, reason="Node is required for the probe")
@pytest.mark.parametrize(
    ("plant", "cause", "module", "symbol", "arguments", "expected"),
    [
        pytest.param(
            _shrink_rate,
            "src/constants.js#DISCOUNT_RATE",
            "main",
            "checkout",
            "'total', [100]",
            "'Till: $97.20 Total'",
            id="discount-too-small",
        ),
        pytest.param(
            _break_discount,
            "src/math.js#applyDiscount",
            "main",
            "checkout",
            "'total', [100]",
            "'Till: $97.20 Total'",
            id="total-too-high",
        ),
        pytest.param(
            _break_title_case,
            "src/utils/string.js#titleCase",
            "summary",
            "header",
            "[]",
            "'Hello Ada Lovelace (0 items)'",
            id="wrong-case",
        ),
        pytest.param(
            _throw_line_for,
            "src/receipt.js#lineFor",
            "receipt",
            "lineFor",
            "{ name: '', price: 1 }",
            "' 1.00'",
            id="line-for-throws",
        ),
    ],
)
def test_diagnose_planted_bug(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    plant: Callable[[Path], str],
    cause: str,
    module: str,
    symbol: str,
    arguments: str,
    expected: str,
) -> None:
    root = tmp_path / "shop"
    shutil.copytree(SHOP, root)
    question = plant(root)
    changed_file = root / cause.split("#")[0]
    broken = changed_file.read_bytes()
    (root / "regression.test.js").write_text(
        f"""
import {{ test }} from 'node:test';
import assert from 'node:assert/strict';
import {{ {symbol} }} from './src/{module}.js';

test('fixture contract', () => {{
  assert.equal({symbol}({arguments}), {expected});
}});
""",
        encoding="utf-8",
    )
    monkeypatch.setenv("GATEKEEPER_LLM_PROVIDER", "ollama_http")
    monkeypatch.setenv("GATEKEEPER_LLM_BASE_URL", "http://127.0.0.1:1")
    graph = str(tmp_path / "graph.json")
    pack = str(tmp_path / "context.json")
    assert main(["build", str(root), "--out", graph]) == 0
    assert main(["context", graph, question, "--root", str(root), "--out", pack]) == 0
    capsys.readouterr()

    status = main(
        [
            "diagnose",
            pack,
            "--root",
            str(root),
            "--baseline",
            str(SHOP),
            "--test",
            "regression.test.js",
        ]
    )
    report = json.loads(capsys.readouterr().out)
    assert status == 0, report
    assert report["candidates"][0]["id"] == cause
    assert report["probe"]["before_exit_code"] == 1
    assert report["probe"]["after_exit_code"] == 0
    assert report["suggested_fix"]["id"] == cause
    assert changed_file.read_bytes() == broken
