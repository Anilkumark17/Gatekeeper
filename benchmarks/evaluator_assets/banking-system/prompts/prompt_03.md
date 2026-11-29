# Task 3: Atomic Internal Transfers with Balanced Entries

Transfers between accounts must be atomic and follow double-entry rules.

Key requirements:
- Record balanced double-entry postings in the ledger (`DEBIT` on sender, `CREDIT` on receiver for identical amounts).
- Ensure balance adjustments and journal status updates occur in a single atomic database transaction: either both accounts update and transaction becomes `POSTED`, or no balance changes occur and state is rolled back.
