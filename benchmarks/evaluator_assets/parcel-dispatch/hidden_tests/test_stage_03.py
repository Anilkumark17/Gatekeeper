from parcel_dispatch.pricing import quote


def test_discount_before_tax_and_shipping_after():
    priced = quote(113, "METRO", 14)
    assert priced["taxable_cents"] == 99
    assert priced["tax_cents"] == 9
    assert priced["total_cents"] == 258


def test_discount_cannot_make_subtotal_negative():
    priced = quote(42, "RURAL_NORTH", 55)
    assert priced["taxable_cents"] == priced["tax_cents"] == 0
    assert priced["total_cents"] == 400
