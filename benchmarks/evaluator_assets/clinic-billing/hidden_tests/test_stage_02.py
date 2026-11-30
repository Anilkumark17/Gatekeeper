import pytest
from clinic_billing.policy import normalize_tier, tier_fee


def test_tier_alias_and_fee():
    assert normalize_tier("standard") == "STANDARD"
    assert normalize_tier("specialist-urgent") == "SPECIALIST_URGENT"
    assert normalize_tier("  specialist   urgent  ") == "SPECIALIST_URGENT"
    assert tier_fee("specialist-urgent") == 400


def test_unknown_tier_is_rejected():
    with pytest.raises(ValueError, match="Unknown tier"):
        normalize_tier("concierge")
