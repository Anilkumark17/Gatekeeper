from .dispatch import batch_dispatch


def settle_orders(orders, posted_ids=()):
    batch = batch_dispatch(orders)
    return {
        "accepted_ids": [receipt["order_id"] for receipt in batch["receipts"]],
        "posted_total_cents": batch["total_cents"],
    }
