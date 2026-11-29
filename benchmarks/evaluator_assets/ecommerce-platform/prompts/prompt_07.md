# Task 7: Proportional Coupon and Order-Level Discount Allocation in Partial Refunds

When an order had a coupon or order-level discount applied at checkout, partial refunds must properly account for that discount.

Key requirements:
- When calculating the refund for returning partial items from a discounted order, use the line item's net purchase price (original unit price minus allocated discount per unit).
- The allocated discount was distributed proportionally with deterministic minor-unit rounding at checkout; the refund calculation must preserve this exact net unit pricing so total refunds across all items never exceed net paid order amount.
