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
