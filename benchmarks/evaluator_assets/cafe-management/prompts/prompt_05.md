# Task 5: Itemized Receipts and Proportional Refund Allocation

Now that we have order-level discounts, we need accurate receipt generation and support for partial refunds.

Key requirements:
- Receipts must itemize each line item and show the applied discount amount and final tax.
- When a customer requests a partial refund for specific items from an order that received a discount, the original discount must be allocated proportionally across the order items based on their original subtotal share.
- Use deterministic integer rounding (largest remainder / round-half-up minor unit allocation) so that the sum of allocated discounts across items matches the total discount exactly, and a partial refund never over-refunds or under-refunds the customer.
