import pytest
from clinic_billing.encounters import batch_claims


def test_partial_batch_collects_errors_and_continues():
    claims = [
        {"id": "C-1", "tier": "STANDARD", "unit_cents": 1000},
        {"id": "C-ERR-1", "tier": "INVALID_TIER", "unit_cents": 1000},
        {"id": "C-2", "tier": "STANDARD", "unit_cents": 2000},
        {"id": "C-ERR-2", "tier": "STANDARD", "unit_cents": 1000, "count": -1},
    ]
    batch = batch_claims(claims, allow_partial=True)
    assert [r["claim_id"] for r in batch["receipts"]] == ["C-1", "C-2"]
    assert batch["errors"] == ["C-ERR-1", "C-ERR-2"]
    assert batch["total_cents"] == 1250 + 2350


def test_strict_batch_still_raises():
    claims = [
        {"id": "C-1", "tier": "STANDARD", "unit_cents": 1000},
        {"id": "C-ERR-1", "tier": "INVALID_TIER", "unit_cents": 1000},
    ]
    with pytest.raises(ValueError):
        batch_claims(claims, allow_partial=False)
