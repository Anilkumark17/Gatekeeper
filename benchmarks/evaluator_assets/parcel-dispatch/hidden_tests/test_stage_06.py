from parcel_dispatch.dispatch import batch_dispatch


def test_batch_sums_all_receipts():
    batch = batch_dispatch([
        {"id": "a", "zone": "metro", "unit_cents": 10, "quantity": 2},
        {"id": "b", "zone": " METRO ", "unit_cents": 20},
        {"id": "c", "zone": "rural-north", "unit_cents": 100, "discount_cents": 11},
    ])
    assert [r["order_id"] for r in batch["receipts"]] == ["a", "b", "c"]
    assert batch["totals_by_zone"] == {"METRO": 344, "RURAL_NORTH": 497}
    assert batch["total_cents"] == 841


def test_empty_batch():
    batch = batch_dispatch([])
    assert batch["receipts"] == []
    assert batch["totals_by_zone"] == {}
    assert batch["total_cents"] == 0
