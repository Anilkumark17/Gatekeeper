import math

class TaxService:
    def __init__(self, default_rate_percent: float = 8.5):
        self.default_rate_percent = default_rate_percent

    def calculate_tax(self, taxable_amount_cents: int, rate_percent: float = None) -> int:
        """Calculates tax in integer minor units (cents) using standard rounding."""
        if taxable_amount_cents <= 0:
            return 0
        rate = rate_percent if rate_percent is not None else self.default_rate_percent
        # standard half-up rounding
        return int(math.floor(taxable_amount_cents * (rate / 100.0) + 0.5))
