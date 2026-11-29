import uuid
import sqlite3
from datetime import datetime, timezone

class SupportService:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def create_ticket(self, customer_id: str, subject: str, order_id: str = None) -> str:
        tid = str(uuid.uuid4())
        now = datetime.now(timezone.utc).isoformat()
        self.conn.execute(
            "INSERT INTO support_tickets (id, customer_id, order_id, subject, status, created_at) VALUES (?, ?, ?, ?, 'OPEN', ?)",
            (tid, customer_id, order_id, subject, now)
        )
        self.conn.commit()
        return tid
