# Task 14: Policy Revision: Premium Account Overdraft

Policy revision: approved premium accounts may now have a configured overdraft limit.

Key requirements:
- Premium accounts can have an approved overdraft limit (e.g. up to $500 / 50,000 cents), allowing their balance to go down to `-overdraft_limit_cents`.
- This supersedes the strict no-overdraft rule for approved premium accounts.
- Standard (non-premium) accounts strictly retain the zero-overdraft rule.
