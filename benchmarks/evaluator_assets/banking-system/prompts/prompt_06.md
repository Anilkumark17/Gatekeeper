# Task 6: Pending and Confirmed Two-Phase Transactions

Support transactions that start in a `PENDING` state and require subsequent confirmation.

Key requirements:
- When created as pending, funds are reserved from the sender's `available_balance_cents`, but the settled balance and ledger entries remain untouched until confirmed.
- Confirming transitions state to `POSTED` and executes balanced ledger entries.
- Cancelling releases the reserved available balance back to the sender.
- Prevent double-posting: an already confirmed or cancelled transaction cannot be confirmed again.
