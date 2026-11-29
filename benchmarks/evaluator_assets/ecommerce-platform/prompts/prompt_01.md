# Task 1: Introduce Item-Level Return Requests

We need to allow customers to request returns for specific items from their orders.

Key requirements:
- Return requests must be created at the item level.
- Returns are only permitted if the order has been delivered (`status == 'DELIVERED'`). Reject requests for unfulfilled or undelivered orders.
- A configurable return window policy applies: requests must be submitted within 30 days of the order's `delivered_at` timestamp. Requests after 30 days must be rejected as ineligible.
