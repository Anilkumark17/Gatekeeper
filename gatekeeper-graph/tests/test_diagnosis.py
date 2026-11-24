import json
import shutil
from pathlib import Path

import pytest

from gatekeeper_graph.cli import main

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.mark.skipif(shutil.which("node") is None, reason="Node is required for the probe")
@pytest.mark.parametrize(
    ("app", "question", "cause", "original", "mutation", "entrypoint", "assertion"),
    [
        pytest.param(
            "shop",
            "The discount is too small.",
            "src/constants.js#DISCOUNT_RATE",
            "DISCOUNT_RATE = 0.1;",
            "DISCOUNT_RATE = 0.01;",
            "import { checkout } from './src/main.js';",
            "assert.equal(checkout('total', [100]), 'Till: $97.20 Total');",
            id="shop-discount",
        ),
        pytest.param(
            "booking",
            "A reservation still shows as held at the moment it expires.",
            "src/expiry.mjs#isReservationExpired",
            "nowMs >= expiresAtMs",
            "nowMs > expiresAtMs",
            "import { bookingStatus } from './src/booking.mjs';",
            "assert.equal(bookingStatus({ expiresAtMs: 2000 }, 2000), 'expired');",
            id="booking-expiry",
        ),
        pytest.param(
            "library",
            "Returned books still show up in the overdue list.",
            "src/loans.mjs#isOverdueBook",
            "loan.daysLate > 0 && !loan.returned",
            "loan.daysLate > 0",
            "import { overdueBooks } from './src/library.mjs';",
            """assert.deepEqual(overdueBooks([
  { title: 'Still out', daysLate: 3, returned: false },
  { title: 'Already returned', daysLate: 2, returned: true },
]), ['Still out']);""",
            id="library-overdue",
        ),
        pytest.param(
            "shipping",
            "A light parcel costs as much to ship as a heavy parcel.",
            "src/weights.mjs#parcelWeightKg",
            "grams / 1000",
            "grams / 100",
            "import { shippingPrice } from './src/shipping.mjs';",
            "assert.equal(shippingPrice({ grams: 1500 }), 5);",
            id="shipping-weight",
        ),
    ],
)
def test_diagnose_planted_bug(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    app: str,
    question: str,
    cause: str,
    original: str,
    mutation: str,
    entrypoint: str,
    assertion: str,
) -> None:
    baseline = FIXTURES / app
    root = tmp_path / app
    shutil.copytree(baseline, root)
    changed_file = root / cause.split("#")[0]
    source = changed_file.read_text(encoding="utf-8")
    assert source.count(original) == 1
    broken = source.replace(original, mutation)
    changed_file.write_text(broken, encoding="utf-8")
    (root / "regression.test.mjs").write_text(
        f"""
import {{ test }} from 'node:test';
import assert from 'node:assert/strict';
{entrypoint}

test('application behavior matches expectations', () => {{
  {assertion}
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
            str(baseline),
            "--test",
            "regression.test.mjs",
        ]
    )
    report = json.loads(capsys.readouterr().out)
    assert status == 0, report
    assert report["candidates"][0]["id"] == cause
    assert report["probe"]["before_exit_code"] == 1
    assert report["probe"]["after_exit_code"] == 0
    assert report["suggested_fix"]["id"] == cause
    if app == "shop":
        assert report["contract_mapping"] == "mapped"
        assert report["contracts"][0]["status"] == "declared"
    else:
        assert report["contract_mapping"] == "not_mapped"
        assert report["contracts"] == []
    assert changed_file.read_text(encoding="utf-8") == broken
