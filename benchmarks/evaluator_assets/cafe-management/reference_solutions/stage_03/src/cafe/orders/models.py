from dataclasses import dataclass, field
from typing import List, Optional

@dataclass
class OrderItem:
    id: str
    menu_item_id: str
    name: str
    quantity: int
    unit_price_cents: int
    total_price_cents: int

@dataclass
class Order:
    id: str
    order_number: int
    created_at: str
    table_id: Optional[str] = None
    staff_id: Optional[str] = None
    status: str = "open"
    items: List[OrderItem] = field(default_factory=list)
    subtotal_cents: int = 0
    tax_cents: int = 0
    discount_cents: int = 0
    total_cents: int = 0
