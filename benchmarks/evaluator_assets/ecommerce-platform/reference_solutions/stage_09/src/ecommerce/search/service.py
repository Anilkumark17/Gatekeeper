import sqlite3
from typing import List
from ecommerce.catalog.models import Product

class SearchService:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def search_products(self, query: str) -> List[Product]:
        cur = self.conn.execute(
            "SELECT id, category_id, name, sku, description, price_cents, is_active FROM catalog_products WHERE name LIKE ? OR description LIKE ?",
            (f"%{query}%", f"%{query}%")
        )
        return [Product(r["id"], r["category_id"], r["name"], r["sku"], r["price_cents"], r["description"], bool(r["is_active"])) for r in cur.fetchall()]
