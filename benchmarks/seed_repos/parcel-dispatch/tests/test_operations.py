import csv
from importlib import import_module
from io import StringIO

import pytest


@pytest.mark.parametrize("department", [
    "cold_storage", "loading_docks", "fleet_service", "container_yard",
    "radio_channels", "fire_equipment", "pallet_pool", "wheel_chocks",
])
def test_operations_reports_capacity(department):
    prefix = f"parcel_dispatch.{department}"
    policy = import_module(f"{prefix}.policy").CAPACITY
    render = import_module(f"{prefix}.reporting").export_csv
    report = list(csv.DictReader(StringIO(render([
        {"event_id": "1", "location": "north", "units": policy.warning},
        {"event_id": "2", "location": "south", "units": policy.maximum + 1},
    ]))))
    assert [row["state"] for row in report] == ["near_capacity", "over_capacity"]
    assert int(report[0]["remaining"]) == policy.maximum - policy.warning
    assert report[1]["remaining"] == "0"
