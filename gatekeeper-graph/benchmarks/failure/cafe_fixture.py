"""Plant a cents mismatch at the Café Management checkout and tax boundary."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from parcel import record_baseline

SEED = Path(__file__).resolve().parents[3] / "benchmarks/seed_repos/cafe-management"
TEST = "tests/test_orders_checkout.py::test_order_and_checkout_seed"
CHECKOUT = "src/cafe/checkout/service.py"
TAX = "src/cafe/billing_tax/service.py"

TAX_TEST = """from cafe.billing_tax.service import TaxService


def test_tax_service_accepts_cents():
    service = TaxService(default_rate_percent=10.0)
    assert service.calculate_tax(109) == 11
    assert service.calculate_tax(1299) == 130
"""


def create(location: Path) -> dict[str, str]:
    location = location.resolve()
    root = location / "workspace"
    root.mkdir(parents=True)
    for name in ("src", "tests"):
        shutil.copytree(
            SEED / name,
            root / name,
            ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache"),
        )
    shutil.copyfile(SEED / "pyproject.toml", root / "pyproject.toml")
    (root / "tests/test_tax_contract.py").write_text(TAX_TEST, encoding="utf-8")
    manifest = {
        "contracts": [
            {
                "id": "cafe-tax-cents",
                "statement": (
                    "Checkout passes taxable cents to TaxService and adds the returned cents."
                ),
                "symbols": [f"{CHECKOUT}#calculate_bill", f"{TAX}#calculate_tax"],
                "tests": [TEST.split("::", 1)[0], "tests/test_tax_contract.py"],
            }
        ],
    }
    (root / "gatekeeper.contracts.json").write_text(json.dumps(manifest), encoding="utf-8")
    fixture = record_baseline(location, root, TEST, "graph-only:cafe-failure", "Café Management")
    changes = (
        (
            TAX,
            "rate_percent if rate_percent is not None else self.default_rate_percent",
            "self.default_rate_percent if rate_percent is None else rate_percent",
        ),
        (
            CHECKOUT,
            "self.tax_service.calculate_tax(taxable)",
            "self.tax_service.calculate_tax(taxable // 100)",
        ),
    )
    for relative, original, changed in changes:
        path = root / relative
        source = path.read_text(encoding="utf-8")
        if source.count(original) != 1:
            raise ValueError(f"Café fixture source changed in {relative}")
        path.write_text(source.replace(original, changed, 1), encoding="utf-8")
    return fixture
