import uuid
import sqlite3
from typing import List, Optional
from ecommerce.catalog.models import Category, Product
from ecommerce.core.errors import NotFoundError, ValidationError

class CatalogService:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def create_category(self, name: str, slug: str) -> Category:
        cid = str(uuid.uuid4())
        self.conn.execute("INSERT INTO catalog_categories (id, name, slug) VALUES (?, ?, ?)", (cid, name, slug))
        self.conn.commit()
        return Category(cid, name, slug)

    def create_product(self, category_id: str, name: str, sku: str, price_cents: int, desc: str = None) -> Product:
        if price_cents < 0:
            raise ValidationError("Price cannot be negative")
        pid = str(uuid.uuid4())
        self.conn.execute(
            "INSERT INTO catalog_products (id, category_id, name, sku, description, price_cents, is_active) VALUES (?, ?, ?, ?, ?, ?, 1)",
            (pid, category_id, name, sku, desc, price_cents)
        )
        self.conn.execute("INSERT INTO inventory (product_id, stock_on_hand, stock_reserved) VALUES (?, 0, 0)", (pid,))
        self.conn.commit()
        return Product(pid, category_id, name, sku, price_cents, desc, True)

    def get_product(self, product_id: str) -> Product:
        cur = self.conn.execute("SELECT id, category_id, name, sku, description, price_cents, is_active FROM catalog_products WHERE id = ?", (product_id,))
        row = cur.fetchone()
        if not row:
            raise NotFoundError(f"Product {product_id} not found")
        return Product(row["id"], row["category_id"], row["name"], row["sku"], row["price_cents"], row["description"], bool(row["is_active"]))
