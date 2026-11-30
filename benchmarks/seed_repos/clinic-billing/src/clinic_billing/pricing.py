from .policy import tier_fee


def surcharge_cents(taxable_cents):
    return (taxable_cents + 9) // 10


def quote(unit_cents, tier, discount_cents=0):
    subtotal = unit_cents
    surcharge = surcharge_cents(subtotal)
    fee = tier_fee(tier)
    return {
        "subtotal_cents": subtotal,
        "taxable_cents": subtotal,
        "surcharge_cents": surcharge,
        "fee_cents": fee,
        "total_cents": subtotal + surcharge + fee - discount_cents,
    }
