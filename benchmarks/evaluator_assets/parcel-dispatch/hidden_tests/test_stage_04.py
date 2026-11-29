from parcel_dispatch.labels import print_label
from parcel_dispatch.receipt import render_receipt
from parcel_dispatch.routes import route_code


def test_routes_and_labels_use_the_canonical_zone():
    order = {"id": "r1", "zone": " rural-north "}
    assert route_code(order["zone"]) == "route/RURAL_NORTH"
    assert print_label(order) == "PKG r1 [RURAL_NORTH]"


def test_receipt_displays_canonical_zone():
    order = {"id": "r2", "zone": "  metro ", "unit_cents": 500}
    assert render_receipt(order)["zone"] == "METRO"
