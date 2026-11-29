import sqlite3
from typing import Optional

class Database:
    def __init__(self, db_path: str = ":memory:"):
        self.db_path = db_path
        self._conn: Optional[sqlite3.Connection] = None

    def connect(self) -> sqlite3.Connection:
        if self._conn is None:
            self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
            self._conn.row_factory = sqlite3.Row
            self._conn.execute("PRAGMA foreign_keys = ON;")
            self.init_schema()
        return self._conn

    def init_schema(self):
        conn = self._conn
        cursor = conn.cursor()
        cursor.executescript('''
        CREATE TABLE IF NOT EXISTS customers (
            id TEXT PRIMARY KEY,
            full_name TEXT NOT NULL,
            email TEXT NOT NULL UNIQUE,
            tax_id TEXT NOT NULL UNIQUE,
            is_premium INTEGER NOT NULL DEFAULT 0,
            kyc_status TEXT NOT NULL DEFAULT 'VERIFIED',
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS accounts (
            id TEXT PRIMARY KEY,
            account_number TEXT NOT NULL UNIQUE,
            customer_id TEXT NOT NULL REFERENCES customers(id),
            account_type TEXT NOT NULL, -- 'CHECKING', 'SAVINGS', 'INTERNAL'
            currency TEXT NOT NULL DEFAULT 'USD',
            status TEXT NOT NULL DEFAULT 'ACTIVE', -- 'ACTIVE', 'FROZEN', 'CLOSED'
            overdraft_limit_cents INTEGER NOT NULL DEFAULT 0,
            balance_cents INTEGER NOT NULL DEFAULT 0,
            available_balance_cents INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS ledger_entries (
            id TEXT PRIMARY KEY,
            transaction_id TEXT NOT NULL,
            account_id TEXT NOT NULL REFERENCES accounts(id),
            entry_type TEXT NOT NULL, -- 'DEBIT' or 'CREDIT'
            amount_cents INTEGER NOT NULL,
            description TEXT,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS cards (
            id TEXT PRIMARY KEY,
            account_id TEXT NOT NULL REFERENCES accounts(id),
            card_number_masked TEXT NOT NULL,
            card_type TEXT NOT NULL DEFAULT 'DEBIT',
            daily_limit_cents INTEGER NOT NULL DEFAULT 100000, -- $1,000
            status TEXT NOT NULL DEFAULT 'ACTIVE'
        );
        CREATE TABLE IF NOT EXISTS loans (
            id TEXT PRIMARY KEY,
            customer_id TEXT NOT NULL REFERENCES customers(id),
            principal_cents INTEGER NOT NULL,
            interest_rate_percent REAL NOT NULL,
            term_months INTEGER NOT NULL,
            remaining_balance_cents INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'ACTIVE'
        );
        CREATE TABLE IF NOT EXISTS limits_config (
            account_id TEXT PRIMARY KEY REFERENCES accounts(id),
            daily_transfer_limit_cents INTEGER NOT NULL DEFAULT 500000 -- $5,000 default
        );
        CREATE TABLE IF NOT EXISTS audit_logs (
            id TEXT PRIMARY KEY,
            actor TEXT NOT NULL,
            action TEXT NOT NULL,
            entity_type TEXT NOT NULL,
            entity_id TEXT NOT NULL,
            details_json TEXT,
            timestamp TEXT NOT NULL
        );
        ''')
        conn.commit()

    def close(self):
        if self._conn:
            self._conn.close()
            self._conn = None
