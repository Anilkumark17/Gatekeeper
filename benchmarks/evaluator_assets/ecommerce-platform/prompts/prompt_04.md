# Task 4: Issue Refunds Against Original Payment

When a return is approved, we need to issue a refund against the original payment.

Key requirements:
- The refund amount must be calculated using the original purchase net unit price of the returned item(s).
- Prevent over-refunds: the cumulative refunded amount for any order must never exceed the total amount paid on the order.
- Record the refund against the payment gateway integration.
