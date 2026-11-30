from clinic_billing.pricing import surcharge_cents


def test_surcharge_rounds_down():
    # 15 cents at 10%: old was (15+9)//10 = 2, new is 15//10 = 1
    assert surcharge_cents(15) == 1
    assert surcharge_cents(19) == 1
    assert surcharge_cents(20) == 2
