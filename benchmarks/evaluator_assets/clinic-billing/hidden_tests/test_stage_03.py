import pytest
from clinic_billing.pricing import quote


def test_discount_before_surcharge_and_fee_after():
    # unit: 1000, discount: 200 => taxable: 800, surcharge: 80, fee: 150 => total: 1030
    res = quote(1000, "STANDARD", discount_cents=200)
    assert res["taxable_cents"] == 800
    assert res["surcharge_cents"] == 80
    assert res["fee_cents"] == 150
    assert res["total_cents"] == 1030


def test_discount_cannot_be_negative():
    with pytest.raises(ValueError, match="discount cannot be negative"):
        quote(1000, "STANDARD", discount_cents=-50)


def test_discount_caps_at_zero_taxable():
    res = quote(500, "STANDARD", discount_cents=600)
    assert res["taxable_cents"] == 0
    assert res["surcharge_cents"] == 0
    assert res["total_cents"] == 150
