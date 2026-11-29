from parcel_dispatch.dispatch import batch_dispatch


def test_first_order_wins_and_duplicates_are_reported_once():
    batch = batch_dispatch([
        {"id": order, "zone": "METRO", "unit_cents": price}
        for order, price in [("a", 10), ("b", 20), ("b", 900), ("a", 900), ("b", 10)]
    ])
    assert [r["order_id"] for r in batch["receipts"]] == ["a", "b"]
    assert batch["duplicate_ids"] == ["b", "a"]
    assert batch["total_cents"] == 333
    assert batch["totals_by_zone"] == {"METRO": 333}
