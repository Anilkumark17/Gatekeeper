"""Create an isolated public Parcel Dispatch diagnosis fixture and source graph."""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from importlib.util import find_spec
from pathlib import Path

if find_spec("gatekeeper_graph") is None:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from gatekeeper_graph.memory.graph import Memory
from gatekeeper_graph.memory.settings import Budget

SEED = Path(__file__).resolve().parents[3] / "benchmarks/seed_repos/parcel-dispatch"
MODULES = ("__init__", "dispatch", "labels", "policy", "pricing", "receipt", "routes", "settlement")
CASES = {
    "units": (
        ("dispatch", "render_receipt(order)", "render_receipt(dict(order))"),
        ("pricing", "subtotal = unit_cents", "subtotal = unit_cents * 100"),
    ),
    "ordering": (("dispatch", "for order in orders]", "for order in reversed(orders)]"),),
    "interface": (("policy", "return raw.upper()", "return raw.lower()"),),
}
TEST = "tests/test_contracts.py::test_{}"
PUBLIC_TESTS = """from parcel_dispatch.dispatch import quote_order
from parcel_dispatch.settlement import settle_orders


def test_units():
    assert quote_order({"id": "A", "zone": "METRO", "unit_cents": 1000})["total_cents"] == 1250


def test_ordering():
    orders = [
        {"id": item, "zone": "METRO", "unit_cents": 1000} for item in ("b", "a", "c")
    ]
    assert settle_orders(orders)["accepted_ids"] == ["b", "a", "c"]


def test_interface():
    assert quote_order({"id": "A", "zone": "metro", "unit_cents": 200})["fee_cents"] == 150
"""


def git(root: Path, *args: str) -> str:
    return subprocess.check_output(["git", "-C", str(root), *args], text=True).strip()


def record_baseline(
    location: Path, root: Path, test: str, run: str, project: str
) -> dict[str, str]:
    git(root, "init", "-q")
    git(root, "add", ".")
    git(
        root,
        "-c",
        "user.name=Gatekeeper Fixture",
        "-c",
        "user.email=fixture@example.invalid",
        "-c",
        "commit.gpgsign=false",
        "commit",
        "-qm",
        f"Public {project} baseline",
    )
    git(root, "tag", "known-good")
    database = location / "workspace.sqlite3"
    memory = Memory(database, root, run)
    with memory.graph(Budget()) as graph:
        graph.expand([test.split("::", 1)[0]], Budget())
    return {
        "root": str(root),
        "graph": str(database),
        "known_good": git(root, "rev-parse", "HEAD"),
        "test": test,
    }


def create(location: Path, case: str) -> dict[str, str]:
    location = location.resolve()
    location.mkdir(parents=True)
    root = location / "workspace"
    package = root / "src/parcel_dispatch"
    package.mkdir(parents=True)
    for module in MODULES:
        name = f"{module}.py"
        shutil.copyfile(SEED / "src/parcel_dispatch" / name, package / name)
    shutil.copyfile(SEED / "pyproject.toml", root / "pyproject.toml")
    (root / "tests").mkdir()
    shutil.copyfile(SEED / "tests/test_public.py", root / "tests/test_public.py")
    (root / "tests/test_contracts.py").write_text(PUBLIC_TESTS)
    manifest = {
        "contracts": [
            {
                "id": "parcel-pricing-units",
                "statement": "Dispatch and pricing exchange amounts as integer cents",
                "symbols": [
                    "src/parcel_dispatch/dispatch.py#quote_order",
                    "src/parcel_dispatch/pricing.py#quote",
                ],
                "tests": ["tests/test_contracts.py"],
            },
            {
                "id": "parcel-settlement-order",
                "statement": "Settlement preserves dispatch receipt order from input orders",
                "symbols": [
                    "src/parcel_dispatch/dispatch.py#batch_dispatch",
                    "src/parcel_dispatch/settlement.py#settle_orders",
                ],
                "tests": ["tests/test_contracts.py"],
            },
        ],
    }
    (root / "gatekeeper.contracts.json").write_text(json.dumps(manifest))
    fixture = record_baseline(
        location, root, TEST.format(case), "graph-only:parcel-failure", "Parcel Dispatch"
    )
    for module, before, after in CASES[case]:
        path = package / f"{module}.py"
        contents = path.read_text()
        if contents.count(before) != 1:
            raise ValueError(f"Parcel fixture source changed in {module}")
        path.write_text(contents.replace(before, after, 1))
    return fixture


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("location", type=Path)
    parser.add_argument("--case", choices=CASES, default="units")
    options = parser.parse_args()
    print(json.dumps(create(options.location, options.case), indent=2))
