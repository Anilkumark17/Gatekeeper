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
