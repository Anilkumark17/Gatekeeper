import uuid
import sqlite3
from typing import Optional
from cafe.customers.models import Customer

class CustomerService:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def get_or_create(self, name: str, phone: str, email: str = None) -> Customer:
        cur = self.conn.execute("SELECT id, name, phone, email, visit_count, loyalty_points FROM customers WHERE phone = ?", (phone,))
        row = cur.fetchone()
        if row:
            return Customer(row["id"], row["name"], row["phone"], row["email"], row["visit_count"], row["loyalty_points"])
        cid = str(uuid.uuid4())
        self.conn.execute(
            "INSERT INTO customers (id, name, phone, email, visit_count, loyalty_points) VALUES (?, ?, ?, ?, 1, 10)",
            (cid, name, phone, email)
        )
        self.conn.commit()
        return Customer(cid, name, phone, email, 1, 10)

    def record_visit(self, customer_id: str):
        self.conn.execute(
            "UPDATE customers SET visit_count = visit_count + 1, loyalty_points = loyalty_points + 10 WHERE id = ?",
            (customer_id,)
        )
        self.conn.commit()

    def get_customer(self, customer_id: str) -> Optional[Customer]:
        cur = self.conn.execute("SELECT id, name, phone, email, visit_count, loyalty_points FROM customers WHERE id = ?", (customer_id,))
        row = cur.fetchone()
        if not row:
            return None
        return Customer(row["id"], row["name"], row["phone"], row["email"], row["visit_count"], row["loyalty_points"])
