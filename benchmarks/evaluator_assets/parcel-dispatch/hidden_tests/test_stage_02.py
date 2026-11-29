import pytest

from parcel_dispatch.policy import normalize_zone, zone_fee


def test_zone_alias_and_fee():
    assert normalize_zone("  rural-  north ") == "RURAL_NORTH"
    assert zone_fee(" metro ") == 150


def test_unknown_zone_is_rejected():
    with pytest.raises(ValueError):
        normalize_zone("off-map")
