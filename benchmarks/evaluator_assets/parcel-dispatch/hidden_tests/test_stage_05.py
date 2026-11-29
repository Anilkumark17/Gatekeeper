import pytest

from parcel_dispatch.dispatch import quote_order
from parcel_dispatch.pricing import quote


def test_order_quantity_and_one_discount():
    order = {"id": "m1", "zone": " metro ", "unit_cents": 109, "quantity": 3, "discount_cents": 15}
    priced = quote_order(order)
    assert priced["subtotal_cents"] == 327
    assert priced["taxable_cents"] == 312
    assert priced["tax_cents"] == 31
    assert priced["total_cents"] == 493


@pytest.mark.parametrize("quantity", [0, -1, 2.5, True])
def test_invalid_quantities(quantity):
    with pytest.raises(ValueError):
        quote(500, "METRO", quantity=quantity)
