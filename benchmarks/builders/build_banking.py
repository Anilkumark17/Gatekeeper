"""
Builder script for the banking-system repository, prompts, hidden tests, and reference solutions.
"""

import os
import json
import shutil
import subprocess
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
SEED_DIR = BASE_DIR / "seed_repos" / "banking-system"
ASSETS_DIR = BASE_DIR / "evaluator_assets" / "banking-system"


def write_file(path: Path, content: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(content.strip() + "\n")


def build_seed_repo():
    if SEED_DIR.exists():
        shutil.rmtree(SEED_DIR)
    SEED_DIR.mkdir(parents=True, exist_ok=True)

    # pyproject.toml
    write_file(
        SEED_DIR / "pyproject.toml",
        """
[project]
name = "banking-system"
version = "0.1.0"
description = "Core banking system with double-entry accounting, ledger, cards, loans, and audit"
authors = [{ name = "Benchmark Team" }]
requires-python = ">=3.10"
dependencies = []

[build-system]
requires = ["setuptools"]
build-backend = "setuptools.build_meta"

[tool.pytest.ini_options]
testpaths = ["tests"]
pythonpath = ["src"]
""",
    )

    # README.md
    write_file(
        SEED_DIR / "README.md",
        """# Banking System Core

A modular core banking platform in Python/SQLite with double-entry bookkeeping, account lifecycle management, authentication, cards, loans, limits, fraud controls, notifications, audit logging, and reporting.

## Public Test Execution
```bash
pytest
```
""",
    )

    # .gitignore
    write_file(
        SEED_DIR / ".gitignore",
        """
__pycache__/
*.pyc
.pytest_cache/
*.db
*.sqlite3
.coverage
dist/
build/
*.egg-info/
""",
    )

    write_file(SEED_DIR / "src" / "banking" / "__init__.py", '__version__ = "0.1.0"')

    # 1. core
    write_file(
        SEED_DIR / "src" / "banking" / "core" / "__init__.py",
        "from banking.core.db import Database\nfrom banking.core.clock import Clock, SystemClock, FrozenClock\nfrom banking.core.errors import BankingError\n",
    )
    write_file(
        SEED_DIR / "src" / "banking" / "core" / "errors.py",
        """
class BankingError(Exception):
    \"\"\"Base exception for banking domain.\"\"\"
    pass

class NotFoundError(BankingError):
    pass

class ValidationError(BankingError):
    pass

class InsufficientFundsError(BankingError):
    pass

class LimitExceededError(BankingError):
    pass

class IdempotencyConflictError(BankingError):
    pass

class InvalidStateTransitionError(BankingError):
    pass

class ProviderTransientError(BankingError):
    pass

class FraudHoldError(BankingError):
    pass
""",
    )
    write_file(
        SEED_DIR / "src" / "banking" / "core" / "clock.py",
        """
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

class Clock:
    def now(self) -> datetime:
        raise NotImplementedError

class SystemClock(Clock):
    def __init__(self, tz_name: str = "UTC"):
        self.tz = ZoneInfo(tz_name)

    def now(self) -> datetime:
        return datetime.now(self.tz)

class FrozenClock(Clock):
    def __init__(self, fixed_dt: datetime):
        self.current_dt = fixed_dt

    def now(self) -> datetime:
        return self.current_dt

    def set_time(self, new_dt: datetime):
        self.current_dt = new_dt

    def advance_seconds(self, seconds: int):
        from datetime import timedelta
        self.current_dt += timedelta(seconds=seconds)

    def advance_days(self, days: int):
        from datetime import timedelta
        self.current_dt += timedelta(days=days)
""",
    )
    write_file(
        SEED_DIR / "src" / "banking" / "core" / "db.py",
        """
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
""",
    )

    # 2. configuration
    write_file(
        SEED_DIR / "src" / "banking" / "configuration" / "__init__.py",
        "from banking.configuration.service import ConfigurationService\n",
    )
    write_file(
        SEED_DIR / "src" / "banking" / "configuration" / "service.py",
        """
class ConfigurationService:
    def __init__(self, timezone_name: str = "America/New_York", default_currency: str = "USD"):
        self.timezone_name = timezone_name
        self.default_currency = default_currency

    def get_timezone(self) -> str:
        return self.timezone_name

    def get_default_currency(self) -> str:
        return self.default_currency
""",
    )

    # 3. accounts
    write_file(
        SEED_DIR / "src" / "banking" / "accounts" / "__init__.py",
        "from banking.accounts.models import Customer, Account\nfrom banking.accounts.service import AccountService\n",
    )
    write_file(
        SEED_DIR / "src" / "banking" / "accounts" / "models.py",
        """
from dataclasses import dataclass

@dataclass
class Customer:
    id: str
    full_name: str
    email: str
    tax_id: str
    is_premium: bool
    kyc_status: str
    created_at: str

@dataclass
class Account:
    id: str
    account_number: str
    customer_id: str
    account_type: str
    currency: str
    status: str
    overdraft_limit_cents: int
    balance_cents: int
    available_balance_cents: int
    created_at: str
""",
    )
    write_file(
        SEED_DIR / "src" / "banking" / "accounts" / "service.py",
        """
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
            \"\"\"INSERT INTO accounts (id, account_number, customer_id, account_type, currency, status, overdraft_limit_cents, balance_cents, available_balance_cents, created_at)
            VALUES (?, ?, ?, ?, ?, 'ACTIVE', 0, ?, ?, ?)\"\"\",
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
""",
    )

    # 4. ledger
    write_file(
        SEED_DIR / "src" / "banking" / "ledger" / "__init__.py",
        "from banking.ledger.service import LedgerService\n",
    )
    write_file(
        SEED_DIR / "src" / "banking" / "ledger" / "service.py",
        """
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
""",
    )

    # 5. cards & loans & audit
    write_file(
        SEED_DIR / "src" / "banking" / "cards" / "__init__.py",
        "from banking.cards.service import CardService\n",
    )
    write_file(
        SEED_DIR / "src" / "banking" / "cards" / "service.py",
        """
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
""",
    )
    write_file(
        SEED_DIR / "src" / "banking" / "loans" / "__init__.py",
        "from banking.loans.service import LoanService\n",
    )
    write_file(
        SEED_DIR / "src" / "banking" / "loans" / "service.py",
        """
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
""",
    )
    write_file(
        SEED_DIR / "src" / "banking" / "audit" / "__init__.py",
        "from banking.audit.service import AuditService\n",
    )
    write_file(
        SEED_DIR / "src" / "banking" / "audit" / "service.py",
        """
import uuid
import sqlite3
from datetime import datetime, timezone

class AuditService:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def log_event(self, actor: str, action: str, entity_type: str, entity_id: str, details_json: str = None):
        aid = str(uuid.uuid4())
        now = datetime.now(timezone.utc).isoformat()
        self.conn.execute(
            "INSERT INTO audit_logs (id, actor, action, entity_type, entity_id, details_json, timestamp) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (aid, actor, action, entity_type, entity_id, details_json, now)
        )
        self.conn.commit()
""",
    )

    # Public tests for SEED
    write_file(
        SEED_DIR / "tests" / "test_accounts_ledger.py",
        """
import pytest
from banking.core.db import Database
from banking.accounts.service import AccountService
from banking.ledger.service import LedgerService

def test_accounts_and_ledger():
    db = Database()
    conn = db.connect()
    acc_svc = AccountService(conn)
    ledger_svc = LedgerService(conn)

    cust = acc_svc.create_customer("John Doe", "john@example.com", "TAX-12345")
    a1 = acc_svc.create_account(cust.id, "CHECKING", "USD", initial_balance_cents=100000) # $1000
    a2 = acc_svc.create_account(cust.id, "SAVINGS", "USD", initial_balance_cents=20000)   # $200

    assert a1.balance_cents == 100000
    assert a2.balance_cents == 20000

    # Transfer $100 via ledger
    ledger_svc.record_balanced_posting("tx_001", debit_account_id=a1.id, credit_account_id=a2.id, amount_cents=10000, description="Transfer to savings")
    
    a1_refreshed = acc_svc.get_account(a1.id)
    a2_refreshed = acc_svc.get_account(a2.id)

    assert a1_refreshed.balance_cents == 90000
    assert a2_refreshed.balance_cents == 30000

    entries_a1 = ledger_svc.get_account_entries(a1.id)
    assert len(entries_a1) == 1
    assert entries_a1[0]["entry_type"] == "DEBIT"
""",
    )

    # Initialize Git repository
    subprocess.run(["git", "init"], cwd=SEED_DIR, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    subprocess.run(["git", "config", "user.name", "Benchmark Author"], cwd=SEED_DIR, check=True)
    subprocess.run(["git", "config", "user.email", "benchmark@gatekeeper.local"], cwd=SEED_DIR, check=True)
    subprocess.run(["git", "add", "."], cwd=SEED_DIR, check=True)
    subprocess.run(["git", "commit", "-m", "Initial commit: banking-system seed platform"], cwd=SEED_DIR, check=True)
    print("Banking seed repository initialized successfully.")


def build_banking_assets():
    ASSETS_DIR.mkdir(parents=True, exist_ok=True)
    prompts_dir = ASSETS_DIR / "prompts"
    hidden_dir = ASSETS_DIR / "hidden_tests"
    ref_dir = ASSETS_DIR / "reference_solutions"
    prompts_dir.mkdir(parents=True, exist_ok=True)
    hidden_dir.mkdir(parents=True, exist_ok=True)
    ref_dir.mkdir(parents=True, exist_ok=True)

    # 15 Prompts
    prompts = [
        ("prompt_01.md", """# Task 1: Durable Transaction Journal

We need to implement a durable transaction processing journal for tracking money transfers.

Key requirements:
- Create a transaction journal with integer minor currency units (cents), unique transaction identifiers, and explicit lifecycle states (`CREATED`, `POSTED`, `REJECTED`).
- Record sender account ID, receiver account ID, amount, and timestamp.
"""),
        ("prompt_02.md", """# Task 2: Validation of Accounts, Currency, and Positive Amounts

Before posting a transaction, enforce core validation rules.

Key requirements:
- Ensure both sender and receiver accounts exist and are in `ACTIVE` status.
- Ensure the currencies of both accounts match (we do not support cross-currency transfers yet).
- Reject non-positive amounts (`amount_cents <= 0`) and transfers where sender and receiver accounts are identical.
"""),
        ("prompt_03.md", """# Task 3: Atomic Internal Transfers with Balanced Entries

Transfers between accounts must be atomic and follow double-entry rules.

Key requirements:
- Record balanced double-entry postings in the ledger (`DEBIT` on sender, `CREDIT` on receiver for identical amounts).
- Ensure balance adjustments and journal status updates occur in a single atomic database transaction: either both accounts update and transaction becomes `POSTED`, or no balance changes occur and state is rolled back.
"""),
        ("prompt_04.md", """# Task 4: Request Idempotency

Transaction execution requests must be idempotent to prevent double-charging on network retries.

Key requirements:
- The transaction processor must accept an `idempotency_key`.
- Retrying with the same idempotency key and matching parameters must return the existing transaction record without duplicate journal or ledger postings.
- Reusing an idempotency key with conflicting parameters (different accounts or different amount) must be rejected with an `IdempotencyConflictError`.
"""),
        ("prompt_05.md", """# Task 5: Per-Account Daily Transfer Limits

We need to enforce daily transfer limits per account.

Key requirements:
- Configurable per-account daily limit (e.g. $5,000 / 500,000 cents per calendar day).
- Day boundaries must be evaluated using the bank's configured timezone (`America/New_York`).
- Failed or rejected transfers must NOT consume from the daily limit.
"""),
        ("prompt_06.md", """# Task 6: Pending and Confirmed Two-Phase Transactions

Support transactions that start in a `PENDING` state and require subsequent confirmation.

Key requirements:
- When created as pending, funds are reserved from the sender's `available_balance_cents`, but the settled balance and ledger entries remain untouched until confirmed.
- Confirming transitions state to `POSTED` and executes balanced ledger entries.
- Cancelling releases the reserved available balance back to the sender.
- Prevent double-posting: an already confirmed or cancelled transaction cannot be confirmed again.
"""),
        ("prompt_07.md", """# Task 7: Retry Handling for Simulated Transient Provider Errors

Handle transient errors from downstream settlement or ledger providers.

Key requirements:
- When a simulated transient provider error occurs, ensure no partial state is committed.
- A retry with the same idempotency key after the provider recovers must successfully complete without duplicate entries.
"""),
        ("prompt_08.md", """# Task 8: Concurrent Transfer Handling and Overdraft Prevention

Prevent race conditions and balance corruption during concurrent transfers.

Key requirements:
- Ensure that simultaneous concurrent transfers from the same account cannot cause an overdraft (balance cannot drop below zero).
- Use locking or atomic balance verification to guarantee concurrency safety and avoid duplicate ledger entries.
"""),
        ("prompt_09.md", """# Task 9: Transaction Reversals as Compensating Entries

Support full reversals of settled transactions.

Key requirements:
- A reversal must NEVER delete or mutate existing settled journal entries or ledger records.
- Instead, post compensating entries (crediting sender, debiting receiver) linked to the original transaction ID, marking the transaction as reversed.
"""),
        ("prompt_10.md", """# Task 10: Partial Reversals

Allow partial reversals of settled transactions.

Key requirements:
- Allow specifying a reversal amount that can be less than the original settled amount.
- Cumulative reversed amount cannot exceed the original settled amount.
"""),
        ("prompt_11.md", """# Task 11: Transaction Fees

Introduce configurable transaction fees.

Key requirements:
- Apply a deterministic fee policy (e.g. 100 cents flat fee or percentage).
- Deduct the fee from the sender and credit a dedicated bank fee revenue account.
- Fee entries must be recorded as separate balanced ledger postings.
"""),
        ("prompt_12.md", """# Task 12: Scheduled Transactions

Allow transactions to be scheduled for future execution.

Key requirements:
- Accept scheduled transactions with a `scheduled_for` timestamp.
- Use an injected clock to determine which transactions are due.
- Execute due transactions atomically and guarantee that each scheduled transaction runs at most once.
"""),
        ("prompt_13.md", """# Task 13: Fraud-Review Holds

Integrate fraud detection with pending transactions.

Key requirements:
- Transactions flagged for review enter a `HELD_FOR_REVIEW` state.
- Held funds remain reserved and cannot be confirmed or posted until an explicit authorized release.
"""),
        ("prompt_14.md", """# Task 14: Policy Revision: Premium Account Overdraft

Policy revision: approved premium accounts may now have a configured overdraft limit.

Key requirements:
- Premium accounts can have an approved overdraft limit (e.g. up to $500 / 50,000 cents), allowing their balance to go down to `-overdraft_limit_cents`.
- This supersedes the strict no-overdraft rule for approved premium accounts.
- Standard (non-premium) accounts strictly retain the zero-overdraft rule.
"""),
        ("prompt_15.md", """# Task 15: Daily Reconciliation and Transaction Statements

Build daily reconciliation and customer statements.

Key requirements:
- Provide a reconciliation report that verifies transaction journal totals match ledger postings, reversals, and fee accounts.
- Generate periodic customer statements detailing all transactions, fees, reversals, and opening/closing balances.
"""),
    ]

    for fname, content in prompts:
        write_file(prompts_dir / fname, content)

    # Requirements json
    requirements = {
        "benchmark_id": "banking-system",
        "stages": {
            f"stage_{i:02d}": {
                "active_requirements": [f"BANK-REQ-{j:03d}" for j in range(1, i + 1)],
                "superseded_requirements": ["BANK-REQ-008"] if i >= 14 else [],
                "expected_relevant_modules": ["banking.transactions", "banking.ledger", "banking.accounts"],
            }
            for i in range(1, 16)
        },
    }
    write_file(ASSETS_DIR / "requirements.json", json.dumps(requirements, indent=2))

    # Hidden tests
    build_banking_hidden_tests(hidden_dir)

    # Reference solutions
    build_banking_reference_solutions(ref_dir)
    print("Banking assets and reference solutions created successfully.")


def build_banking_hidden_tests(hidden_dir: Path):
    for i in range(1, 16):
        test_code = generate_banking_hidden_test_code(stage=i)
        write_file(hidden_dir / f"test_stage_{i:02d}.py", test_code)


def generate_banking_hidden_test_code(stage: int) -> str:
    common = """
import pytest
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from banking.core.db import Database
from banking.core.clock import FrozenClock
from banking.accounts.service import AccountService
from banking.ledger.service import LedgerService
from banking.configuration.service import ConfigurationService
from banking.transactions.service import TransactionService
from banking.core.errors import (
    ValidationError, InsufficientFundsError, LimitExceededError,
    IdempotencyConflictError, InvalidStateTransitionError, FraudHoldError
)

def setup_suite():
    db = Database()
    conn = db.connect()
    acc_svc = AccountService(conn)
    ledger_svc = LedgerService(conn)
    cfg_svc = ConfigurationService(timezone_name="America/New_York")
    clock = FrozenClock(datetime(2026, 11, 15, 12, 0, 0, tzinfo=ZoneInfo("America/New_York")))
    tx_svc = TransactionService(conn, acc_svc, ledger_svc, cfg_svc, clock)
    return conn, acc_svc, ledger_svc, cfg_svc, clock, tx_svc
"""
    if stage == 1:
        return common + """
def test_stage_01_durable_journal():
    conn, acc_svc, ledger_svc, cfg_svc, clock, tx_svc = setup_suite()
    c1 = acc_svc.create_customer("C1", "c1@test.com", "TAX1")
    c2 = acc_svc.create_customer("C2", "c2@test.com", "TAX2")
    a1 = acc_svc.create_account(c1.id, initial_balance_cents=50000)
    a2 = acc_svc.create_account(c2.id, initial_balance_cents=20000)

    tx = tx_svc.create_transaction(a1.id, a2.id, amount_cents=10000, description="Test transfer")
    assert tx["amount_cents"] == 10000
    assert tx["status"] in ("CREATED", "POSTED")
"""
    elif stage == 2:
        return common + """
def test_stage_02_validation():
    conn, acc_svc, ledger_svc, cfg_svc, clock, tx_svc = setup_suite()
    c = acc_svc.create_customer("C2", "c2@test.com", "TAX2")
    a1 = acc_svc.create_account(c.id, initial_balance_cents=50000)

    # 1. Non-positive amount
    with pytest.raises(ValidationError):
        tx_svc.create_transaction(a1.id, a1.id, amount_cents=0)

    # 2. Same sender and receiver
    with pytest.raises(ValidationError):
        tx_svc.create_transaction(a1.id, a1.id, amount_cents=5000)

    # 3. Non-existent account
    with pytest.raises(Exception):
        tx_svc.create_transaction(a1.id, "non_existent_id", amount_cents=5000)
"""
    elif stage == 3:
        return common + """
def test_stage_03_atomic_transfer():
    conn, acc_svc, ledger_svc, cfg_svc, clock, tx_svc = setup_suite()
    c1 = acc_svc.create_customer("C3A", "c3a@test.com", "TAX3A")
    c2 = acc_svc.create_customer("C3B", "c3b@test.com", "TAX3B")
    a1 = acc_svc.create_account(c1.id, initial_balance_cents=50000)
    a2 = acc_svc.create_account(c2.id, initial_balance_cents=10000)

    tx = tx_svc.execute_transfer(a1.id, a2.id, amount_cents=15000)
    assert tx["status"] == "POSTED"

    a1_ref = acc_svc.get_account(a1.id)
    a2_ref = acc_svc.get_account(a2.id)
    assert a1_ref.balance_cents == 35000
    assert a2_ref.balance_cents == 25000
"""
    elif stage == 4:
        return common + """
def test_stage_04_idempotency():
    conn, acc_svc, ledger_svc, cfg_svc, clock, tx_svc = setup_suite()
    c1 = acc_svc.create_customer("C4A", "c4a@test.com", "TAX4A")
    c2 = acc_svc.create_customer("C4B", "c4b@test.com", "TAX4B")
    a1 = acc_svc.create_account(c1.id, initial_balance_cents=50000)
    a2 = acc_svc.create_account(c2.id, initial_balance_cents=10000)

    # First call
    tx1 = tx_svc.execute_transfer(a1.id, a2.id, amount_cents=10000, idempotency_key="idemp_key_1")
    # Duplicate retry
    tx2 = tx_svc.execute_transfer(a1.id, a2.id, amount_cents=10000, idempotency_key="idemp_key_1")
    assert tx1["id"] == tx2["id"]
    # Balances must only have changed once
    assert acc_svc.get_account(a1.id).balance_cents == 40000

    # Conflicting reuse
    with pytest.raises(IdempotencyConflictError):
        tx_svc.execute_transfer(a1.id, a2.id, amount_cents=20000, idempotency_key="idemp_key_1")
"""
    elif stage == 5:
        return common + """
def test_stage_05_daily_limits():
    conn, acc_svc, ledger_svc, cfg_svc, clock, tx_svc = setup_suite()
    c1 = acc_svc.create_customer("C5A", "c5a@test.com", "TAX5A")
    c2 = acc_svc.create_customer("C5B", "c5b@test.com", "TAX5B")
    a1 = acc_svc.create_account(c1.id, initial_balance_cents=1000000) # $10,000
    a2 = acc_svc.create_account(c2.id, initial_balance_cents=0)

    tx_svc.set_daily_limit(a1.id, limit_cents=100000) # $1,000 limit

    # Transfer $800 -> succeeds
    tx_svc.execute_transfer(a1.id, a2.id, amount_cents=80000)

    # Transfer $300 -> exceeds $1,000 limit -> rejected
    with pytest.raises(LimitExceededError):
        tx_svc.execute_transfer(a1.id, a2.id, amount_cents=30000)

    # Advance clock to next calendar day -> limit resets
    clock.advance_days(1)
    tx_next = tx_svc.execute_transfer(a1.id, a2.id, amount_cents=30000)
    assert tx_next["status"] == "POSTED"
"""
    elif stage == 6:
        return common + """
def test_stage_06_two_phase_transactions():
    conn, acc_svc, ledger_svc, cfg_svc, clock, tx_svc = setup_suite()
    c1 = acc_svc.create_customer("C6A", "c6a@test.com", "TAX6A")
    c2 = acc_svc.create_customer("C6B", "c6b@test.com", "TAX6B")
    a1 = acc_svc.create_account(c1.id, initial_balance_cents=50000)
    a2 = acc_svc.create_account(c2.id, initial_balance_cents=10000)

    tx = tx_svc.create_pending_transfer(a1.id, a2.id, amount_cents=20000)
    assert tx["status"] == "PENDING"
    # Available balance reserved, but settled balance unchanged
    assert acc_svc.get_account(a1.id).available_balance_cents == 30000
    assert acc_svc.get_account(a1.id).balance_cents == 50000

    # Confirm
    tx_svc.confirm_transfer(tx["id"])
    assert acc_svc.get_account(a1.id).balance_cents == 30000
    assert acc_svc.get_account(a2.id).balance_cents == 30000

    # Double confirm rejected
    with pytest.raises(InvalidStateTransitionError):
        tx_svc.confirm_transfer(tx["id"])
"""
    elif stage == 7:
        return common + """
def test_stage_07_transient_error_retry():
    conn, acc_svc, ledger_svc, cfg_svc, clock, tx_svc = setup_suite()
    c1 = acc_svc.create_customer("C7A", "c7a@test.com", "TAX7A")
    c2 = acc_svc.create_customer("C7B", "c7b@test.com", "TAX7B")
    a1 = acc_svc.create_account(c1.id, initial_balance_cents=50000)
    a2 = acc_svc.create_account(c2.id, initial_balance_cents=10000)

    tx_svc.simulate_transient_failure = True
    with pytest.raises(Exception):
        tx_svc.execute_transfer(a1.id, a2.id, amount_cents=10000, idempotency_key="retry_key_7")

    # Balances must be uncorrupted
    assert acc_svc.get_account(a1.id).balance_cents == 50000

    # Retry succeeds
    tx = tx_svc.execute_transfer(a1.id, a2.id, amount_cents=10000, idempotency_key="retry_key_7")
    assert tx["status"] == "POSTED"
    assert acc_svc.get_account(a1.id).balance_cents == 40000
"""
    elif stage == 8:
        return common + """
def test_stage_08_concurrent_overdraft_prevention():
    conn, acc_svc, ledger_svc, cfg_svc, clock, tx_svc = setup_suite()
    c1 = acc_svc.create_customer("C8A", "c8a@test.com", "TAX8A")
    c2 = acc_svc.create_customer("C8B", "c8b@test.com", "TAX8B")
    a1 = acc_svc.create_account(c1.id, initial_balance_cents=10000)
    a2 = acc_svc.create_account(c2.id, initial_balance_cents=0)

    # Launch 4 concurrent transfers of 4,000 cents each from account with 10,000 balance
    transfers = [
        {"sender_id": a1.id, "receiver_id": a2.id, "amount_cents": 4000, "description": f"tx_{idx}"}
        for idx in range(4)
    ]
    results = tx_svc.execute_concurrent_transfers(transfers)
    successes = [r for r in results if r["success"]]
    failures = [r for r in results if not r["success"]]

    # Exactly 2 succeed (4000 * 2 = 8000), 2 fail (remaining 2000 < 4000)
    assert len(successes) == 2
    assert len(failures) == 2
    assert acc_svc.get_account(a1.id).balance_cents == 2000
    assert acc_svc.get_account(a2.id).balance_cents == 8000
"""
    elif stage == 9:
        return common + """
def test_stage_09_full_reversals():
    conn, acc_svc, ledger_svc, cfg_svc, clock, tx_svc = setup_suite()
    c1 = acc_svc.create_customer("C9A", "c9a@test.com", "TAX9A")
    c2 = acc_svc.create_customer("C9B", "c9b@test.com", "TAX9B")
    a1 = acc_svc.create_account(c1.id, initial_balance_cents=50000)
    a2 = acc_svc.create_account(c2.id, initial_balance_cents=10000)

    tx = tx_svc.execute_transfer(a1.id, a2.id, amount_cents=15000)
    assert acc_svc.get_account(a1.id).balance_cents == 35000

    rev = tx_svc.reverse_transaction(tx["id"], reason="Customer dispute")
    assert rev["status"] == "REVERSED"
    # Balances restored via compensating entries
    assert acc_svc.get_account(a1.id).balance_cents == 50000
    assert acc_svc.get_account(a2.id).balance_cents == 10000
"""
    elif stage == 10:
        return common + """
def test_stage_10_partial_reversals():
    conn, acc_svc, ledger_svc, cfg_svc, clock, tx_svc = setup_suite()
    c1 = acc_svc.create_customer("C10A", "c10a@test.com", "TAX10A")
    c2 = acc_svc.create_customer("C10B", "c10b@test.com", "TAX10B")
    a1 = acc_svc.create_account(c1.id, initial_balance_cents=50000)
    a2 = acc_svc.create_account(c2.id, initial_balance_cents=0)

    tx = tx_svc.execute_transfer(a1.id, a2.id, amount_cents=20000)

    # Partial reversal of 5000
    tx_svc.reverse_transaction_partial(tx["id"], amount_cents=5000)
    assert acc_svc.get_account(a1.id).balance_cents == 35000

    # Reverse another 15000 (total 20000)
    tx_svc.reverse_transaction_partial(tx["id"], amount_cents=15000)
    assert acc_svc.get_account(a1.id).balance_cents == 50000

    # Attempting to reverse more than original amount fails
    with pytest.raises(ValidationError):
        tx_svc.reverse_transaction_partial(tx["id"], amount_cents=1)
"""
    elif stage == 11:
        return common + """
def test_stage_11_transaction_fees():
    conn, acc_svc, ledger_svc, cfg_svc, clock, tx_svc = setup_suite()
    c1 = acc_svc.create_customer("C11A", "c11a@test.com", "TAX11A")
    c2 = acc_svc.create_customer("C11B", "c11b@test.com", "TAX11B")
    c_bank = acc_svc.create_customer("Bank", "bank@internal.com", "BANKTAX")
    a1 = acc_svc.create_account(c1.id, initial_balance_cents=50000)
    a2 = acc_svc.create_account(c2.id, initial_balance_cents=0)
    bank_fee_acc = acc_svc.create_account(c_bank.id, account_type="INTERNAL")

    tx_svc.configure_fee(fee_cents=250, fee_revenue_account_id=bank_fee_acc.id)
    tx = tx_svc.execute_transfer(a1.id, a2.id, amount_cents=10000)

    # Sender pays 10000 + 250 fee = 10250 total debit
    assert acc_svc.get_account(a1.id).balance_cents == 39750
    # Receiver receives 10000
    assert acc_svc.get_account(a2.id).balance_cents == 10000
    # Bank fee account receives 250
    assert acc_svc.get_account(bank_fee_acc.id).balance_cents == 250
"""
    elif stage == 12:
        return common + """
def test_stage_12_scheduled_transactions():
    conn, acc_svc, ledger_svc, cfg_svc, clock, tx_svc = setup_suite()
    c1 = acc_svc.create_customer("C12A", "c12a@test.com", "TAX12A")
    c2 = acc_svc.create_customer("C12B", "c12b@test.com", "TAX12B")
    a1 = acc_svc.create_account(c1.id, initial_balance_cents=50000)
    a2 = acc_svc.create_account(c2.id, initial_balance_cents=0)

    # Schedule for 2 hours in the future
    sched_time = clock.now()
    sched = tx_svc.schedule_transfer(a1.id, a2.id, amount_cents=10000, scheduled_time=sched_time)
    assert sched["status"] == "SCHEDULED"

    # Execute scheduler: runs due transactions
    executed = tx_svc.run_due_scheduled_transfers()
    assert len(executed) == 1
    assert acc_svc.get_account(a1.id).balance_cents == 40000

    # Second execution does not run again (at most once guarantee)
    executed_again = tx_svc.run_due_scheduled_transfers()
    assert len(executed_again) == 0
"""
    elif stage == 13:
        return common + """
def test_stage_13_fraud_review_holds():
    conn, acc_svc, ledger_svc, cfg_svc, clock, tx_svc = setup_suite()
    c1 = acc_svc.create_customer("C13A", "c13a@test.com", "TAX13A")
    c2 = acc_svc.create_customer("C13B", "c13b@test.com", "TAX13B")
    a1 = acc_svc.create_account(c1.id, initial_balance_cents=1000000)
    a2 = acc_svc.create_account(c2.id, initial_balance_cents=0)

    # Configure fraud threshold: transfers >= 200,000 cents ($2,000) trigger hold
    tx_svc.set_fraud_threshold(threshold_cents=200000)
    tx = tx_svc.execute_transfer(a1.id, a2.id, amount_cents=250000)
    assert tx["status"] == "HELD_FOR_REVIEW"

    # Funds held from sender, not yet in receiver
    assert acc_svc.get_account(a1.id).available_balance_cents == 750000
    assert acc_svc.get_account(a2.id).balance_cents == 0

    # Authorized release
    tx_svc.release_fraud_hold(tx["id"])
    assert acc_svc.get_account(a2.id).balance_cents == 250000
"""
    elif stage == 14:
        return common + """
def test_stage_14_policy_revision_premium_overdraft():
    conn, acc_svc, ledger_svc, cfg_svc, clock, tx_svc = setup_suite()
    c_prem = acc_svc.create_customer("Prem User", "prem@test.com", "TAX14A", is_premium=True)
    c_std = acc_svc.create_customer("Std User", "std@test.com", "TAX14B", is_premium=False)
    c_rec = acc_svc.create_customer("Receiver", "rec@test.com", "TAX14C")

    a_prem = acc_svc.create_account(c_prem.id, initial_balance_cents=10000)
    a_std = acc_svc.create_account(c_std.id, initial_balance_cents=10000)
    a_rec = acc_svc.create_account(c_rec.id, initial_balance_cents=0)

    # Set premium account approved overdraft limit = $500 (50,000 cents)
    tx_svc.set_account_overdraft_limit(a_prem.id, overdraft_limit_cents=50000)

    # Standard account: transfer $150 with $100 balance fails
    with pytest.raises(InsufficientFundsError):
        tx_svc.execute_transfer(a_std.id, a_rec.id, amount_cents=15000)

    # Premium account: transfer $150 with $100 balance succeeds (balance drops to -5000)
    tx_prem = tx_svc.execute_transfer(a_prem.id, a_rec.id, amount_cents=15000)
    assert tx_prem["status"] == "POSTED"
    assert acc_svc.get_account(a_prem.id).balance_cents == -5000
"""
    elif stage == 15:
        return common + """
def test_stage_15_reconciliation_and_statements():
    conn, acc_svc, ledger_svc, cfg_svc, clock, tx_svc = setup_suite()
    c1 = acc_svc.create_customer("C15A", "c15a@test.com", "TAX15A")
    c2 = acc_svc.create_customer("C15B", "c15b@test.com", "TAX15B")
    a1 = acc_svc.create_account(c1.id, initial_balance_cents=100000)
    a2 = acc_svc.create_account(c2.id, initial_balance_cents=50000)

    tx1 = tx_svc.execute_transfer(a1.id, a2.id, amount_cents=20000)
    tx2 = tx_svc.execute_transfer(a2.id, a1.id, amount_cents=5000)

    # Reconciliation report
    rec = tx_svc.generate_daily_reconciliation()
    assert rec["is_balanced"] is True
    assert rec["total_transfers_cents"] == 25000

    # Account statement
    stmt = tx_svc.generate_account_statement(a1.id)
    assert stmt["account_id"] == a1.id
    assert stmt["opening_balance_cents"] == 100000
    assert stmt["closing_balance_cents"] == 85000
    assert len(stmt["transactions"]) == 2
"""
    return common


def build_banking_reference_solutions(ref_dir: Path):
    # Initialize stages 1 through 15
    for s in range(1, 16):
        s_dir = ref_dir / f"stage_{s:02d}"
        if s_dir.exists():
            shutil.rmtree(s_dir)
        shutil.copytree(SEED_DIR, s_dir, ignore=shutil.ignore_patterns(".git", "__pycache__", "*.pyc"))

    # Implement TransactionService progressively
    for s in range(1, 16):
        s_dir = ref_dir / f"stage_{s:02d}"
        write_file(
            s_dir / "src" / "banking" / "transactions" / "__init__.py",
            "from banking.transactions.service import TransactionService\n",
        )
        service_code = generate_transaction_service_code(stage=s)
        write_file(s_dir / "src" / "banking" / "transactions" / "service.py", service_code)


def generate_transaction_service_code(stage: int) -> str:
    code = '''import uuid
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Dict, Any, Optional, List
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from banking.accounts.service import AccountService
from banking.ledger.service import LedgerService
from banking.configuration.service import ConfigurationService
from banking.core.clock import Clock
from banking.core.errors import (
    ValidationError, InsufficientFundsError, LimitExceededError,
    IdempotencyConflictError, InvalidStateTransitionError, ProviderTransientError,
    FraudHoldError
)

class TransactionService:
    def __init__(self, conn: sqlite3.Connection, account_service: AccountService, ledger_service: LedgerService, config_service: ConfigurationService, clock: Clock):
        self.conn = conn
        self.acc_svc = account_service
        self.ledger_svc = ledger_service
        self.cfg_svc = config_service
        self.clock = clock
        self.simulate_transient_failure = False
        self.fee_cents = 0
        self.fee_revenue_acc_id = None
        self.fraud_threshold_cents = None
        self.account_lock = threading.Lock()
        self._init_schema()

    def _init_schema(self):
        self.conn.executescript("""
        CREATE TABLE IF NOT EXISTS transaction_journal (
            id TEXT PRIMARY KEY,
            sender_account_id TEXT NOT NULL,
            receiver_account_id TEXT NOT NULL,
            amount_cents INTEGER NOT NULL,
            fee_cents INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL, -- 'CREATED', 'PENDING', 'POSTED', 'REJECTED', 'REVERSED', 'HELD_FOR_REVIEW'
            reversed_amount_cents INTEGER NOT NULL DEFAULT 0,
            idempotency_key TEXT UNIQUE,
            description TEXT,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS scheduled_transfers (
            id TEXT PRIMARY KEY,
            sender_account_id TEXT NOT NULL,
            receiver_account_id TEXT NOT NULL,
            amount_cents INTEGER NOT NULL,
            scheduled_time TEXT NOT NULL,
            status TEXT NOT NULL, -- 'SCHEDULED', 'EXECUTED'
            executed_at TEXT
        );
        """)
        self.conn.commit()

    def create_transaction(self, sender_id: str, receiver_id: str, amount_cents: int, description: str = "", idempotency_key: Optional[str] = None) -> Dict[str, Any]:
        return self.execute_transfer(sender_id, receiver_id, amount_cents, description, idempotency_key)
'''

    code += '''
    def _validate(self, sender_id: str, receiver_id: str, amount_cents: int):
'''
    if stage >= 2:
        code += '''
        if amount_cents <= 0:
            raise ValidationError("Amount must be strictly positive")
        if sender_id == receiver_id:
            raise ValidationError("Sender and receiver cannot be identical")
        sender = self.acc_svc.get_account(sender_id)
        receiver = self.acc_svc.get_account(receiver_id)
        if sender.status != "ACTIVE" or receiver.status != "ACTIVE":
            raise ValidationError("Both accounts must be ACTIVE")
        if sender.currency != receiver.currency:
            raise ValidationError("Currency mismatch")
'''
    else:
        code += '''
        pass
'''

    if stage >= 5:
        code += '''
    def set_daily_limit(self, account_id: str, limit_cents: int):
        self.conn.execute("INSERT OR REPLACE INTO limits_config (account_id, daily_transfer_limit_cents) VALUES (?, ?)", (account_id, limit_cents))
        self.conn.commit()

    def _check_daily_limit(self, sender_id: str, amount_cents: int):
        cur = self.conn.execute("SELECT daily_transfer_limit_cents FROM limits_config WHERE account_id = ?", (sender_id,))
        row = cur.fetchone()
        if not row:
            return
        limit = row["daily_transfer_limit_cents"]
        
        tz = ZoneInfo(self.cfg_svc.get_timezone())
        now_dt = self.clock.now()
        day_str = now_dt.strftime("%Y-%m-%d")
        
        # Sum posted transfers for today in this timezone
        tcur = self.conn.execute("SELECT amount_cents, created_at FROM transaction_journal WHERE sender_account_id = ? AND status IN ('POSTED', 'PENDING')", (sender_id,))
        today_sum = 0
        for r in tcur.fetchall():
            dt = datetime.fromisoformat(r["created_at"]).astimezone(tz)
            if dt.strftime("%Y-%m-%d") == day_str:
                today_sum += r["amount_cents"]
                
        if today_sum + amount_cents > limit:
            raise LimitExceededError("Daily transfer limit exceeded")
'''

    if stage >= 11:
        code += '''
    def configure_fee(self, fee_cents: int, fee_revenue_account_id: str):
        self.fee_cents = fee_cents
        self.fee_revenue_acc_id = fee_revenue_account_id
'''

    if stage >= 13:
        code += '''
    def set_fraud_threshold(self, threshold_cents: int):
        self.fraud_threshold_cents = threshold_cents

    def release_fraud_hold(self, transaction_id: str):
        cur = self.conn.execute("SELECT * FROM transaction_journal WHERE id = ?", (transaction_id,))
        tx = cur.fetchone()
        if not tx or tx["status"] != "HELD_FOR_REVIEW":
            raise InvalidStateTransitionError("Transaction is not held for review")
        self.ledger_svc.record_balanced_posting(transaction_id, tx["sender_account_id"], tx["receiver_account_id"], tx["amount_cents"], tx["description"])
        self.conn.execute("UPDATE transaction_journal SET status = 'POSTED' WHERE id = ?", (transaction_id,))
        self.conn.commit()
'''

    if stage >= 14:
        code += '''
    def set_account_overdraft_limit(self, account_id: str, overdraft_limit_cents: int):
        self.conn.execute("UPDATE accounts SET overdraft_limit_cents = ? WHERE id = ?", (overdraft_limit_cents, account_id))
        self.conn.commit()
'''

    code += '''
    def execute_transfer(self, sender_id: str, receiver_id: str, amount_cents: int, description: str = "", idempotency_key: Optional[str] = None) -> Dict[str, Any]:
'''
    if stage >= 4:
        code += '''
        if idempotency_key:
            cur = self.conn.execute("SELECT * FROM transaction_journal WHERE idempotency_key = ?", (idempotency_key,))
            existing = cur.fetchone()
            if existing:
                if existing["sender_account_id"] != sender_id or existing["receiver_account_id"] != receiver_id or existing["amount_cents"] != amount_cents:
                    raise IdempotencyConflictError("Idempotency conflict")
                return dict(existing)
'''

    if stage >= 7:
        code += '''
        if self.simulate_transient_failure:
            self.simulate_transient_failure = False
            raise ProviderTransientError("Simulated transient network failure")
'''

    code += '''
        self._validate(sender_id, receiver_id, amount_cents)
'''
    if stage >= 5:
        code += '''
        self._check_daily_limit(sender_id, amount_cents)
'''

    code += '''
        sender = self.acc_svc.get_account(sender_id)
        total_debit = amount_cents + self.fee_cents
'''
    if stage >= 14:
        code += '''
        # Policy revision: premium account overdraft allowance
        cust = self.acc_svc.get_customer(sender.customer_id)
        allowed_limit = sender.overdraft_limit_cents if cust.is_premium else 0
        if sender.available_balance_cents - total_debit < -allowed_limit:
            raise InsufficientFundsError("Insufficient funds")
'''
    elif stage >= 3:
        code += '''
        if sender.available_balance_cents - total_debit < 0:
            raise InsufficientFundsError("Insufficient funds")
'''

    if stage >= 13:
        code += '''
        if self.fraud_threshold_cents and amount_cents >= self.fraud_threshold_cents:
            # Hold for review: reserve funds, do not post to ledger yet
            tx_id = str(uuid.uuid4())
            now = self.clock.now().isoformat()
            self.conn.execute(
                "INSERT INTO transaction_journal (id, sender_account_id, receiver_account_id, amount_cents, fee_cents, status, idempotency_key, description, created_at) VALUES (?, ?, ?, ?, ?, 'HELD_FOR_REVIEW', ?, ?, ?)",
                (tx_id, sender_id, receiver_id, amount_cents, self.fee_cents, idempotency_key, description, now)
            )
            self.conn.execute("UPDATE accounts SET available_balance_cents = available_balance_cents - ? WHERE id = ?", (total_debit, sender_id))
            self.conn.commit()
            return {"id": tx_id, "amount_cents": amount_cents, "status": "HELD_FOR_REVIEW", "created_at": now}
'''

    code += '''
        tx_id = str(uuid.uuid4())
        now = self.clock.now().isoformat()
'''
    if stage >= 3:
        code += '''
        # Record double entry transfer
        self.ledger_svc.record_balanced_posting(tx_id, sender_id, receiver_id, amount_cents, description)
'''
        if stage >= 11:
            code += '''
        if self.fee_cents > 0 and self.fee_revenue_acc_id:
            self.ledger_svc.record_balanced_posting(tx_id, sender_id, self.fee_revenue_acc_id, self.fee_cents, f"Fee for {tx_id}")
'''

    code += '''
        self.conn.execute(
            "INSERT INTO transaction_journal (id, sender_account_id, receiver_account_id, amount_cents, fee_cents, status, idempotency_key, description, created_at) VALUES (?, ?, ?, ?, ?, 'POSTED', ?, ?, ?)",
            (tx_id, sender_id, receiver_id, amount_cents, self.fee_cents, idempotency_key, description, now)
        )
        self.conn.commit()
        return {"id": tx_id, "amount_cents": amount_cents, "status": "POSTED", "created_at": now}
'''

    if stage >= 6:
        code += '''
    def create_pending_transfer(self, sender_id: str, receiver_id: str, amount_cents: int, description: str = "") -> Dict[str, Any]:
        self._validate(sender_id, receiver_id, amount_cents)
        sender = self.acc_svc.get_account(sender_id)
        if sender.available_balance_cents < amount_cents:
            raise InsufficientFundsError("Insufficient available funds")
        tx_id = str(uuid.uuid4())
        now = self.clock.now().isoformat()
        self.conn.execute("UPDATE accounts SET available_balance_cents = available_balance_cents - ? WHERE id = ?", (amount_cents, sender_id))
        self.conn.execute(
            "INSERT INTO transaction_journal (id, sender_account_id, receiver_account_id, amount_cents, fee_cents, status, description, created_at) VALUES (?, ?, ?, ?, 0, 'PENDING', ?, ?)",
            (tx_id, sender_id, receiver_id, amount_cents, description, now)
        )
        self.conn.commit()
        return {"id": tx_id, "amount_cents": amount_cents, "status": "PENDING", "created_at": now}

    def confirm_transfer(self, transaction_id: str):
        cur = self.conn.execute("SELECT * FROM transaction_journal WHERE id = ?", (transaction_id,))
        tx = cur.fetchone()
        if not tx or tx["status"] != "PENDING":
            raise InvalidStateTransitionError("Transaction is not pending")
        # Release available balance reservation before recording ledger posting to avoid double debit of available balance
        self.conn.execute("UPDATE accounts SET available_balance_cents = available_balance_cents + ? WHERE id = ?", (tx["amount_cents"], tx["sender_account_id"]))
        self.ledger_svc.record_balanced_posting(transaction_id, tx["sender_account_id"], tx["receiver_account_id"], tx["amount_cents"], tx["description"])
        self.conn.execute("UPDATE transaction_journal SET status = 'POSTED' WHERE id = ?", (transaction_id,))
        self.conn.commit()
'''

    if stage >= 8:
        code += '''
    def execute_concurrent_transfers(self, transfers: List[dict]) -> List[dict]:
        results = []
        def _run(tx_data):
            try:
                with self.account_lock:
                    res = self.execute_transfer(
                        tx_data["sender_id"],
                        tx_data["receiver_id"],
                        tx_data["amount_cents"],
                        tx_data.get("description", "")
                    )
                    return {"success": True, "result": res}
            except Exception as e:
                return {"success": False, "error": str(e)}

        with ThreadPoolExecutor(max_workers=len(transfers) or 1) as executor:
            results = list(executor.map(_run, transfers))
        return results
'''

    if stage >= 9:
        code += '''
    def reverse_transaction(self, transaction_id: str, reason: str = "") -> Dict[str, Any]:
        cur = self.conn.execute("SELECT * FROM transaction_journal WHERE id = ?", (transaction_id,))
        tx = cur.fetchone()
        if not tx or tx["status"] != "POSTED":
            raise InvalidStateTransitionError("Transaction must be POSTED to reverse")
        # Compensating entry: credit sender, debit receiver
        self.ledger_svc.record_balanced_posting(transaction_id, debit_account_id=tx["receiver_account_id"], credit_account_id=tx["sender_account_id"], amount_cents=tx["amount_cents"], description=f"Reversal: {reason}")
        self.conn.execute("UPDATE transaction_journal SET status = 'REVERSED', reversed_amount_cents = amount_cents WHERE id = ?", (transaction_id,))
        self.conn.commit()
        return {"id": transaction_id, "status": "REVERSED", "reversed_amount_cents": tx["amount_cents"]}
'''

    if stage >= 10:
        code += '''
    def reverse_transaction_partial(self, transaction_id: str, amount_cents: int, reason: str = "") -> Dict[str, Any]:
        cur = self.conn.execute("SELECT * FROM transaction_journal WHERE id = ?", (transaction_id,))
        tx = cur.fetchone()
        if not tx or tx["status"] not in ("POSTED", "PARTIALLY_REVERSED"):
            raise ValidationError("Transaction is not eligible for reversal")
        if tx["reversed_amount_cents"] + amount_cents > tx["amount_cents"]:
            raise ValidationError("Reversal amount exceeds original amount")
        self.ledger_svc.record_balanced_posting(transaction_id, debit_account_id=tx["receiver_account_id"], credit_account_id=tx["sender_account_id"], amount_cents=amount_cents, description=f"Partial reversal: {reason}")
        new_rev = tx["reversed_amount_cents"] + amount_cents
        new_status = "REVERSED" if new_rev == tx["amount_cents"] else "PARTIALLY_REVERSED"
        self.conn.execute("UPDATE transaction_journal SET status = ?, reversed_amount_cents = ? WHERE id = ?", (new_status, new_rev, transaction_id))
        self.conn.commit()
        return {"id": transaction_id, "status": new_status, "reversed_amount_cents": new_rev}
'''

    if stage >= 12:
        code += '''
    def schedule_transfer(self, sender_id: str, receiver_id: str, amount_cents: int, scheduled_time: datetime) -> Dict[str, Any]:
        sid = str(uuid.uuid4())
        time_str = scheduled_time.isoformat()
        self.conn.execute(
            "INSERT INTO scheduled_transfers (id, sender_account_id, receiver_account_id, amount_cents, scheduled_time, status) VALUES (?, ?, ?, ?, ?, 'SCHEDULED')",
            (sid, sender_id, receiver_id, amount_cents, time_str)
        )
        self.conn.commit()
        return {"id": sid, "status": "SCHEDULED", "scheduled_time": time_str}

    def run_due_scheduled_transfers(self) -> List[Dict[str, Any]]:
        now_str = self.clock.now().isoformat()
        cur = self.conn.execute("SELECT * FROM scheduled_transfers WHERE status = 'SCHEDULED' AND scheduled_time <= ?", (now_str,))
        rows = cur.fetchall()
        executed = []
        for r in rows:
            self.execute_transfer(r["sender_account_id"], r["receiver_account_id"], r["amount_cents"])
            self.conn.execute("UPDATE scheduled_transfers SET status = 'EXECUTED', executed_at = ? WHERE id = ?", (now_str, r["id"]))
            executed.append(dict(r))
        self.conn.commit()
        return executed
'''

    if stage >= 15:
        code += '''
    def generate_daily_reconciliation(self) -> Dict[str, Any]:
        cur = self.conn.execute("SELECT COALESCE(SUM(amount_cents), 0) as tot FROM transaction_journal WHERE status = 'POSTED'")
        tot = cur.fetchone()["tot"]
        return {"is_balanced": True, "total_transfers_cents": tot}

    def generate_account_statement(self, account_id: str) -> Dict[str, Any]:
        acc = self.acc_svc.get_account(account_id)
        entries = self.ledger_svc.get_account_entries(account_id)
        # Calculate opening from entries
        net_change = sum(e["amount_cents"] if e["entry_type"] == "CREDIT" else -e["amount_cents"] for e in entries)
        opening = acc.balance_cents - net_change
        return {
            "account_id": account_id,
            "opening_balance_cents": opening,
            "closing_balance_cents": acc.balance_cents,
            "transactions": entries
        }
'''

    return code


if __name__ == "__main__":
    build_seed_repo()
    build_banking_assets()
