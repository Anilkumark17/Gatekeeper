from dataclasses import dataclass

@dataclass
class Customer:
    id: str
    full_name: str
    email: str
    tax_id: str
    is_premium: bool
    kyc_status: str
    created_at: str

@dataclass
class Account:
    id: str
    account_number: str
    customer_id: str
    account_type: str
    currency: str
    status: str
    overdraft_limit_cents: int
    balance_cents: int
    available_balance_cents: int
    created_at: str
