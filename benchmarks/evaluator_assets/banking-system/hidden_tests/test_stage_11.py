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
