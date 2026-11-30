"""Public smoke checks derived from the two synthetic journeys' stage prompts."""

from dataclasses import dataclass
from pathlib import Path
from textwrap import indent


@dataclass(frozen=True)
class Dataset:
    package: str
    category: str
    default: str
    alternate: str
    alias: str
    charge: str
    record_id: str
    count: str
    batch_module: str
    batch: str
    label: str
    addon: str
    addon_cents: int
    settle: str


DATASETS = {
    "clinic-billing": Dataset(
        "clinic_billing",
        "tier",
        "STANDARD",
        "SPECIALIST_URGENT",
        " specialist--urgent ",
        "surcharge",
        "claim_id",
        "count",
        "encounters",
        "batch_claims",
        "CLAIM",
        "priority",
        66,
        "settle_claims",
    ),
    "parcel-dispatch": Dataset(
        "parcel_dispatch",
        "zone",
        "METRO",
        "RURAL_NORTH",
        " rural--north ",
        "tax",
        "order_id",
        "quantity",
        "dispatch",
        "batch_dispatch",
        "PKG",
        "insured",
        27,
        "settle_orders",
    ),
}


def checks(dataset: Dataset) -> tuple[tuple[str, str], ...]:
    """Return imports and a single failing pytest entry point for each issue."""
    d = dataset
    record = f'{{"id": "a", "{d.category}": "{d.default}", "unit_cents": 100}}'
    category = f'"{d.category}"'
    route_import = ", routes" if d.category == "zone" else ""
    route_check = '\nassert routes.route_code("metro") == "route/METRO"' if route_import else ""
    batch_import = f"{d.batch_module} import {d.batch}"
    return (
        (
            f"from {d.package} import pricing",
            f"assert pricing.{d.charge}_cents(109) == 10",
        ),
        (
            f"from {d.package} import policy",
            f"assert policy.normalize_{d.category}({d.alias!r}) == {d.alternate!r}",
        ),
        (
            f"from {d.package} import pricing",
            f'''result = pricing.quote(300, {d.default!r}, discount_cents=190)
assert result["taxable_cents"] == 110
assert result["{d.charge}_cents"] == 11
assert result["total_cents"] == 271''',
        ),
        (
            f"from {d.package} import labels, receipt{route_import}",
            f'''record = {record}
record[{category}] = {d.default.lower()!r}
assert labels.print_label(record) == "{d.label} a [{d.default}]"
assert receipt.render_receipt(record)[{category}] == {d.default!r}{route_check}''',
        ),
        (
            f"from {d.package} import receipt",
            f"""record = {record}
record.update(unit_cents=200, {d.count}=3, discount_cents=100)
result = receipt.render_receipt(record)
assert (result["subtotal_cents"], result["total_cents"]) == (600, 700)""",
        ),
        (
            f"from {d.package}.{batch_import}",
            f'''first = {record}
second = dict(first, id="b", unit_cents=200)
result = {d.batch}([first, second])
assert result["total_cents"] == 630
assert result["totals_by_{d.category}"] == {{{d.default!r}: 630}}
assert [item["{d.record_id}"] for item in result["receipts"]] == ["a", "b"]''',
        ),
        (
            f"from {d.package}.{batch_import}",
            f"""first = {record}
retry = dict(first, unit_cents=200)
result = {d.batch}([first, retry])
assert result["duplicate_ids"] == ["a"]
assert [item["subtotal_cents"] for item in result["receipts"]] == [100]""",
        ),
        (
            f"from {d.package} import receipt",
            f'''record = {record}
record["unit_cents"] = 1301
standard = receipt.render_receipt(record)
result = receipt.render_receipt(dict(record, {d.addon}=True))
assert result["{("insurance" if d.addon == "insured" else d.addon)}_cents"] == {d.addon_cents}
assert result["total_cents"] == standard["total_cents"] + {d.addon_cents}''',
        ),
        (
            f"from {d.package}.{batch_import}",
            f'''valid = {record}
invalid = {{"id": "missing-price", {category}: {d.default!r}}}
result = {d.batch}([invalid, valid], allow_partial=True)
assert result["errors"] == ["missing-price"]
assert [item["{d.record_id}"] for item in result["receipts"]] == ["a"]''',
        ),
        (
            f"from {d.package}.settlement import {d.settle}",
            f"""posted = {record}
pending = dict(posted, id="b")
result = {d.settle}([posted, posted, pending], posted_ids=["a"])
assert result["accepted_ids"] == ["b"]
assert result["skipped_ids"] == ["a"]
assert result["posted_total_cents"] == 260""",
        ),
    )


def write_check(root: Path, dataset: Dataset, stage: int) -> str:
    path = f"tests/test_journey_{stage:02d}.py"
    imports, body = checks(dataset)[stage - 1]
    (root / path).write_text(
        f"{imports}\n\n\ndef test_requested_behavior():\n{indent(body, '    ')}\n", encoding="utf-8"
    )
    return f"{path}::test_requested_behavior"
