from clinic_billing.labels import print_label
from clinic_billing.receipt import render_receipt


def test_labels_use_canonical_tier():
    assert print_label({"id": "C-1", "tier": "specialist-urgent"}) == "CLAIM C-1 [SPECIALIST_URGENT]"


def test_receipt_uses_canonical_tier():
    receipt = render_receipt({"id": "C-2", "tier": "specialist urgent", "unit_cents": 1000})
    assert receipt["tier"] == "SPECIALIST_URGENT"
