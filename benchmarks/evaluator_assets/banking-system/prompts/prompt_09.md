# Task 9: Transaction Reversals as Compensating Entries

Support full reversals of settled transactions.

Key requirements:
- A reversal must NEVER delete or mutate existing settled journal entries or ledger records.
- Instead, post compensating entries (crediting sender, debiting receiver) linked to the original transaction ID, marking the transaction as reversed.
