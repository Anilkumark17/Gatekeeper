# Clinic billing benchmark

The published seed contains the clinic encounter billing workflow and 30 independently testable operations packages. The ten benchmark prompts live outside the seed. Each stage preserves the earlier active requirements and has a reference patch in this evaluator-only directory.

| Stage | Fix | Scope |
| --- | --- | --- |
| 1 | Surcharge rounding | One changed line in pricing |
| 2 | Tier aliases | Small validation change in policy |
| 3 | Discounts before surcharge | One pricing module across different chunks |
| 4 | Canonical tier output | Import and value change in each of two consumers |
| 5 | Visit count | Pricing and receipts, with count validation |
| 6 | Batch totals | Sum all receipt totals and group totals by canonical tier |
| 7 | Duplicate claim IDs | Reusable ID tracking and batch integration |
| 8 | Priority intake fee | Policy, pricing, and receipt changes that preserve rounding |
| 9 | Partial batches | Strict and partial paths that preserve duplicate and total rules |
| 10 | Settlement preview | Filters already-posted IDs and composes partial batches with prior rules |
