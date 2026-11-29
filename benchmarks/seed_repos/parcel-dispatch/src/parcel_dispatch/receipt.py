from .pricing import quote


def render_receipt(order):
    totals = quote(order["unit_cents"], order["zone"], order.get("discount_cents", 0))
    return {"order_id": order["id"], "zone": order["zone"], **totals}
