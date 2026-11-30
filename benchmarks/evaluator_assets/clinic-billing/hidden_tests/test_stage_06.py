from clinic_billing.encounters import batch_claims


def test_batch_sums_all_receipts():
    claims = [
        {"id": "C-1", "tier": "STANDARD", "unit_cents": 1000},  # 1000 + 100 + 150 = 1250
        {"id": "C-2", "tier": "specialist-urgent", "unit_cents": 1000},  # 1000 + 100 + 400 = 1500
        {"id": "C-3", "tier": "STANDARD", "unit_cents": 2000},  # 2000 + 200 + 150 = 2350
    ]
    batch = batch_claims(claims)
    assert len(batch["receipts"]) == 3
    assert batch["total_cents"] == 1250 + 1500 + 2350
    assert batch["totals_by_tier"] == {
        "STANDARD": 1250 + 2350,
        "SPECIALIST_URGENT": 1500,
    }


def test_empty_batch():
    batch = batch_claims([])
    assert batch["receipts"] == []
    assert batch["total_cents"] == 0
    assert batch["totals_by_tier"] == {}
