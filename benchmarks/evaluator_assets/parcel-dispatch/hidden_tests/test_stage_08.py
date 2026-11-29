from parcel_dispatch.dispatch import quote_order


def test_insurance_uses_full_quantity_and_is_untaxed():
    order = {"id": "i1", "zone": "METRO", "unit_cents": 1001, "quantity": 2,
             "insured": True, "discount_cents": 1000}
    receipt = quote_order(order)
    assert receipt["insurance_cents"] == 41
    assert receipt["fee_cents"] == 150
    assert receipt["tax_cents"] == 100
    assert receipt["total_cents"] == 1293


def test_insurance_minimum_and_default():
    order = {"id": "i2", "zone": " METRO ", "unit_cents": 100}
    assert quote_order(order)["insurance_cents"] == 0
    assert quote_order(dict(order, insured=True))["insurance_cents"] == 25
