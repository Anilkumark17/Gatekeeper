import uuid
import sqlite3
import math
from typing import List, Optional, Tuple
from datetime import datetime, timezone
from ecommerce.orders.models import Order, OrderLineItem
from ecommerce.catalog.service import CatalogService
from ecommerce.customer_accounts.service import CustomerAccountService
from ecommerce.promotions.service import PromotionService
from ecommerce.payment.service import PaymentService
from ecommerce.core.errors import NotFoundError, ValidationError

class OrderService:
    def __init__(self, conn: sqlite3.Connection, catalog_service: CatalogService, customer_service: CustomerAccountService, promo_service: PromotionService, payment_service: PaymentService):
        self.conn = conn
        self.catalog = catalog_service
        self.customer = customer_service
        self.promo = promo_service
        self.payment = payment_service

    def place_order(self, customer_id: str, items: List[Tuple[str, int]], coupon_code: str = None) -> Order:
        cust = self.customer.get_customer(customer_id)
        order_id = str(uuid.uuid4())
        order_num = f"ORD-{uuid.uuid4().hex[:8].upper()}"
        now = datetime.now(timezone.utc).isoformat()

        subtotal = 0
        line_items_data = []
        for pid, qty in items:
            if qty <= 0:
                raise ValidationError("Quantity must be positive")
            prod = self.catalog.get_product(pid)
            line_total = prod.price_cents * qty
            subtotal += line_total
            line_items_data.append((str(uuid.uuid4()), pid, prod.name, qty, prod.price_cents, line_total))

        # Check coupon
        discount_cents = 0
        if coupon_code:
            cp = self.promo.get_coupon(coupon_code)
            if cp and cp["is_active"] and subtotal >= cp["min_order_amount_cents"]:
                if cp["discount_type"] == "FIXED":
                    discount_cents = min(subtotal, cp["discount_value"])
                elif cp["discount_type"] == "PERCENTAGE":
                    discount_cents = int(round(subtotal * (cp["discount_value"] / 100.0)))

        # Allocate discount across line items proportionally
        allocated_items = []
        alloc_sum = 0
        remainders = []
        for lid, pid, name, qty, unit_price, total_price in line_items_data:
            share = (total_price * discount_cents) / subtotal if subtotal > 0 else 0.0
            base = int(math.floor(share))
            alloc_sum += base
            remainders.append((share - base, lid))
            allocated_items.append([lid, pid, name, qty, unit_price, total_price, base])

        leftover = discount_cents - alloc_sum
        remainders.sort(key=lambda x: x[0], reverse=True)
        for i in range(leftover):
            target_lid = remainders[i][1]
            for it in allocated_items:
                if it[0] == target_lid:
                    it[6] += 1
                    break

        tax_cents = int(round((subtotal - discount_cents) * 0.10)) # 10% tax
        shipping_cents = 500 # $5 shipping
        total_cents = (subtotal - discount_cents) + tax_cents + shipping_cents

        self.conn.execute(
            """INSERT INTO orders (id, order_number, customer_id, customer_membership_at_purchase, status, created_at, subtotal_cents, coupon_code, discount_cents, tax_cents, shipping_cents, total_cents, total_refunded_cents)
            VALUES (?, ?, ?, ?, 'PAID', ?, ?, ?, ?, ?, ?, ?, 0)""",
            (order_id, order_num, cust.id, cust.membership_tier, now, subtotal, coupon_code, discount_cents, tax_cents, shipping_cents, total_cents)
        )

        for lid, pid, name, qty, unit_price, total_price, item_discount in allocated_items:
            net_total = total_price - item_discount
            self.conn.execute(
                """INSERT INTO order_items (id, order_id, product_id, name, quantity, unit_price_cents, total_price_cents, allocated_discount_cents, net_total_cents)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (lid, order_id, pid, name, qty, unit_price, total_price, item_discount, net_total)
            )

        self.payment.authorize_and_capture(order_id, total_cents)
        self.conn.commit()
        return self.get_order(order_id)

    def mark_delivered(self, order_id: str, delivered_at: str):
        self.conn.execute("UPDATE orders SET status = 'DELIVERED', delivered_at = ? WHERE id = ?", (delivered_at, order_id))
        self.conn.commit()

    def get_order(self, order_id: str) -> Order:
        cur = self.conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,))
        row = cur.fetchone()
        if not row:
            raise NotFoundError(f"Order {order_id} not found")
        icur = self.conn.execute("SELECT * FROM order_items WHERE order_id = ?", (order_id,))
        items = [OrderLineItem(r["id"], r["product_id"], r["name"], r["quantity"], r["unit_price_cents"], r["total_price_cents"], r["allocated_discount_cents"], r["net_total_cents"]) for r in icur.fetchall()]
        return Order(
            id=row["id"],
            order_number=row["order_number"],
            customer_id=row["customer_id"],
            customer_membership_at_purchase=row["customer_membership_at_purchase"],
            status=row["status"],
            created_at=row["created_at"],
            delivered_at=row["delivered_at"],
            subtotal_cents=row["subtotal_cents"],
            coupon_code=row["coupon_code"],
            discount_cents=row["discount_cents"],
            tax_cents=row["tax_cents"],
            shipping_cents=row["shipping_cents"],
            total_cents=row["total_cents"],
            total_refunded_cents=row["total_refunded_cents"],
            items=items
        )
