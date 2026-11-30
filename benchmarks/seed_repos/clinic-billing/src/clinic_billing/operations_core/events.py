from dataclasses import dataclass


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
