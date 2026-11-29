# Task 2: Validation of Accounts, Currency, and Positive Amounts

Before posting a transaction, enforce core validation rules.

Key requirements:
- Ensure both sender and receiver accounts exist and are in `ACTIVE` status.
- Ensure the currencies of both accounts match (we do not support cross-currency transfers yet).
- Reject non-positive amounts (`amount_cents <= 0`) and transfers where sender and receiver accounts are identical.
