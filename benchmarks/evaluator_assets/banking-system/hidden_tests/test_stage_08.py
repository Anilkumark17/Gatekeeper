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
