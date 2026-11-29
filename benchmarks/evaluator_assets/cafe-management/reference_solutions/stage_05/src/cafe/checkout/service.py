import uuid
import sqlite3
from typing import Optional, Dict, Any
from datetime import datetime, timezone
from cafe.orders.service import OrderService
from cafe.billing_tax.service import TaxService
from cafe.checkout.models import BillCalculation, PaymentRecord
from cafe.discounts.models import Discount
from cafe.core.errors import ValidationError

class CheckoutService:
    def __init__(self, conn: sqlite3.Connection, order_service: OrderService, tax_service: TaxService, discount_service=None):
        self.conn = conn
        self.order_service = order_service
        self.tax_service = tax_service
        self.discount_service = discount_service

    def calculate_bill(self, order_id: str, discount: Optional[Discount] = None) -> BillCalculation:
        order = self.order_service.get_order(order_id)
        subtotal = order.subtotal_cents
        discount_cents = discount.calculate_discount_cents(subtotal) if discount else 0
        taxable = max(0, subtotal - discount_cents)
        tax = self.tax_service.calculate_tax(taxable)
        total = taxable + tax
        return BillCalculation(
            subtotal_cents=subtotal,
            discount_cents=discount_cents,
            taxable_cents=taxable,
            tax_cents=tax,
            total_cents=total,
            applied_discount_name=discount.name if discount else None
        )

    def process_payment(self, order_id: str, tender_type: str, tip_cents: int = 0, discount: Optional[Discount] = None) -> PaymentRecord:
        bill = self.calculate_bill(order_id, discount=discount)
        if bill.total_cents < 0:
            raise ValidationError("Total cannot be negative")
        pay_id = str(uuid.uuid4())
        now_str = datetime.now(timezone.utc).isoformat()
        self.conn.execute(
            "INSERT INTO payments (id, order_id, amount_cents, tender_type, tip_cents, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (pay_id, order_id, bill.total_cents, tender_type, tip_cents, now_str)
        )
        self.conn.execute(
            "UPDATE orders SET status = 'paid', tax_cents = ?, discount_cents = ?, total_cents = ? WHERE id = ?",
            (bill.tax_cents, bill.discount_cents, bill.total_cents, order_id)
        )
        self.conn.commit()
        return PaymentRecord(
            id=pay_id,
            order_id=order_id,
            amount_cents=bill.total_cents,
            tender_type=tender_type,
            tip_cents=tip_cents,
            created_at=now_str
        )

    def generate_receipt(self, order_id: str) -> Dict[str, Any]:
        order = self.order_service.get_order(order_id)
        return {
            "order_number": order.order_number,
            "created_at": order.created_at,
            "items": [
                {
                    "name": it.name,
                    "quantity": it.quantity,
                    "unit_price_cents": it.unit_price_cents,
                    "total_price_cents": it.total_price_cents
                } for it in order.items
            ],
            "subtotal_cents": order.subtotal_cents,
            "discount_cents": order.discount_cents,
            "tax_cents": order.tax_cents,
            "total_paid_cents": order.total_cents
        }
