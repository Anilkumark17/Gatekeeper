import csv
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
