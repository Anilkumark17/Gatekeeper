import sqlite3
from ecommerce.core.errors import ValidationError, NotFoundError

class InventoryService:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def set_stock(self, product_id: str, quantity: int):
        self.conn.execute("UPDATE inventory SET stock_on_hand = ? WHERE product_id = ?", (quantity, product_id))
        self.conn.commit()

    def restock(self, product_id: str, quantity: int):
        if quantity <= 0:
            raise ValidationError("Restock quantity must be positive")
        self.conn.execute("UPDATE inventory SET stock_on_hand = stock_on_hand + ? WHERE product_id = ?", (quantity, product_id))
        self.conn.commit()

    def get_stock(self, product_id: str) -> int:
        cur = self.conn.execute("SELECT stock_on_hand FROM inventory WHERE product_id = ?", (product_id,))
        row = cur.fetchone()
        if not row:
            raise NotFoundError(f"Inventory for {product_id} not found")
        return row["stock_on_hand"]
