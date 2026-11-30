from dataclasses import dataclass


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
