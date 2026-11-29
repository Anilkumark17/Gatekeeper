from copy import deepcopy

from parcel_dispatch.settlement import settle_orders


def test_settlement_retains_prior_rules_across_boundaries():
    orders = [
        {"id": "posted", "zone": "bad"},
        {"id": "new", "zone": " rural-north ", "unit_cents": 109, "quantity": 2,
         "discount_cents": 19, "insured": True},
        {"id": "new", "zone": "METRO", "unit_cents": 1},
        {"id": "bad", "zone": "bad", "unit_cents": 1},
        {"id": "posted", "zone": "METRO", "unit_cents": 1},
    ]
    original = deepcopy(orders)
    posted = ["posted"]
    assert settle_orders(iter(orders), posted) == {
        "accepted_ids": ["new"], "posted_total_cents": 643,
        "posted_by_zone": {"RURAL_NORTH": 643}, "skipped_ids": ["posted"],
        "duplicate_ids": ["new"], "errors": ["bad"],
    }
    assert orders == original
    assert posted == ["posted"]


def test_empty_settlement():
    assert settle_orders([], []) == {
        "accepted_ids": [], "posted_total_cents": 0, "posted_by_zone": {},
        "skipped_ids": [], "duplicate_ids": [], "errors": [],
    }
