from parcel_dispatch.pricing import tax_cents


def test_tax_rounds_down():
    assert [tax_cents(cents) for cents in (9, 10, 19, 103)] == [0, 1, 1, 10]
