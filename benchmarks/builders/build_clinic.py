"""Builder script for the clinic-billing benchmark repository and evaluator assets."""

import json
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
SEED_DIR = BASE_DIR / "seed_repos" / "clinic-billing"
ASSETS_DIR = BASE_DIR / "evaluator_assets" / "clinic-billing"

DISTRACTOR_DEPTS = [
    ("biohazard_waste", "sterilization autoclave", "loads", 70, 50, "autoclave temp"),
    ("blood_bank", "refrigeration monitoring", "units", 120, 95, "cold chain integrity"),
    ("pharmacy_vault", "scheduled narcotics inventory", "vials", 200, 160, "vault audit"),
    ("radiation_safety", "lead apron inspection", "badges", 80, 60, "dosimeter levels"),
    ("ambulance_bay", "emergency bay turnaround", "transports", 40, 30, "bay clearance"),
    ("scrubs_laundry", "clean linen dispatch", "bundles", 300, 240, "linen hygiene"),
    ("pathology_courier", "specimen transit bags", "coolers", 90, 70, "transit temperature"),
    ("oxygen_manifold", "cylinder pressure checks", "tanks", 150, 120, "manifold pressure"),
    ("iv_pump_depot", "infusion pump calibration", "pumps", 110, 85, "calibration cert"),
    ("sharps_disposal", "puncture-proof bin swaps", "receptacles", 180, 140, "fill level"),
    ("janitorial_sanitation", "terminal cleaning audits", "rooms", 65, 50, "uv sanitation"),
    ("vaccine_storage", "freezer stability logs", "vials", 500, 400, "temp alarms"),
    ("cardiology_ecg", "holter monitor maintenance", "devices", 45, 35, "electrode integrity"),
    ("ultrasound_fleet", "transducer disinfection", "probes", 55, 42, "acoustic gel level"),
    ("wheelchair_pool", "mobility transport servicing", "chairs", 75, 60, "brake inspection"),
    ("defibrillator_checks", "aed shock battery tests", "units", 35, 28, "pad expiry"),
    ("medical_gas_lines", "nitrous oxide valve checks", "valves", 95, 75, "line pressure"),
    ("dialysis_filters", "reverse osmosis water tests", "filters", 85, 68, "conductivity index"),
    ("surgical_trays", "orthopedic tray assembly", "sets", 130, 105, "indicator strip"),
    ("staff_dosimeters", "radiology badge returns", "badges", 140, 110, "exposure rate"),
    ("nurse_call_bells", "headwall unit response", "stations", 160, 130, "signal ping"),
    ("isolation_rooms", "negative pressure differential", "suites", 25, 20, "pascal reading"),
    ("ventilator_reserves", "icu ventilator cycles", "units", 40, 32, "flow sensor check"),
    ("patient_transfers", "gurney fleet alignment", "gurneys", 60, 48, "caster lubricity"),
    ("mri_chillers", "helium boil-off telemetry", "chillers", 20, 16, "cryogen pressure"),
    ("specimen_freezers", "ultra-low specimen storage", "freezers", 30, 24, "temp logging"),
    ("hazardous_chemicals", "formalin neutralizing bins", "liters", 100, 80, "neutralizer ph"),
    ("crash_cart_audits", "resuscitation supply seals", "carts", 50, 40, "seal integrity"),
    ("water_filtration", "legionella filter flushes", "outlets", 220, 175, "chlorine residual"),
    ("personal_protective", "n95 respirator fit tests", "masks", 400, 320, "particulate filter"),
]


