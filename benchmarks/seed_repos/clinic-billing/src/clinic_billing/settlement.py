from .encounters import batch_claims


def settle_claims(claims, posted_ids=()):
    batch = batch_claims(claims)
    return {
        "accepted_ids": [receipt["claim_id"] for receipt in batch["receipts"]],
        "posted_total_cents": batch["total_cents"],
    }
