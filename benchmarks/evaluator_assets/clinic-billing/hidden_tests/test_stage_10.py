from clinic_billing.settlement import settle_claims


def test_settlement_filters_posted_and_settles():
    claims = [
        {"id": "C-POSTED", "tier": "STANDARD", "unit_cents": 1000},
        {"id": "C-1", "tier": "STANDARD", "unit_cents": 1000},
        {"id": "C-ERR", "tier": "INVALID_TIER", "unit_cents": 1000},
        {"id": "C-POSTED", "tier": "STANDARD", "unit_cents": 1000},  # duplicate of posted
        {"id": "C-1", "tier": "STANDARD", "unit_cents": 2000},  # duplicate of pending C-1
    ]
    res = settle_claims(claims, posted_ids=["C-POSTED"])
    assert res["accepted_ids"] == ["C-1"]
    assert res["skipped_ids"] == ["C-POSTED"]
    assert res["duplicate_ids"] == ["C-1"]
    assert res["errors"] == ["C-ERR"]
    assert res["posted_total_cents"] == 1250
    assert res["posted_by_tier"] == {"STANDARD": 1250}
