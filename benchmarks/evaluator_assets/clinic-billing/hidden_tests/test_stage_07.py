from clinic_billing.encounters import batch_claims


def test_first_claim_wins_and_duplicates_reported():
    claims = [
        {"id": "C-1", "tier": "STANDARD", "unit_cents": 1000},
        {"id": "C-2", "tier": "STANDARD", "unit_cents": 2000},
        {"id": "C-1", "tier": "STANDARD", "unit_cents": 5000},  # duplicate
        {"id": "C-3", "tier": "STANDARD", "unit_cents": 3000},
        {"id": "C-2", "tier": "STANDARD", "unit_cents": 6000},  # duplicate
    ]
    batch = batch_claims(claims)
    assert [r["claim_id"] for r in batch["receipts"]] == ["C-1", "C-2", "C-3"]
    assert batch["duplicate_ids"] == ["C-1", "C-2"]
    # 1250 + 2350 + 3450 = 7050
    assert batch["total_cents"] == 7050
