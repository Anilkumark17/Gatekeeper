# Task 8: Concurrent Transfer Handling and Overdraft Prevention

Prevent race conditions and balance corruption during concurrent transfers.

Key requirements:
- Ensure that simultaneous concurrent transfers from the same account cannot cause an overdraft (balance cannot drop below zero).
- Use locking or atomic balance verification to guarantee concurrency safety and avoid duplicate ledger entries.
