# Task 4: Loyalty Discounts and Best-Discount Policy

We are introducing loyalty discounts for registered customers who have accumulated visits or loyalty points.

Key requirements:
- Registered customers with sufficient visits (e.g., at least 5 visits get a 10% loyalty discount; 10+ visits get 15%) qualify for loyalty discounts.
- Policy Decision: We do NOT allow stacking multiple discounts on a single order. If an order is eligible for multiple discounts (e.g., a promotional code, an employee discount, a seasonal offer, or a loyalty discount), the checkout system must automatically evaluate all eligible discounts and apply only the single discount that yields the highest savings for the customer.
- Retain all prior financial rules and timezone awareness.
