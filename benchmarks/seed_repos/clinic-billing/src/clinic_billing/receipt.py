from .pricing import quote


def render_receipt(claim):
    totals = quote(claim["unit_cents"], claim["tier"], claim.get("discount_cents", 0))
    return {"claim_id": claim["id"], "tier": claim["tier"], **totals}
