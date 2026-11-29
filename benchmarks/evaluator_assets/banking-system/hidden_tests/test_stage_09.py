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
