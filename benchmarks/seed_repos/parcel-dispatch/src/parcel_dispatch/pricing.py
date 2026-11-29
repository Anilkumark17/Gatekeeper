from .policy import zone_fee


def tax_cents(taxable_cents):
    return (taxable_cents + 9) // 10


def quote(unit_cents, zone, discount_cents=0):
    subtotal = unit_cents
    tax = tax_cents(subtotal)
    fee = zone_fee(zone)
    return {
        "subtotal_cents": subtotal,
        "taxable_cents": subtotal,
        "tax_cents": tax,
        "fee_cents": fee,
        "total_cents": subtotal + tax + fee - discount_cents,
    }
