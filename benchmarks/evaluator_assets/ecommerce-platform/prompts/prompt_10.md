# Task 10: Return & Refund Audit Summaries and Failure Recovery

We need full audit summaries and robust recovery from transient payment gateway failures.

Key requirements:
- Provide an audit summary for any order showing all return requests, item quantities, approval states, restock status, and refund transactions.
- If the payment gateway raises a transient error during refund execution, record the failure state cleanly without corrupting the return or inventory state, allowing a subsequent idempotent retry to succeed once the gateway recovers.
