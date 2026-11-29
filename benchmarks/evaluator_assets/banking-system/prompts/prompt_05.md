# Task 5: Per-Account Daily Transfer Limits

We need to enforce daily transfer limits per account.

Key requirements:
- Configurable per-account daily limit (e.g. $5,000 / 500,000 cents per calendar day).
- Day boundaries must be evaluated using the bank's configured timezone (`America/New_York`).
- Failed or rejected transfers must NOT consume from the daily limit.
