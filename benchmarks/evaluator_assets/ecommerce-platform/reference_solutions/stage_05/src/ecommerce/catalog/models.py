from dataclasses import dataclass
from typing import Optional

@dataclass
class Category:
    id: str
    name: str
    slug: str

@dataclass
class Product:
    id: str
    category_id: str
    name: str
    sku: str
    price_cents: int
    description: Optional[str] = None
    is_active: bool = True
