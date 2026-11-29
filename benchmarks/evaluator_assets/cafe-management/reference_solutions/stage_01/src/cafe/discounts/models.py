from enum import Enum
from dataclasses import dataclass
from typing import Optional

class DiscountType(str, Enum):
    PERCENTAGE = "percentage"
    FIXED_AMOUNT = "fixed_amount"

@dataclass
class Discount:
    name: str
    discount_type: DiscountType
    value: float # percentage (e.g. 20.0 for 20%) or cents for fixed_amount

    def calculate_discount_cents(self, subtotal_cents: int) -> int:
        if subtotal_cents <= 0:
            return 0
        if self.discount_type == DiscountType.PERCENTAGE:
            cents = int(round(subtotal_cents * (self.value / 100.0)))
            return min(subtotal_cents, max(0, cents))
        elif self.discount_type == DiscountType.FIXED_AMOUNT:
            cents = int(self.value)
            return min(subtotal_cents, max(0, cents))
        return 0
