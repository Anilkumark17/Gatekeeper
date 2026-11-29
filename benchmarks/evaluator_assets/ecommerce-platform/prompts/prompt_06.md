# Task 6: Inventory Restocking Upon Physical Receipt

Returned goods should be restocked into inventory, but ONLY after the physical goods have arrived at the warehouse and been inspected.

Key requirements:
- Extend the return lifecycle with a `RECEIVED` state (`APPROVED -> RECEIVED`).
- Inventory stock for the product (`stock_on_hand`) must ONLY be incremented upon reaching the `RECEIVED` state. Approving or requesting a return must not touch inventory.
