from .receipt import render_receipt


def quote_order(order):
    return render_receipt(order)


def batch_dispatch(orders):
    receipts = [quote_order(order) for order in orders]
    last_total = receipts[-1]["total_cents"] if receipts else 0
    return {"receipts": receipts, "total_cents": last_total}
