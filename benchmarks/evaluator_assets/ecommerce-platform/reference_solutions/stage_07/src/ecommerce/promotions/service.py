import sqlite3
from typing import Optional, Dict

class PromotionService:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def create_coupon(self, code: str, discount_type: str, discount_value: int, min_order_cents: int = 0):
        self.conn.execute(
            "INSERT INTO coupons (code, discount_type, discount_value, min_order_amount_cents, is_active) VALUES (?, ?, ?, ?, 1)",
            (code.upper(), discount_type, discount_value, min_order_cents)
        )
        self.conn.commit()

    def get_coupon(self, code: str) -> Optional[Dict]:
        cur = self.conn.execute("SELECT code, discount_type, discount_value, min_order_amount_cents, is_active FROM coupons WHERE code = ?", (code.upper(),))
        row = cur.fetchone()
        return dict(row) if row else None
