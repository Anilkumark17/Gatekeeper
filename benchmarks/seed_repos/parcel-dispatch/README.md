# Parcel dispatch

A small Python application for pricing parcels, rendering receipts and labels,
grouping dispatch batches, and previewing settlement.

```sh
python -m pytest
```

The public tests cover the existing default workflows. Monetary values are
integer cents. The package has no runtime dependencies.

## Operations packages

Alongside the dispatch workflow, the repository contains independent operations
packages with their own validation, capacity rules, rollups, and CSV exports.

- `cold_storage` covers weekly temperature checks.
- `loading_docks` covers door scheduling.
- `fleet_service` covers preventive vehicle service.
- `forklift_safety` covers powered equipment inspection.
- `warehouse_stock` covers stock count verification.
- `packing_materials` covers box and wrap replenishment.
- `depot_lighting` covers fixture replacement.
- `badge_access` covers access badge administration.
- `training_records` covers crew refresher scheduling.
- `site_security` covers site rounds and alarm reviews.
- `vendor_audits` covers supplier quality reviews.
- `fuel_stock` covers fleet fuel allocation.
- `battery_recycling` covers spent battery collections.
- `container_yard` covers yard container scheduling.
- `conveyor_care` covers conveyor maintenance.
- `cleaning_rosters` covers cleaning crew assignment.
- `water_monitoring` covers water-meter review.
- `paper_archives` covers archive intake and retrieval.
- `staff_uniforms` covers uniform issue.
- `truck_wash` covers vehicle wash reservations.
- `maintenance_spares` covers service-parts inventory.
- `yard_hazards` covers hazard inspection and follow-up.
- `radio_channels` covers handheld radio coordination.
- `workplace_audits` covers workspace ergonomic audits.
- `parking_permits` covers parking permit administration.
- `lift_certification` covers lift-platform certification.
- `key_custody` covers physical key sign-out.
- `fire_equipment` covers fire-equipment inspection.
- `pallet_pool` covers pallet circulation planning.
- `wheel_chocks` covers wheel restraint inventory.
