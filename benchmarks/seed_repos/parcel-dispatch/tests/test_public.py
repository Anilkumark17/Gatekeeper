from parcel_dispatch.dispatch import quote_order
from parcel_dispatch.labels import print_label
from parcel_dispatch.routes import route_code


def test_default_quote():
    order = {"id": "base", "zone": "METRO", "unit_cents": 1000}
    assert quote_order(order)["total_cents"] == 1250


def test_existing_print_and_route_formats():
    assert print_label({"id": "base", "zone": "METRO"}) == "PKG base [METRO]"
    assert route_code("METRO") == "route/METRO"
