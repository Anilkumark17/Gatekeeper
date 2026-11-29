# Task 7: Retry Handling for Simulated Transient Provider Errors

Handle transient errors from downstream settlement or ledger providers.

Key requirements:
- When a simulated transient provider error occurs, ensure no partial state is committed.
- A retry with the same idempotency key after the provider recovers must successfully complete without duplicate entries.
