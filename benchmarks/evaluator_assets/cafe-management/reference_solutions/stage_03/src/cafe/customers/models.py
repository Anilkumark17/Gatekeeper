from dataclasses import dataclass
from typing import Optional

@dataclass
class Customer:
    id: str
    name: str
    phone: str
    email: Optional[str] = None
    visit_count: int = 0
    loyalty_points: int = 0
