import uuid
import sqlite3
from typing import List, Optional
from datetime import datetime, timezone
from cafe.orders.models import Order, OrderItem
from cafe.menu.service import MenuService
from cafe.core.errors import NotFoundError, ValidationError

class OrderService:
    def __init__(self, conn: sqlite3.Connection, menu_service: MenuService):
        self.conn = conn
        self.menu_service = menu_service

    def create_order(self, table_id: str = None, staff_id: str = None) -> Order:
        cur = self.conn.execute("SELECT COALESCE(MAX(order_number), 1000) + 1 AS next_num FROM orders")
        order_num = cur.fetchone()["next_num"]
        order_id = str(uuid.uuid4())
        created_at = datetime.now(timezone.utc).isoformat()
        self.conn.execute(
            "INSERT INTO orders (id, order_number, table_id, staff_id, status, created_at, subtotal_cents, tax_cents, discount_cents, total_cents) VALUES (?, ?, ?, ?, 'open', ?, 0, 0, 0, 0)",
            (order_id, order_num, table_id, staff_id, created_at)
        )
        self.conn.commit()
        return Order(id=order_id, order_number=order_num, created_at=created_at, table_id=table_id, staff_id=staff_id)

    def add_item(self, order_id: str, menu_item_id: str, quantity: int = 1) -> OrderItem:
        if quantity <= 0:
            raise ValidationError("Quantity must be positive")
        item = self.menu_service.get_item(menu_item_id)
        line_id = str(uuid.uuid4())
        total = item.price_cents * quantity
        self.conn.execute(
            "INSERT INTO order_items (id, order_id, menu_item_id, name, quantity, unit_price_cents, total_price_cents) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (line_id, order_id, menu_item_id, item.name, quantity, item.price_cents, total)
        )
        self._recalculate(order_id)
        return OrderItem(id=line_id, menu_item_id=menu_item_id, name=item.name, quantity=quantity, unit_price_cents=item.price_cents, total_price_cents=total)

    def _recalculate(self, order_id: str):
        cur = self.conn.execute("SELECT SUM(total_price_cents) as sub FROM order_items WHERE order_id = ?", (order_id,))
        subtotal = cur.fetchone()["sub"] or 0
        self.conn.execute("UPDATE orders SET subtotal_cents = ? WHERE id = ?", (subtotal, order_id))
        self.conn.commit()

    def get_order(self, order_id: str) -> Order:
        cur = self.conn.execute("SELECT id, order_number, table_id, staff_id, status, created_at, subtotal_cents, tax_cents, discount_cents, total_cents FROM orders WHERE id = ?", (order_id,))
        row = cur.fetchone()
        if not row:
            raise NotFoundError(f"Order {order_id} not found")
        items_cur = self.conn.execute("SELECT id, menu_item_id, name, quantity, unit_price_cents, total_price_cents FROM order_items WHERE order_id = ?", (order_id,))
        items = [OrderItem(r["id"], r["menu_item_id"], r["name"], r["quantity"], r["unit_price_cents"], r["total_price_cents"]) for r in items_cur.fetchall()]
        return Order(
            id=row["id"],
            order_number=row["order_number"],
            created_at=row["created_at"],
            table_id=row["table_id"],
            staff_id=row["staff_id"],
            status=row["status"],
            items=items,
            subtotal_cents=row["subtotal_cents"],
            tax_cents=row["tax_cents"],
            discount_cents=row["discount_cents"],
            total_cents=row["total_cents"]
        )
