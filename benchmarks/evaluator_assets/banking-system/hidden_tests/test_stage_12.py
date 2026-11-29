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
