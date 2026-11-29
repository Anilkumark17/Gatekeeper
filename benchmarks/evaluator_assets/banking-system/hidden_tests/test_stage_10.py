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
