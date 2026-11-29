import uuid
import sqlite3
from datetime import datetime, timezone

class ReviewService:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def add_review(self, product_id: str, customer_id: str, rating: int, comment: str) -> str:
        rid = str(uuid.uuid4())
        now = datetime.now(timezone.utc).isoformat()
        self.conn.execute(
            "INSERT INTO reviews (id, product_id, customer_id, rating, comment, is_verified_purchase, created_at) VALUES (?, ?, ?, ?, ?, 1, ?)",
            (rid, product_id, customer_id, rating, comment, now)
        )
        self.conn.commit()
        return rid
