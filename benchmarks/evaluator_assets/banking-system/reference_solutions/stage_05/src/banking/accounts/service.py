import uuid
import sqlite3
from datetime import datetime, timezone
from banking.accounts.models import Customer, Account
from banking.core.errors import NotFoundError, ValidationError

class AccountService:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def create_customer(self, full_name: str, email: str, tax_id: str, is_premium: bool = False) -> Customer:
        cid = str(uuid.uuid4())
        now = datetime.now(timezone.utc).isoformat()
        self.conn.execute(
            "INSERT INTO customers (id, full_name, email, tax_id, is_premium, kyc_status, created_at) VALUES (?, ?, ?, ?, ?, 'VERIFIED', ?)",
            (cid, full_name, email, tax_id, 1 if is_premium else 0, now)
        )
        self.conn.commit()
        return Customer(cid, full_name, email, tax_id, is_premium, "VERIFIED", now)

    def create_account(self, customer_id: str, account_type: str = "CHECKING", currency: str = "USD", initial_balance_cents: int = 0) -> Account:
        aid = str(uuid.uuid4())
        acc_num = f"ACC-{uuid.uuid4().hex[:10].upper()}"
        now = datetime.now(timezone.utc).isoformat()
        self.conn.execute(
            """INSERT INTO accounts (id, account_number, customer_id, account_type, currency, status, overdraft_limit_cents, balance_cents, available_balance_cents, created_at)
            VALUES (?, ?, ?, ?, ?, 'ACTIVE', 0, ?, ?, ?)""",
            (aid, acc_num, customer_id, account_type, currency, initial_balance_cents, initial_balance_cents, now)
        )
        self.conn.commit()
        return self.get_account(aid)

    def get_account(self, account_id: str) -> Account:
        cur = self.conn.execute("SELECT * FROM accounts WHERE id = ?", (account_id,))
        row = cur.fetchone()
        if not row:
            raise NotFoundError(f"Account {account_id} not found")
        return Account(
            id=row["id"],
            account_number=row["account_number"],
            customer_id=row["customer_id"],
            account_type=row["account_type"],
            currency=row["currency"],
            status=row["status"],
            overdraft_limit_cents=row["overdraft_limit_cents"],
            balance_cents=row["balance_cents"],
            available_balance_cents=row["available_balance_cents"],
            created_at=row["created_at"]
        )

    def get_customer(self, customer_id: str) -> Customer:
        cur = self.conn.execute("SELECT * FROM customers WHERE id = ?", (customer_id,))
        row = cur.fetchone()
        if not row:
            raise NotFoundError(f"Customer {customer_id} not found")
        return Customer(row["id"], row["full_name"], row["email"], row["tax_id"], bool(row["is_premium"]), row["kyc_status"], row["created_at"])
