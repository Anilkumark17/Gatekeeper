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
