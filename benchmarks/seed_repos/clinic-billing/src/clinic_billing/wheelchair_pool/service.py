from .policy import CAPACITY
from .records import capture
from .rollup import summarize_locations


def plan(entries):
    locations = summarize_locations(capture(entries))
    return {
        "activity": CAPACITY.label,
        "unit": CAPACITY.unit,
        "locations": locations,
    }
