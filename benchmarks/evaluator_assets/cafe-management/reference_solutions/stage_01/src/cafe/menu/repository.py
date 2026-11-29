import sqlite3
from typing import List, Optional
from cafe.menu.models import MenuCategory, MenuItem, MenuModifier

class MenuRepository:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def add_category(self, cat: MenuCategory):
        self.conn.execute(
            "INSERT INTO menu_categories (id, name, display_order) VALUES (?, ?, ?)",
            (cat.id, cat.name, cat.display_order)
        )
        self.conn.commit()

    def get_category(self, cat_id: str) -> Optional[MenuCategory]:
        cur = self.conn.execute("SELECT id, name, display_order FROM menu_categories WHERE id = ?", (cat_id,))
        row = cur.fetchone()
        if not row:
            return None
        return MenuCategory(row["id"], row["name"], row["display_order"])

    def add_item(self, item: MenuItem):
        self.conn.execute(
            "INSERT INTO menu_items (id, category_id, name, price_cents, is_available, tax_rate_id) VALUES (?, ?, ?, ?, ?, ?)",
            (item.id, item.category_id, item.name, item.price_cents, 1 if item.is_available else 0, item.tax_rate_id)
        )
        self.conn.commit()

    def get_item(self, item_id: str) -> Optional[MenuItem]:
        cur = self.conn.execute("SELECT id, category_id, name, price_cents, is_available, tax_rate_id FROM menu_items WHERE id = ?", (item_id,))
        row = cur.fetchone()
        if not row:
            return None
        return MenuItem(row["id"], row["category_id"], row["name"], row["price_cents"], bool(row["is_available"]), row["tax_rate_id"])

    def list_available_items(self) -> List[MenuItem]:
        cur = self.conn.execute("SELECT id, category_id, name, price_cents, is_available, tax_rate_id FROM menu_items WHERE is_available = 1")
        return [MenuItem(r["id"], r["category_id"], r["name"], r["price_cents"], bool(r["is_available"]), r["tax_rate_id"]) for r in cur.fetchall()]
