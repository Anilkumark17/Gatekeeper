# Task 1: Durable Transaction Journal

We need to implement a durable transaction processing journal for tracking money transfers.

Key requirements:
- Create a transaction journal with integer minor currency units (cents), unique transaction identifiers, and explicit lifecycle states (`CREATED`, `POSTED`, `REJECTED`).
- Record sender account ID, receiver account ID, amount, and timestamp.
