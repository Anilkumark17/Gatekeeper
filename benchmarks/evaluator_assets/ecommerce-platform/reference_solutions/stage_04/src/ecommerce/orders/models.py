from dataclasses import dataclass, field
from typing import List, Optional

@dataclass
class OrderLineItem:
    id: str
    product_id: str
    name: str
    quantity: int
    unit_price_cents: int
    total_price_cents: int
    allocated_discount_cents: int
    net_total_cents: int

@dataclass
class Order:
    id: str
    order_number: str
    customer_id: str
    customer_membership_at_purchase: str
    status: str
    created_at: str
    delivered_at: Optional[str]
    subtotal_cents: int
    coupon_code: Optional[str]
    discount_cents: int
    tax_cents: int
    shipping_cents: int
    total_cents: int
    total_refunded_cents: int
    items: List[OrderLineItem] = field(default_factory=list)
