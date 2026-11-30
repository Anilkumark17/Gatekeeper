from clinic_billing.encounters import quote_claim
from clinic_billing.labels import print_label
from clinic_billing.routes import route_code


def test_default_quote():
    claim = {"id": "CLM-001", "tier": "STANDARD", "unit_cents": 1000}
    assert quote_claim(claim)["total_cents"] == 1250


def test_existing_print_and_route_formats():
    assert print_label({"id": "CLM-001", "tier": "STANDARD"}) == "CLAIM CLM-001 [STANDARD]"
    assert route_code("STANDARD") == "dept/STANDARD"
