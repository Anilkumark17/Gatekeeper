# Parcel dispatch benchmark

The published seed contains the small dispatch workflow and 30 independently testable operations packages. The ten benchmark prompts live outside the seed. Each stage preserves the earlier active requirements and has a reference patch in this evaluator-only directory.

| Stage | Fix | Scope |
| --- | --- | --- |
| 1 | Tax rounding | One changed line in pricing |
| 2 | Zone aliases | Small validation change in policy |
| 3 | Discounts before tax | One pricing module |
| 4 | Canonical zone output | Import and value change in each of three consumers |
| 5 | Quantity | Pricing and receipts, with compatibility and edge cases |
| 6 | Batch totals | Stable receipt order and totals by canonical zone |
| 7 | Duplicate dispatch IDs | Reusable ID tracking and batch integration |
| 8 | Insurance fees | Policy, pricing, and receipt changes that preserve rounding and tax |
| 9 | Partial batches | Strict and partial paths that preserve receipt, duplicate, and total rules |
| 10 | Settlement preview | Filters already-posted IDs and composes partial batches with prior rules |

Public regression tests cover default dispatch and unrelated operations behavior. Hidden assertions exercise current requirements and earlier contracts. The case mappings and semantic patterns in `measurement_labels.json` are available only to the evaluator. Context recall uses these patterns, while the graph production coverage denominator includes all Python source files.
