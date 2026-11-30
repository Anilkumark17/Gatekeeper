from dataclasses import dataclass

@dataclass
class Customer:
    id: str
    email: str
    full_name: str
    membership_tier: str # 'STANDARD' or 'PREMIUM'
    created_at: str
