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
