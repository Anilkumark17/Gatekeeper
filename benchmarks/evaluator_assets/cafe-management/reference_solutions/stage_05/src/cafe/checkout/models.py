from dataclasses import dataclass
from typing import Optional, List

@dataclass
class BillCalculation:
    subtotal_cents: int
    discount_cents: int
    taxable_cents: int
    tax_cents: int
    total_cents: int
    applied_discount_name: Optional[str] = None

@dataclass
class PaymentRecord:
    id: str
    order_id: str
    amount_cents: int
    tender_type: str
    tip_cents: int
    created_at: str
