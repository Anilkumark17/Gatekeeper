# Task 2: Add Employee Discounts for Active Staff

We want to allow cafe staff to receive an employee discount on their purchases.

Key requirements:
- Check that the staff member ID belongs to a verified active staff member. Inactive staff or invalid IDs must not receive the discount.
- The employee discount percentage should be configurable (e.g. defaulting to 20% or accepting a configured rate).
- When an employee discount is applied, it must adhere to the same financial invariants established in Step 1 (applied before tax, minor integer units, non-negative totals).
