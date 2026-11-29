import csv
from io import StringIO

from .policy import REPORT_METRIC
from .service import plan


def export_csv(entries):
    output = StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(["location", "indicator", "units", "state", "remaining"])
    for location, row in plan(entries)["locations"].items():
        writer.writerow([location, REPORT_METRIC, row["units"], row["state"], row["remaining"]])
    return output.getvalue()
