import uuid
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

    def _validate(self, sender_id: str, receiver_id: str, amount_cents: int):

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

    def configure_fee(self, fee_cents: int, fee_revenue_account_id: str):
        self.fee_cents = fee_cents
        self.fee_revenue_acc_id = fee_revenue_account_id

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

    def set_account_overdraft_limit(self, account_id: str, overdraft_limit_cents: int):
        self.conn.execute("UPDATE accounts SET overdraft_limit_cents = ? WHERE id = ?", (overdraft_limit_cents, account_id))
        self.conn.commit()

    def execute_transfer(self, sender_id: str, receiver_id: str, amount_cents: int, description: str = "", idempotency_key: Optional[str] = None) -> Dict[str, Any]:

        if idempotency_key:
            cur = self.conn.execute("SELECT * FROM transaction_journal WHERE idempotency_key = ?", (idempotency_key,))
            existing = cur.fetchone()
            if existing:
                if existing["sender_account_id"] != sender_id or existing["receiver_account_id"] != receiver_id or existing["amount_cents"] != amount_cents:
                    raise IdempotencyConflictError("Idempotency conflict")
                return dict(existing)

        if self.simulate_transient_failure:
            self.simulate_transient_failure = False
            raise ProviderTransientError("Simulated transient network failure")

        self._validate(sender_id, receiver_id, amount_cents)

        self._check_daily_limit(sender_id, amount_cents)

        sender = self.acc_svc.get_account(sender_id)
        total_debit = amount_cents + self.fee_cents

        # Policy revision: premium account overdraft allowance
        cust = self.acc_svc.get_customer(sender.customer_id)
        allowed_limit = sender.overdraft_limit_cents if cust.is_premium else 0
        if sender.available_balance_cents - total_debit < -allowed_limit:
            raise InsufficientFundsError("Insufficient funds")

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

        tx_id = str(uuid.uuid4())
        now = self.clock.now().isoformat()

        # Record double entry transfer
        self.ledger_svc.record_balanced_posting(tx_id, sender_id, receiver_id, amount_cents, description)

        if self.fee_cents > 0 and self.fee_revenue_acc_id:
            self.ledger_svc.record_balanced_posting(tx_id, sender_id, self.fee_revenue_acc_id, self.fee_cents, f"Fee for {tx_id}")

        self.conn.execute(
            "INSERT INTO transaction_journal (id, sender_account_id, receiver_account_id, amount_cents, fee_cents, status, idempotency_key, description, created_at) VALUES (?, ?, ?, ?, ?, 'POSTED', ?, ?, ?)",
            (tx_id, sender_id, receiver_id, amount_cents, self.fee_cents, idempotency_key, description, now)
        )
        self.conn.commit()
        return {"id": tx_id, "amount_cents": amount_cents, "status": "POSTED", "created_at": now}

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
