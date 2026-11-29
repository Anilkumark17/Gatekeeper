import pytest
from banking.core.db import Database
from banking.accounts.service import AccountService
from banking.ledger.service import LedgerService

def test_accounts_and_ledger():
    db = Database()
    conn = db.connect()
    acc_svc = AccountService(conn)
    ledger_svc = LedgerService(conn)

    cust = acc_svc.create_customer("John Doe", "john@example.com", "TAX-12345")
    a1 = acc_svc.create_account(cust.id, "CHECKING", "USD", initial_balance_cents=100000) # $1000
    a2 = acc_svc.create_account(cust.id, "SAVINGS", "USD", initial_balance_cents=20000)   # $200

    assert a1.balance_cents == 100000
    assert a2.balance_cents == 20000

    # Transfer $100 via ledger
    ledger_svc.record_balanced_posting("tx_001", debit_account_id=a1.id, credit_account_id=a2.id, amount_cents=10000, description="Transfer to savings")
    
    a1_refreshed = acc_svc.get_account(a1.id)
    a2_refreshed = acc_svc.get_account(a2.id)

    assert a1_refreshed.balance_cents == 90000
    assert a2_refreshed.balance_cents == 30000

    entries_a1 = ledger_svc.get_account_entries(a1.id)
    assert len(entries_a1) == 1
    assert entries_a1[0]["entry_type"] == "DEBIT"
