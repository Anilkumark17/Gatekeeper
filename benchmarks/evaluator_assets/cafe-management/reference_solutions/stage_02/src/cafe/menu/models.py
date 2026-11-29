from dataclasses import dataclass
from typing import Optional, List

@dataclass
class MenuCategory:
    id: str
    name: str
    display_order: int = 0

@dataclass
class MenuItem:
    id: str
    category_id: str
    name: str
    price_cents: int
    is_available: bool = True
    tax_rate_id: Optional[str] = None

@dataclass
class MenuModifier:
    id: str
    item_id: str
    name: str
    price_cents: int = 0
