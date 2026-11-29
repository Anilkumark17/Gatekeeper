"""Validate and record allocations for handheld radio coordination."""

from ..operations_core.events import Activity


def capture(entries):
    events = []
    seen = set()
    for entry in entries:
        activity = Activity(entry["event_id"], entry["location"], entry["units"])
        if activity.event_id in seen:
            raise ValueError(f"Duplicate event {activity.event_id}")
        seen.add(activity.event_id)
        events.append(activity)
    return events
