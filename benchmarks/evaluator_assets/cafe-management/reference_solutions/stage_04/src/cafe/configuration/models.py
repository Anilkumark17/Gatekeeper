from dataclasses import dataclass

@dataclass
class CafeConfig:
    cafe_name: str = "Morning Roast Cafe"
    timezone_name: str = "America/New_York"
    currency_code: str = "USD"
    default_tax_rate_percent: float = 8.5
    open_hour: int = 6
    close_hour: int = 22
