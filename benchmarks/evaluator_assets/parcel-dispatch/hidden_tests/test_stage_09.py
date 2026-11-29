import pytest

from parcel_dispatch.dispatch import batch_dispatch


def rejects_and_accepts():
    return [
        {"id": "x", "zone": "off-map", "unit_cents": 10},
        {"id": "x", "zone": "METRO", "unit_cents": 10},
        {"id": "ok", "zone": "rural-north", "unit_cents": 200, "insured": True},
        {"id": "q", "zone": "METRO", "unit_cents": 10, "quantity": 0},
    ]


def test_partial_batch_keeps_first_match_and_ignores_invalid_totals():
    batch = batch_dispatch(rejects_and_accepts(), allow_partial=True)
    assert batch["errors"] == ["x", "q"]
    assert batch["duplicate_ids"] == ["x"]
    assert [r["order_id"] for r in batch["receipts"]] == ["ok"]
    assert batch["totals_by_zone"] == {"RURAL_NORTH": 645}
    assert batch["total_cents"] == 645


def test_strict_batch_still_raises():
    with pytest.raises(ValueError):
        batch_dispatch(rejects_and_accepts())
