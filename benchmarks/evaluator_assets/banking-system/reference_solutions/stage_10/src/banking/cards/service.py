import uuid
import sqlite3

class CardService:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def issue_card(self, account_id: str) -> str:
        cid = str(uuid.uuid4())
        num_masked = f"4111-XXXX-XXXX-{uuid.uuid4().hex[:4].upper()}"
        self.conn.execute(
            "INSERT INTO cards (id, account_id, card_number_masked, card_type, daily_limit_cents, status) VALUES (?, ?, ?, 'DEBIT', 100000, 'ACTIVE')",
            (cid, account_id, num_masked)
        )
        self.conn.commit()
        return cid
