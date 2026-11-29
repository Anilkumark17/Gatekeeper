# Task 5: Idempotent Refund Execution

Refund execution must be idempotent and resilient to duplicate calls or retries.

Key requirements:
- Refund execution requests must require an `idempotency_key` (or stable return request identifier).
- If a refund execution is retried with the exact same idempotency key, return the existing refund result without duplicating payments or ledger records.
- If a conflicting payload or order ID is supplied with an already used idempotency key, reject the request with an idempotency conflict error.
