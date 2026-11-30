from .capacity import capacity_state, remaining_capacity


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
