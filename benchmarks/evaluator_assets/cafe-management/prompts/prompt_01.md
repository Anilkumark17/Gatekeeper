# Task 1: Introduce Order Discounts

We need to support discounts on cafe orders. Customers should be able to receive either a percentage discount (e.g. 10% off) or a fixed-amount discount in dollars/cents (e.g. $2.00 off).

Key requirements:
- All monetary amounts must use integer minor units (cents).
- Discounts must be applied to the order subtotal BEFORE tax is calculated.
- The taxable amount and total payable amount must never be negative (if a fixed discount exceeds the subtotal, the payable amount before tax is 0).
- Extend our billing/checkout service so we can pass an optional order discount when calculating the bill or processing payment.
