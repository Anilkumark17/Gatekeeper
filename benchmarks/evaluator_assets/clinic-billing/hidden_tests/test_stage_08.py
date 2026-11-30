from clinic_billing.receipt import render_receipt


def test_priority_fee_calculation():
    # unit: 2000, priority: max(50, (2000*5 + 99)//100) = 100
    # subtotal: 2000, surcharge: 200, fee: 150, priority: 100 => total: 2450
    receipt = render_receipt({
        "id": "C-1",
        "tier": "STANDARD",
        "unit_cents": 2000,
        "priority": True,
    })
    assert receipt["priority_cents"] == 100
    assert receipt["total_cents"] == 2450


def test_priority_fee_minimum_and_default():
    # unit: 500 => 500 * 5 = 2500 => (2500+99)//100 = 25 < 50 => minimum 50
    receipt_min = render_receipt({
        "id": "C-2",
        "tier": "STANDARD",
        "unit_cents": 500,
        "priority": True,
    })
    assert receipt_min["priority_cents"] == 50

    receipt_default = render_receipt({
        "id": "C-3",
        "tier": "STANDARD",
        "unit_cents": 500,
    })
    assert receipt_default["priority_cents"] == 0
