# Task 2: Allow Partial-Quantity Returns

Customers should be able to return a partial quantity of items purchased on a line item (for example, if they bought 3 shirts, they might return only 1).

Key requirements:
- The return request must accept a return quantity for the item.
- The requested return quantity cannot exceed the remaining eligible quantity: `requested_quantity <= purchased_quantity - prior_returns_for_item`.
- Attempting to return more items than purchased or remaining must be rejected.
