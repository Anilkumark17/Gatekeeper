# Task 4: Request Idempotency

Transaction execution requests must be idempotent to prevent double-charging on network retries.

Key requirements:
- The transaction processor must accept an `idempotency_key`.
- Retrying with the same idempotency key and matching parameters must return the existing transaction record without duplicate journal or ledger postings.
- Reusing an idempotency key with conflicting parameters (different accounts or different amount) must be rejected with an `IdempotencyConflictError`.
