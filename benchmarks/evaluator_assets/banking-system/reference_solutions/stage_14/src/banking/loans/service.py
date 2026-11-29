import uuid
import sqlite3

class LoanService:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def originate_loan(self, customer_id: str, principal_cents: int, rate_pct: float, months: int) -> str:
        lid = str(uuid.uuid4())
        self.conn.execute(
            "INSERT INTO loans (id, customer_id, principal_cents, interest_rate_percent, term_months, remaining_balance_cents, status) VALUES (?, ?, ?, ?, ?, ?, 'ACTIVE')",
            (lid, customer_id, principal_cents, rate_pct, months, principal_cents)
        )
        self.conn.commit()
        return lid