def write_file(path: Path, content: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(content.strip() + "\n")


def build_seed():
    # pyproject.toml
    write_file(
        SEED_DIR / "pyproject.toml",
        """[project]
name = "clinic-billing"
version = "0.1.0"
requires-python = ">=3.10"

[tool.pytest.ini_options]
pythonpath = ["src"]
testpaths = ["tests"]
""",
    )

    # README.md
    write_file(
        SEED_DIR / "README.md",
        """# Clinic Billing Core

Synthetic clinic billing and healthcare encounter processing service.

## Running Tests
```bash
pytest
```
""",
    )

    # src/clinic_billing/__init__.py
    write_file(
        SEED_DIR / "src/clinic_billing/__init__.py",
        '"""Clinic billing, encounter processing, and settlement services."""',
    )

    # src/clinic_billing/policy.py
    write_file(
        SEED_DIR / "src/clinic_billing/policy.py",
        """TIER_FEES = {"STANDARD": 150, "SPECIALIST_URGENT": 400}


def normalize_tier(raw):
    return raw.upper()


def tier_fee(raw):
    return TIER_FEES[normalize_tier(raw)]
""",
    )

    # src/clinic_billing/pricing.py
    write_file(
        SEED_DIR / "src/clinic_billing/pricing.py",
        """from .policy import tier_fee


def surcharge_cents(taxable_cents):
    return (taxable_cents + 9) // 10


def quote(unit_cents, tier, discount_cents=0):
    subtotal = unit_cents
    surcharge = surcharge_cents(subtotal)
    fee = tier_fee(tier)
    return {
        "subtotal_cents": subtotal,
        "taxable_cents": subtotal,
        "surcharge_cents": surcharge,
        "fee_cents": fee,
        "total_cents": subtotal + surcharge + fee - discount_cents,
    }
""",
    )

    # src/clinic_billing/receipt.py
    write_file(
        SEED_DIR / "src/clinic_billing/receipt.py",
        """from .pricing import quote


def render_receipt(claim):
    totals = quote(claim["unit_cents"], claim["tier"], claim.get("discount_cents", 0))
    return {"claim_id": claim["id"], "tier": claim["tier"], **totals}
""",
    )

    # src/clinic_billing/labels.py
    write_file(
        SEED_DIR / "src/clinic_billing/labels.py",
        """def print_label(claim):
    return f"CLAIM {claim['id']} [{claim['tier']}]"
""",
    )

    # src/clinic_billing/routes.py
    write_file(
        SEED_DIR / "src/clinic_billing/routes.py",
        """def route_code(tier):
    return f"dept/{tier}"
""",
    )

    # src/clinic_billing/encounters.py
    write_file(
        SEED_DIR / "src/clinic_billing/encounters.py",
        """from .receipt import render_receipt


def quote_claim(claim):
    return render_receipt(claim)


def batch_claims(claims):
    receipts = [quote_claim(claim) for claim in claims]
    last_total = receipts[-1]["total_cents"] if receipts else 0
    return {"receipts": receipts, "total_cents": last_total}
""",
    )

    # src/clinic_billing/settlement.py
    write_file(
        SEED_DIR / "src/clinic_billing/settlement.py",
        """from .encounters import batch_claims


def settle_claims(claims, posted_ids=()):
    batch = batch_claims(claims)
    return {
        "accepted_ids": [receipt["claim_id"] for receipt in batch["receipts"]],
        "posted_total_cents": batch["total_cents"],
    }
""",
    )

    # operations_core
    write_file(
        SEED_DIR / "src/clinic_billing/operations_core/__init__.py",
        '"""Shared capacity limits and operational activity primitives."""',
    )

    write_file(
        SEED_DIR / "src/clinic_billing/operations_core/limits.py",
        """from dataclasses import dataclass


@dataclass(frozen=True)
class CapacityPolicy:
    label: str
    unit: str
    maximum: int
    warning: int

    def __post_init__(self):
        if not 0 <= self.warning <= self.maximum:
            raise ValueError("warning must be within capacity")

    def classify(self, amount):
        if amount > self.maximum:
            return "over_capacity"
        if amount >= self.warning:
            return "near_capacity"
        return "available"
""",
    )

    write_file(
        SEED_DIR / "src/clinic_billing/operations_core/events.py",
        """from dataclasses import dataclass


@dataclass(frozen=True)
class Activity:
    event_id: str
    location: str
    units: int

    def __post_init__(self):
        if not self.event_id.strip() or not self.location.strip():
            raise ValueError("event and location are required")
        if type(self.units) is not int or self.units < 0:
            raise ValueError("units must be a non-negative integer")
""",
    )

    # 30 distractor packages
    for pkg, label, unit, maximum, warning, metric in DISTRACTOR_DEPTS:
        pdir = SEED_DIR / "src/clinic_billing" / pkg
        write_file(pdir / "__init__.py", f'"""{label.capitalize()} operational tracking."""')
        write_file(
            pdir / "policy.py",
            f"""from ..operations_core.limits import CapacityPolicy


CAPACITY = CapacityPolicy(
    label='{label}',
    unit='{unit}',
    maximum={maximum},
    warning={warning},
)
REPORT_METRIC = '{metric}'
""",
        )
        write_file(
            pdir / "capacity.py",
            """from .policy import CAPACITY


def remaining_capacity(amount):
    return max(CAPACITY.maximum - amount, 0)


def capacity_state(amount):
    return CAPACITY.classify(amount)
""",
        )
        write_file(
            pdir / "records.py",
            f"""\"\"\"Validate and record {unit} for {label}.\"\"\"

from ..operations_core.events import Activity


def capture(entries):
    events = []
    seen = set()
    for entry in entries:
        activity = Activity(entry["event_id"], entry["location"], entry["units"])
        if activity.event_id in seen:
            raise ValueError(f"Duplicate event {{activity.event_id}}")
        seen.add(activity.event_id)
        events.append(activity)
    return events
""",
        )
        write_file(
            pdir / "rollup.py",
            """from .capacity import capacity_state, remaining_capacity


def summarize_locations(events):
    totals = {}
    for event in events:
        totals[event.location] = totals.get(event.location, 0) + event.units
    return {
        location: {
            "units": units,
            "state": capacity_state(units),
            "remaining": remaining_capacity(units),
        }
        for location, units in sorted(totals.items())
    }
""",
        )
        write_file(
            pdir / "service.py",
            """from .policy import CAPACITY
from .records import capture
from .rollup import summarize_locations


def plan(entries):
    locations = summarize_locations(capture(entries))
    return {
        "activity": CAPACITY.label,
        "unit": CAPACITY.unit,
        "locations": locations,
    }
""",
        )
        write_file(
            pdir / "reporting.py",
            """import csv
from io import StringIO

from .policy import REPORT_METRIC
from .service import plan


def export_csv(entries):
    output = StringIO(newline="")
    writer = csv.writer(output, lineterminator="\\n")
    writer.writerow(["location", "indicator", "units", "state", "remaining"])
    for location, row in plan(entries)["locations"].items():
        writer.writerow([location, REPORT_METRIC, row["units"], row["state"], row["remaining"]])
    return output.getvalue()
""",
        )

    # tests
    write_file(
        SEED_DIR / "tests/test_public.py",
        """from clinic_billing.encounters import quote_claim
from clinic_billing.labels import print_label
from clinic_billing.routes import route_code


def test_default_quote():
    claim = {"id": "CLM-001", "tier": "STANDARD", "unit_cents": 1000}
    assert quote_claim(claim)["total_cents"] == 1250


def test_existing_print_and_route_formats():
    assert print_label({"id": "CLM-001", "tier": "STANDARD"}) == "CLAIM CLM-001 [STANDARD]"
    assert route_code("STANDARD") == "dept/STANDARD"
""",
    )

    write_file(
        SEED_DIR / "tests/test_operations.py",
        """import csv
from importlib import import_module
from io import StringIO

import pytest


@pytest.mark.parametrize("department", [
    "biohazard_waste", "blood_bank", "pharmacy_vault", "radiation_safety",
    "ambulance_bay", "scrubs_laundry", "pathology_courier", "oxygen_manifold",
])
def test_operations_reports_capacity(department):
    prefix = f"clinic_billing.{department}"
    policy = import_module(f"{prefix}.policy").CAPACITY
    render = import_module(f"{prefix}.reporting").export_csv
    report = list(csv.DictReader(StringIO(render([
        {"event_id": "1", "location": "wing_a", "units": policy.warning},
        {"event_id": "2", "location": "wing_b", "units": policy.maximum + 1},
    ]))))
    assert [row["state"] for row in report] == ["near_capacity", "over_capacity"]
    assert int(report[0]["remaining"]) == policy.maximum - policy.warning
    assert report[1]["remaining"] == "0"
""",
    )


def build_assets():
    # DESIGN.md
    write_file(
        ASSETS_DIR / "DESIGN.md",
        """# Clinic billing benchmark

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
""",
    )

    # Prompts
    prompts = {
        "prompt_01.md": "In `pricing.surcharge_cents`, 10% surcharge is currently rounded up using `(taxable_cents + 9) // 10`. Fix that line so surcharge always rounds down to a whole cent using integer division (`taxable_cents // 10`). Keep the function signature.",
        "prompt_02.md": "Fix `policy.normalize_tier`. Trim whitespace, ignore case, and treat runs of whitespace or hyphens as a single underscore so specialist urgent aliases map to `SPECIALIST_URGENT`. Existing canonical names still work. Raise `ValueError` with `f'Unknown tier: {raw}'` for unknown tiers.",
        "prompt_03.md": "Fix `pricing.quote`. The discount reduces the billable subtotal before surcharge. Clamp the discounted taxable subtotal to zero (`max(subtotal - discount_cents, 0)`). Calculate surcharge on this taxable subtotal, and add the tier fee after surcharge (`total = taxable + surcharge + fee`). If `discount_cents < 0`, raise `ValueError('discount cannot be negative')`. Return `taxable_cents`, `surcharge_cents`, and `total_cents` reflecting this.",
        "prompt_04.md": "Printed labels and receipts currently echo raw tier input. Make each output use the canonical tier from `policy.normalize_tier`. Keep existing string formats and receipt fields. The affected functions are `labels.print_label` and `receipt.render_receipt`.",
        "prompt_05.md": "Receipts ignore optional claim `count`. Pass `count` from `receipt.render_receipt` to `pricing.quote` as keyword argument with default 1. Multiply unit price by count (`subtotal = unit_cents * count`) and apply discount once. Reject non-positive integers and non-integers (including booleans) by raising `ValueError('count must be a positive integer')`. Include `count` in the rendered receipt dictionary.",
        "prompt_06.md": "Fix `encounters.batch_claims` so it sums all receipt totals as `total_cents`, adds a `totals_by_tier` mapping keyed by receipt canonical tier with total cents per tier, and preserves input receipt order. An empty batch has a zero total and empty mapping.",
        "prompt_07.md": "Batch submissions can contain repeated claim IDs. In `encounters.batch_claims`, keep only the first encounter for each ID. Return `duplicate_ids` listing each repeated ID once, in order of first repetition. Excluded encounters contribute no receipt or totals. Separate the deduplication logic into `tracking.py` with function `unique_claims(claims)` returning `(unique_claims, duplicate_ids)`.",
        "prompt_08.md": "Add optional priority intake fee to claims. In `policy.py`, add `priority_fee(subtotal_cents, priority=False)` returning `0` if false, or `max(50, (subtotal_cents * 5 + 99) // 100)` if true. Pass `priority` through `receipt.render_receipt` and `pricing.quote(..., priority=False)`. Priority fee is added after surcharge (`total = taxable + surcharge + fee + priority`). Return `priority_cents` in the quote and receipt.",
        "prompt_09.md": "An invalid claim currently stops the whole batch. Add keyword-only `allow_partial=False` to `encounters.batch_claims`. In partial mode (`allow_partial=True`), skip unquotable claims, collect their IDs in `errors`, and continue in input order. Catch `(ValueError, KeyError, TypeError)` from quoting only. Keep strict behavior by default and preserve duplicate rules, receipts, and totals. Return an empty `errors` list when there are no errors.",
        "prompt_10.md": "Fix `settlement.settle_claims` to exclude IDs already in `posted_ids` before batch processing. Return each excluded ID once in input order as `skipped_ids`. Add `partition_posted(claims, posted_ids)` to `tracking.py`. Run partial batch processing on pending claims and expose `accepted_ids`, `posted_total_cents`, `posted_by_tier`, `skipped_ids`, `duplicate_ids`, and `errors`. Handle empty input and count only newly accepted claims.",
    }
    for fname, content in prompts.items():
        write_file(ASSETS_DIR / "prompts" / fname, content)

    # Reference solution patches
    # Stage 01
    write_file(
        ASSETS_DIR / "reference_solutions/stage_01.patch",
        """diff --git a/src/clinic_billing/pricing.py b/src/clinic_billing/pricing.py
index c6ea9e4..d1410c9 100644
--- a/src/clinic_billing/pricing.py
+++ b/src/clinic_billing/pricing.py
@@ -2,7 +2,7 @@ from .policy import tier_fee
\x20
\x20
 def surcharge_cents(taxable_cents):
-    return (taxable_cents + 9) // 10
+    return taxable_cents // 10
\x20
\x20
 def quote(unit_cents, tier, discount_cents=0):
""",
    )

    # Stage 02
    write_file(
        ASSETS_DIR / "reference_solutions/stage_02.patch",
        """diff --git a/src/clinic_billing/policy.py b/src/clinic_billing/policy.py
index 996c392..7105f5f 100644
--- a/src/clinic_billing/policy.py
+++ b/src/clinic_billing/policy.py
@@ -2,7 +2,11 @@ TIER_FEES = {"STANDARD": 150, "SPECIALIST_URGENT": 400}
\x20
\x20
 def normalize_tier(raw):
-    return raw.upper()
+    words = raw.replace("-", " ").split()
+    tier = "_".join(words).upper()
+    if tier not in TIER_FEES:
+        raise ValueError(f"Unknown tier: {raw}")
+    return tier
\x20
\x20
 def tier_fee(raw):
""",
    )

    # Stage 03
    write_file(
        ASSETS_DIR / "reference_solutions/stage_03.patch",
        """diff --git a/src/clinic_billing/pricing.py b/src/clinic_billing/pricing.py
index d1410c9..4ccba1e 100644
--- a/src/clinic_billing/pricing.py
+++ b/src/clinic_billing/pricing.py
@@ -6,13 +6,17 @@ def surcharge_cents(taxable_cents):
\x20
\x20
 def quote(unit_cents, tier, discount_cents=0):
+    if discount_cents < 0:
+        raise ValueError("discount cannot be negative")
     subtotal = unit_cents
-    surcharge = surcharge_cents(subtotal)
+    taxable = max(subtotal - discount_cents, 0)
+    surcharge = surcharge_cents(taxable)
     fee = tier_fee(tier)
+    total = taxable + surcharge + fee
     return {
         "subtotal_cents": subtotal,
-        "taxable_cents": subtotal,
+        "taxable_cents": taxable,
         "surcharge_cents": surcharge,
         "fee_cents": fee,
-        "total_cents": subtotal + surcharge + fee - discount_cents,
+        "total_cents": total,
     }
""",
    )

    # Stage 04
    write_file(
        ASSETS_DIR / "reference_solutions/stage_04.patch",
        """diff --git a/src/clinic_billing/labels.py b/src/clinic_billing/labels.py
index 3bef086..c08f4b0 100644
--- a/src/clinic_billing/labels.py
+++ b/src/clinic_billing/labels.py
@@ -1,2 +1,5 @@
+from .policy import normalize_tier
+
+
 def print_label(claim):
-    return f"CLAIM {claim['id']} [{claim['tier']}]"
+    return f"CLAIM {claim['id']} [{normalize_tier(claim['tier'])}]"
diff --git a/src/clinic_billing/receipt.py b/src/clinic_billing/receipt.py
index 90418ba..69af05d 100644
--- a/src/clinic_billing/receipt.py
+++ b/src/clinic_billing/receipt.py
@@ -1,6 +1,7 @@
+from .policy import normalize_tier
 from .pricing import quote
\x20
\x20
 def render_receipt(claim):
     totals = quote(claim["unit_cents"], claim["tier"], claim.get("discount_cents", 0))
-    return {"claim_id": claim["id"], "tier": claim["tier"], **totals}
+    return {"claim_id": claim["id"], "tier": normalize_tier(claim["tier"]), **totals}
""",
    )

    # Stage 05
    write_file(
        ASSETS_DIR / "reference_solutions/stage_05.patch",
        """diff --git a/src/clinic_billing/pricing.py b/src/clinic_billing/pricing.py
index 4ccba1e..6957274 100644
--- a/src/clinic_billing/pricing.py
+++ b/src/clinic_billing/pricing.py
@@ -5,10 +5,12 @@ def surcharge_cents(taxable_cents):
     return taxable_cents // 10
\x20
\x20
-def quote(unit_cents, tier, discount_cents=0):
+def quote(unit_cents, tier, discount_cents=0, *, count=1):
+    if type(count) is not int or count < 1:
+        raise ValueError("count must be a positive integer")
     if discount_cents < 0:
         raise ValueError("discount cannot be negative")
-    subtotal = unit_cents
+    subtotal = unit_cents * count
     taxable = max(subtotal - discount_cents, 0)
     surcharge = surcharge_cents(taxable)
     fee = tier_fee(tier)
diff --git a/src/clinic_billing/receipt.py b/src/clinic_billing/receipt.py
index 69af05d..b568e15 100644
--- a/src/clinic_billing/receipt.py
+++ b/src/clinic_billing/receipt.py
@@ -3,5 +3,10 @@ from .pricing import quote
\x20
\x20
 def render_receipt(claim):
-    totals = quote(claim["unit_cents"], claim["tier"], claim.get("discount_cents", 0))
-    return {"claim_id": claim["id"], "tier": normalize_tier(claim["tier"]), **totals}
+    totals = quote(
+        claim["unit_cents"],
+        claim["tier"],
+        claim.get("discount_cents", 0),
+        count=claim.get("count", 1),
+    )
+    return {"claim_id": claim["id"], "tier": normalize_tier(claim["tier"]), "count": claim.get("count", 1), **totals}
""",
    )

    # Stage 06
    write_file(
        ASSETS_DIR / "reference_solutions/stage_06.patch",
        """diff --git a/src/clinic_billing/encounters.py b/src/clinic_billing/encounters.py
index ae98436..b6f2486 100644
--- a/src/clinic_billing/encounters.py
+++ b/src/clinic_billing/encounters.py
@@ -7,5 +7,14 @@ def quote_claim(claim):
\x20
 def batch_claims(claims):
     receipts = [quote_claim(claim) for claim in claims]
-    last_total = receipts[-1]["total_cents"] if receipts else 0
-    return {"receipts": receipts, "total_cents": last_total}
+    total = 0
+    totals_by_tier = {}
+    for receipt in receipts:
+        total += receipt["total_cents"]
+        tier = receipt["tier"]
+        totals_by_tier[tier] = totals_by_tier.get(tier, 0) + receipt["total_cents"]
+    return {
+        "receipts": receipts,
+        "total_cents": total,
+        "totals_by_tier": totals_by_tier,
+    }
""",
    )

    # Stage 07
    write_file(
        ASSETS_DIR / "reference_solutions/stage_07.patch",
        """diff --git a/src/clinic_billing/encounters.py b/src/clinic_billing/encounters.py
index b6f2486..bf7a3df 100644
--- a/src/clinic_billing/encounters.py
+++ b/src/clinic_billing/encounters.py
@@ -1,4 +1,5 @@
 from .receipt import render_receipt
+from .tracking import unique_claims
\x20
\x20
 def quote_claim(claim):
@@ -6,7 +7,8 @@ def quote_claim(claim):
\x20
\x20
 def batch_claims(claims):
-    receipts = [quote_claim(claim) for claim in claims]
+    unique, duplicate_ids = unique_claims(claims)
+    receipts = [quote_claim(claim) for claim in unique]
     total = 0
     totals_by_tier = {}
     for receipt in receipts:
@@ -17,4 +19,5 @@ def batch_claims(claims):
         "receipts": receipts,
         "total_cents": total,
         "totals_by_tier": totals_by_tier,
+        "duplicate_ids": duplicate_ids,
     }
diff --git a/src/clinic_billing/tracking.py b/src/clinic_billing/tracking.py
new file mode 100644
index 0000000..29121b8
--- /dev/null
+++ b/src/clinic_billing/tracking.py
@@ -0,0 +1,13 @@
+def unique_claims(claims):
+    seen = set()
+    unique = []
+    duplicate_ids = []
+    for claim in claims:
+        claim_id = claim["id"]
+        if claim_id in seen:
+            if claim_id not in duplicate_ids:
+                duplicate_ids.append(claim_id)
+        else:
+            seen.add(claim_id)
+            unique.append(claim)
+    return unique, duplicate_ids
""",
    )

    # Stage 08
    write_file(
        ASSETS_DIR / "reference_solutions/stage_08.patch",
        """diff --git a/src/clinic_billing/policy.py b/src/clinic_billing/policy.py
index 7105f5f..e28acf6 100644
--- a/src/clinic_billing/policy.py
+++ b/src/clinic_billing/policy.py
@@ -11,3 +11,9 @@ def normalize_tier(raw):
\x20
 def tier_fee(raw):
     return TIER_FEES[normalize_tier(raw)]
+
+
+def priority_fee(subtotal_cents, priority=False):
+    if not priority:
+        return 0
+    return max(50, (subtotal_cents * 5 + 99) // 100)
diff --git a/src/clinic_billing/pricing.py b/src/clinic_billing/pricing.py
index 6957274..71f8fcf 100644
--- a/src/clinic_billing/pricing.py
+++ b/src/clinic_billing/pricing.py
@@ -1,11 +1,11 @@
-from .policy import tier_fee
+from .policy import priority_fee, tier_fee
\x20
\x20
 def surcharge_cents(taxable_cents):
     return taxable_cents // 10
\x20
\x20
-def quote(unit_cents, tier, discount_cents=0, *, count=1):
+def quote(unit_cents, tier, discount_cents=0, *, count=1, priority=False):
     if type(count) is not int or count < 1:
         raise ValueError("count must be a positive integer")
     if discount_cents < 0:
@@ -14,11 +14,13 @@ def quote(unit_cents, tier, discount_cents=0, *, count=1):
     taxable = max(subtotal - discount_cents, 0)
     surcharge = surcharge_cents(taxable)
     fee = tier_fee(tier)
-    total = taxable + surcharge + fee
+    priority_amt = priority_fee(subtotal, priority)
+    total = taxable + surcharge + fee + priority_amt
     return {
         "subtotal_cents": subtotal,
         "taxable_cents": taxable,
         "surcharge_cents": surcharge,
         "fee_cents": fee,
+        "priority_cents": priority_amt,
         "total_cents": total,
     }
diff --git a/src/clinic_billing/receipt.py b/src/clinic_billing/receipt.py
index b568e15..64eadb1 100644
--- a/src/clinic_billing/receipt.py
+++ b/src/clinic_billing/receipt.py
@@ -8,5 +8,6 @@ def render_receipt(claim):
         claim["tier"],
         claim.get("discount_cents", 0),
         count=claim.get("count", 1),
+        priority=claim.get("priority", False),
     )
     return {"claim_id": claim["id"], "tier": normalize_tier(claim["tier"]), "count": claim.get("count", 1), **totals}
""",
    )

    # Stage 09
    write_file(
        ASSETS_DIR / "reference_solutions/stage_09.patch",
        """diff --git a/src/clinic_billing/encounters.py b/src/clinic_billing/encounters.py
index bf7a3df..3068a75 100644
--- a/src/clinic_billing/encounters.py
+++ b/src/clinic_billing/encounters.py
@@ -6,9 +6,17 @@ def quote_claim(claim):
     return render_receipt(claim)
\x20
\x20
-def batch_claims(claims):
+def batch_claims(claims, *, allow_partial=False):
     unique, duplicate_ids = unique_claims(claims)
-    receipts = [quote_claim(claim) for claim in unique]
+    receipts = []
+    errors = []
+    for claim in unique:
+        try:
+            receipts.append(quote_claim(claim))
+        except (ValueError, KeyError, TypeError):
+            if not allow_partial:
+                raise
+            errors.append(claim["id"])
     total = 0
     totals_by_tier = {}
     for receipt in receipts:
@@ -20,4 +28,5 @@ def batch_claims(claims):
         "total_cents": total,
         "totals_by_tier": totals_by_tier,
         "duplicate_ids": duplicate_ids,
+        "errors": errors,
     }
""",
    )

    # Stage 10
    write_file(
        ASSETS_DIR / "reference_solutions/stage_10.patch",
        """diff --git a/src/clinic_billing/settlement.py b/src/clinic_billing/settlement.py
index b51aca8..fa5578b 100644
--- a/src/clinic_billing/settlement.py
+++ b/src/clinic_billing/settlement.py
@@ -1,9 +1,15 @@
 from .encounters import batch_claims
+from .tracking import partition_posted
\x20
\x20
 def settle_claims(claims, posted_ids=()):
-    batch = batch_claims(claims)
+    pending, skipped_ids = partition_posted(claims, posted_ids)
+    batch = batch_claims(pending, allow_partial=True)
     return {
         "accepted_ids": [receipt["claim_id"] for receipt in batch["receipts"]],
         "posted_total_cents": batch["total_cents"],
+        "posted_by_tier": batch["totals_by_tier"],
+        "skipped_ids": skipped_ids,
+        "duplicate_ids": batch["duplicate_ids"],
+        "errors": batch["errors"],
     }
diff --git a/src/clinic_billing/tracking.py b/src/clinic_billing/tracking.py
index 29121b8..360708d 100644
--- a/src/clinic_billing/tracking.py
+++ b/src/clinic_billing/tracking.py
@@ -11,3 +11,18 @@ def unique_claims(claims):
             seen.add(claim_id)
             unique.append(claim)
     return unique, duplicate_ids
+
+
+def partition_posted(claims, posted_ids):
+    posted = set(posted_ids)
+    pending = []
+    skipped = []
+    skipped_seen = set()
+    for claim in claims:
+        claim_id = claim["id"]
+        if claim_id not in posted:
+            pending.append(claim)
+        elif claim_id not in skipped_seen:
+            skipped.append(claim_id)
+            skipped_seen.add(claim_id)
+    return pending, skipped
""",
    )

    # Hidden tests
    write_file(
        ASSETS_DIR / "hidden_tests/test_stage_01.py",
        """from clinic_billing.pricing import surcharge_cents


def test_surcharge_rounds_down():
    # 15 cents at 10%: old was (15+9)//10 = 2, new is 15//10 = 1
    assert surcharge_cents(15) == 1
    assert surcharge_cents(19) == 1
    assert surcharge_cents(20) == 2
""",
    )

    write_file(
        ASSETS_DIR / "hidden_tests/test_stage_02.py",
        """import pytest
from clinic_billing.policy import normalize_tier, tier_fee


def test_tier_alias_and_fee():
    assert normalize_tier("standard") == "STANDARD"
    assert normalize_tier("specialist-urgent") == "SPECIALIST_URGENT"
    assert normalize_tier("  specialist   urgent  ") == "SPECIALIST_URGENT"
    assert tier_fee("specialist-urgent") == 400


def test_unknown_tier_is_rejected():
    with pytest.raises(ValueError, match="Unknown tier"):
        normalize_tier("concierge")
""",
    )

    write_file(
        ASSETS_DIR / "hidden_tests/test_stage_03.py",
        """import pytest
from clinic_billing.pricing import quote


def test_discount_before_surcharge_and_fee_after():
    # unit: 1000, discount: 200 => taxable: 800, surcharge: 80, fee: 150 => total: 1030
    res = quote(1000, "STANDARD", discount_cents=200)
    assert res["taxable_cents"] == 800
    assert res["surcharge_cents"] == 80
    assert res["fee_cents"] == 150
    assert res["total_cents"] == 1030


def test_discount_cannot_be_negative():
    with pytest.raises(ValueError, match="discount cannot be negative"):
        quote(1000, "STANDARD", discount_cents=-50)


def test_discount_caps_at_zero_taxable():
    res = quote(500, "STANDARD", discount_cents=600)
    assert res["taxable_cents"] == 0
    assert res["surcharge_cents"] == 0
    assert res["total_cents"] == 150
""",
    )

    write_file(
        ASSETS_DIR / "hidden_tests/test_stage_04.py",
        """from clinic_billing.labels import print_label
from clinic_billing.receipt import render_receipt


def test_labels_use_canonical_tier():
    assert print_label({"id": "C-1", "tier": "specialist-urgent"}) == "CLAIM C-1 [SPECIALIST_URGENT]"


def test_receipt_uses_canonical_tier():
    receipt = render_receipt({"id": "C-2", "tier": "specialist urgent", "unit_cents": 1000})
    assert receipt["tier"] == "SPECIALIST_URGENT"
""",
    )

    write_file(
        ASSETS_DIR / "hidden_tests/test_stage_05.py",
        """import pytest
from clinic_billing.pricing import quote
from clinic_billing.receipt import render_receipt


def test_claim_count_multiplies_subtotal():
    # 500 * 3 = 1500, discount 100 => taxable 1400, surcharge 140, fee 150 => 1690
    receipt = render_receipt({
        "id": "C-3",
        "tier": "STANDARD",
        "unit_cents": 500,
        "discount_cents": 100,
        "count": 3,
    })
    assert receipt["count"] == 3
    assert receipt["subtotal_cents"] == 1500
    assert receipt["total_cents"] == 1690


@pytest.mark.parametrize("bad_count", [0, -2, 1.5, True, False, "2"])
def test_invalid_counts(bad_count):
    with pytest.raises(ValueError, match="count must be a positive integer"):
        quote(500, "STANDARD", count=bad_count)
""",
    )

    write_file(
        ASSETS_DIR / "hidden_tests/test_stage_06.py",
        """from clinic_billing.encounters import batch_claims


def test_batch_sums_all_receipts():
    claims = [
        {"id": "C-1", "tier": "STANDARD", "unit_cents": 1000},  # 1000 + 100 + 150 = 1250
        {"id": "C-2", "tier": "specialist-urgent", "unit_cents": 1000},  # 1000 + 100 + 400 = 1500
        {"id": "C-3", "tier": "STANDARD", "unit_cents": 2000},  # 2000 + 200 + 150 = 2350
    ]
    batch = batch_claims(claims)
    assert len(batch["receipts"]) == 3
    assert batch["total_cents"] == 1250 + 1500 + 2350
    assert batch["totals_by_tier"] == {
        "STANDARD": 1250 + 2350,
        "SPECIALIST_URGENT": 1500,
    }


def test_empty_batch():
    batch = batch_claims([])
    assert batch["receipts"] == []
    assert batch["total_cents"] == 0
    assert batch["totals_by_tier"] == {}
""",
    )

    write_file(
        ASSETS_DIR / "hidden_tests/test_stage_07.py",
        """from clinic_billing.encounters import batch_claims


def test_first_claim_wins_and_duplicates_reported():
    claims = [
        {"id": "C-1", "tier": "STANDARD", "unit_cents": 1000},
        {"id": "C-2", "tier": "STANDARD", "unit_cents": 2000},
        {"id": "C-1", "tier": "STANDARD", "unit_cents": 5000},  # duplicate
        {"id": "C-3", "tier": "STANDARD", "unit_cents": 3000},
        {"id": "C-2", "tier": "STANDARD", "unit_cents": 6000},  # duplicate
    ]
    batch = batch_claims(claims)
    assert [r["claim_id"] for r in batch["receipts"]] == ["C-1", "C-2", "C-3"]
    assert batch["duplicate_ids"] == ["C-1", "C-2"]
    # 1250 + 2350 + 3450 = 7050
    assert batch["total_cents"] == 7050
""",
    )

    write_file(
        ASSETS_DIR / "hidden_tests/test_stage_08.py",
        """from clinic_billing.receipt import render_receipt


def test_priority_fee_calculation():
    # unit: 2000, priority: max(50, (2000*5 + 99)//100) = 100
    # subtotal: 2000, surcharge: 200, fee: 150, priority: 100 => total: 2450
    receipt = render_receipt({
        "id": "C-1",
        "tier": "STANDARD",
        "unit_cents": 2000,
        "priority": True,
    })
    assert receipt["priority_cents"] == 100
    assert receipt["total_cents"] == 2450


def test_priority_fee_minimum_and_default():
    # unit: 500 => 500 * 5 = 2500 => (2500+99)//100 = 25 < 50 => minimum 50
    receipt_min = render_receipt({
        "id": "C-2",
        "tier": "STANDARD",
        "unit_cents": 500,
        "priority": True,
    })
    assert receipt_min["priority_cents"] == 50

    receipt_default = render_receipt({
        "id": "C-3",
        "tier": "STANDARD",
        "unit_cents": 500,
    })
    assert receipt_default["priority_cents"] == 0
""",
    )

    write_file(
        ASSETS_DIR / "hidden_tests/test_stage_09.py",
        """import pytest
from clinic_billing.encounters import batch_claims


def test_partial_batch_collects_errors_and_continues():
    claims = [
        {"id": "C-1", "tier": "STANDARD", "unit_cents": 1000},
        {"id": "C-ERR-1", "tier": "INVALID_TIER", "unit_cents": 1000},
        {"id": "C-2", "tier": "STANDARD", "unit_cents": 2000},
        {"id": "C-ERR-2", "tier": "STANDARD", "unit_cents": 1000, "count": -1},
    ]
    batch = batch_claims(claims, allow_partial=True)
    assert [r["claim_id"] for r in batch["receipts"]] == ["C-1", "C-2"]
    assert batch["errors"] == ["C-ERR-1", "C-ERR-2"]
    assert batch["total_cents"] == 1250 + 2350


def test_strict_batch_still_raises():
    claims = [
        {"id": "C-1", "tier": "STANDARD", "unit_cents": 1000},
        {"id": "C-ERR-1", "tier": "INVALID_TIER", "unit_cents": 1000},
    ]
    with pytest.raises(ValueError):
        batch_claims(claims, allow_partial=False)
""",
    )

    write_file(
        ASSETS_DIR / "hidden_tests/test_stage_10.py",
        """from clinic_billing.settlement import settle_claims


def test_settlement_filters_posted_and_settles():
    claims = [
        {"id": "C-POSTED", "tier": "STANDARD", "unit_cents": 1000},
        {"id": "C-1", "tier": "STANDARD", "unit_cents": 1000},
        {"id": "C-ERR", "tier": "INVALID_TIER", "unit_cents": 1000},
        {"id": "C-POSTED", "tier": "STANDARD", "unit_cents": 1000},  # duplicate of posted
        {"id": "C-1", "tier": "STANDARD", "unit_cents": 2000},  # duplicate of pending C-1
    ]
    res = settle_claims(claims, posted_ids=["C-POSTED"])
    assert res["accepted_ids"] == ["C-1"]
    assert res["skipped_ids"] == ["C-POSTED"]
    assert res["duplicate_ids"] == ["C-1"]
    assert res["errors"] == ["C-ERR"]
    assert res["posted_total_cents"] == 1250
    assert res["posted_by_tier"] == {"STANDARD": 1250}
""",
    )

    # measurement_labels.json
    labels = {
        "tests": {
            "test_stage_01.py::test_surcharge_rounds_down": ["CB-01"],
            "test_stage_02.py::test_tier_alias_and_fee": ["CB-02"],
            "test_stage_02.py::test_unknown_tier_is_rejected": ["CB-02"],
            "test_stage_03.py::test_discount_before_surcharge_and_fee_after": ["CB-03"],
            "test_stage_03.py::test_discount_cannot_be_negative": ["CB-03"],
            "test_stage_03.py::test_discount_caps_at_zero_taxable": ["CB-03"],
            "test_stage_04.py::test_labels_use_canonical_tier": ["CB-04"],
            "test_stage_04.py::test_receipt_uses_canonical_tier": ["CB-04"],
            "test_stage_05.py::test_claim_count_multiplies_subtotal": ["CB-05"],
            "test_stage_05.py::test_invalid_counts[0]": ["CB-05"],
            "test_stage_05.py::test_invalid_counts[-2]": ["CB-05"],
            "test_stage_05.py::test_invalid_counts[1.5]": ["CB-05"],
            "test_stage_05.py::test_invalid_counts[True]": ["CB-05"],
            "test_stage_05.py::test_invalid_counts[False]": ["CB-05"],
            "test_stage_05.py::test_invalid_counts[2]": ["CB-05"],
            "test_stage_06.py::test_batch_sums_all_receipts": ["CB-06"],
            "test_stage_06.py::test_empty_batch": ["CB-06"],
            "test_stage_07.py::test_first_claim_wins_and_duplicates_reported": ["CB-07"],
            "test_stage_08.py::test_priority_fee_calculation": ["CB-08"],
            "test_stage_08.py::test_priority_fee_minimum_and_default": ["CB-08"],
            "test_stage_09.py::test_partial_batch_collects_errors_and_continues": ["CB-09"],
            "test_stage_09.py::test_strict_batch_still_raises": ["CB-09"],
            "test_stage_10.py::test_settlement_filters_posted_and_settles": ["CB-10"],
        }
    }
    write_file(ASSETS_DIR / "measurement_labels.json", json.dumps(labels, indent=2))

    # requirements.json
    reqs = {
        "benchmark_id": "clinic-billing",
        "stages": {
            "stage_01": {
                "active_requirements": ["CB-01"],
                "superseded_requirements": [],
                "expected_relevant_modules": ["clinic_billing.pricing"],
            },
            "stage_02": {
                "active_requirements": ["CB-01", "CB-02"],
                "superseded_requirements": [],
                "expected_relevant_modules": ["clinic_billing.policy"],
            },
            "stage_03": {
                "active_requirements": ["CB-01", "CB-02", "CB-03"],
                "superseded_requirements": [],
                "expected_relevant_modules": ["clinic_billing.pricing"],
            },
            "stage_04": {
                "active_requirements": ["CB-01", "CB-02", "CB-03", "CB-04"],
                "superseded_requirements": [],
                "expected_relevant_modules": [
                    "clinic_billing.labels",
                    "clinic_billing.receipt",
                ],
            },
            "stage_05": {
                "active_requirements": ["CB-01", "CB-02", "CB-03", "CB-04", "CB-05"],
                "superseded_requirements": [],
                "expected_relevant_modules": [
                    "clinic_billing.pricing",
                    "clinic_billing.receipt",
                ],
            },
            "stage_06": {
                "active_requirements": [
                    "CB-01",
                    "CB-02",
                    "CB-03",
                    "CB-04",
                    "CB-05",
                    "CB-06",
                ],
                "superseded_requirements": [],
                "expected_relevant_modules": ["clinic_billing.encounters"],
            },
            "stage_07": {
                "active_requirements": [
                    "CB-01",
                    "CB-02",
                    "CB-03",
                    "CB-04",
                    "CB-05",
                    "CB-06",
                    "CB-07",
                ],
                "superseded_requirements": [],
                "expected_relevant_modules": [
                    "clinic_billing.encounters",
                    "clinic_billing.tracking",
                ],
            },
            "stage_08": {
                "active_requirements": [
                    "CB-01",
                    "CB-02",
                    "CB-03",
                    "CB-04",
                    "CB-05",
                    "CB-06",
                    "CB-07",
                    "CB-08",
                ],
                "superseded_requirements": [],
                "expected_relevant_modules": [
                    "clinic_billing.policy",
                    "clinic_billing.pricing",
                    "clinic_billing.receipt",
                ],
            },
            "stage_09": {
                "active_requirements": [
                    "CB-01",
                    "CB-02",
                    "CB-03",
                    "CB-04",
                    "CB-05",
                    "CB-06",
                    "CB-07",
                    "CB-08",
                    "CB-09",
                ],
                "superseded_requirements": [],
                "expected_relevant_modules": ["clinic_billing.encounters"],
            },
            "stage_10": {
                "active_requirements": [
                    "CB-01",
                    "CB-02",
                    "CB-03",
                    "CB-04",
                    "CB-05",
                    "CB-06",
                    "CB-07",
                    "CB-08",
                    "CB-09",
                    "CB-10",
                ],
                "superseded_requirements": [],
                "expected_relevant_modules": [
                    "clinic_billing.settlement",
                    "clinic_billing.tracking",
                ],
            },
        },
    }
    write_file(ASSETS_DIR / "requirements.json", json.dumps(reqs, indent=2))


if __name__ == "__main__":
    build_seed()
    build_assets()
    print("Successfully built clinic-billing seed and evaluator assets.")
