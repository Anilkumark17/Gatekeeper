from .receipt import render_receipt


def quote_claim(claim):
    return render_receipt(claim)


def batch_claims(claims):
    receipts = [quote_claim(claim) for claim in claims]
    last_total = receipts[-1]["total_cents"] if receipts else 0
    return {"receipts": receipts, "total_cents": last_total}
