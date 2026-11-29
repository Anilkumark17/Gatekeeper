import uuid
import sqlite3
from typing import List, Tuple
from datetime import datetime, timezone
from banking.core.errors import ValidationError

class LedgerService:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def record_balanced_posting(self, transaction_id: str, debit_account_id: str, credit_account_id: str, amount_cents: int, description: str = ""):
        if amount_cents <= 0:
            raise ValidationError("Posting amount must be strictly positive")
        now = datetime.now(timezone.utc).isoformat()
        deb_id = str(uuid.uuid4())
        cred_id = str(uuid.uuid4())

        # Insert double entry
        self.conn.execute(
            "INSERT INTO ledger_entries (id, transaction_id, account_id, entry_type, amount_cents, description, created_at) VALUES (?, ?, ?, 'DEBIT', ?, ?, ?)",
            (deb_id, transaction_id, debit_account_id, amount_cents, description, now)
        )
        self.conn.execute(
            "INSERT INTO ledger_entries (id, transaction_id, account_id, entry_type, amount_cents, description, created_at) VALUES (?, ?, ?, 'CREDIT', ?, ?, ?)",
            (cred_id, transaction_id, credit_account_id, amount_cents, description, now)
        )

        # Update account balances
        self.conn.execute("UPDATE accounts SET balance_cents = balance_cents - ?, available_balance_cents = available_balance_cents - ? WHERE id = ?", (amount_cents, amount_cents, debit_account_id))
        self.conn.execute("UPDATE accounts SET balance_cents = balance_cents + ?, available_balance_cents = available_balance_cents + ? WHERE id = ?", (amount_cents, amount_cents, credit_account_id))
        self.conn.commit()

    def get_account_entries(self, account_id: str) -> List[dict]:
        cur = self.conn.execute("SELECT * FROM ledger_entries WHERE account_id = ? ORDER BY created_at ASC", (account_id,))
        return [dict(r) for r in cur.fetchall()]
