import uuid
import sqlite3
from datetime import datetime, timezone
from ecommerce.customer_accounts.models import Customer
from ecommerce.core.errors import NotFoundError

class CustomerAccountService:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def register_customer(self, email: str, full_name: str, tier: str = "STANDARD") -> Customer:
        cid = str(uuid.uuid4())
        now = datetime.now(timezone.utc).isoformat()
        self.conn.execute(
            "INSERT INTO customers (id, email, full_name, membership_tier, created_at) VALUES (?, ?, ?, ?, ?)",
            (cid, email, full_name, tier, now)
        )
        self.conn.commit()
        return Customer(cid, email, full_name, tier, now)

    def get_customer(self, customer_id: str) -> Customer:
        cur = self.conn.execute("SELECT id, email, full_name, membership_tier, created_at FROM customers WHERE id = ?", (customer_id,))
        row = cur.fetchone()
        if not row:
            raise NotFoundError(f"Customer {customer_id} not found")
        return Customer(row["id"], row["email"], row["full_name"], row["membership_tier"], row["created_at"])
