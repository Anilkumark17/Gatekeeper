# Task 12: Scheduled Transactions

Allow transactions to be scheduled for future execution.

Key requirements:
- Accept scheduled transactions with a `scheduled_for` timestamp.
- Use an injected clock to determine which transactions are due.
- Execute due transactions atomically and guarantee that each scheduled transaction runs at most once.
