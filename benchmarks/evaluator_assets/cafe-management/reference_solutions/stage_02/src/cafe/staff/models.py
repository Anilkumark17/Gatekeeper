from dataclasses import dataclass

@dataclass
class StaffMember:
    id: str
    name: str
    role: str
    hourly_rate_cents: int
    is_active: bool = True
    pin_code: str = "1234"
