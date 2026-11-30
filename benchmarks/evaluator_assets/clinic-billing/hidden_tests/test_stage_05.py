import pytest
from clinic_billing.pricing import quote
from clinic_billing.receipt import render_receipt


def test_claim_count_multiplies_subtotal():
    # 500 * 3 = 1500, discount 100 => taxable 1400, surcharge 140, fee 150 => 1690
    receipt = render_receipt({
        "id": "C-3",
        "tier": "STANDARD",
        "unit_cents": 500,
        "discount_cents": 100,
        "count": 3,
    })
    assert receipt["count"] == 3
    assert receipt["subtotal_cents"] == 1500
    assert receipt["total_cents"] == 1690


@pytest.mark.parametrize("bad_count", [0, -2, 1.5, True, False, "2"])
def test_invalid_counts(bad_count):
    with pytest.raises(ValueError, match="count must be a positive integer"):
        quote(500, "STANDARD", count=bad_count)
