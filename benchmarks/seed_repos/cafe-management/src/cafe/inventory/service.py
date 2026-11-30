import uuid
import sqlite3

class InventoryService:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def add_item(self, name: str, unit: str, stock: float = 0.0, reorder: float = 5.0) -> str:
        item_id = str(uuid.uuid4())
        self.conn.execute(
            "INSERT INTO inventory_items (id, name, unit, stock_quantity, reorder_threshold) VALUES (?, ?, ?, ?, ?)",
            (item_id, name, unit, stock, reorder)
        )
        self.conn.commit()
        return item_id

    def deduct_stock(self, item_id: str, amount: float):
        self.conn.execute(
            "UPDATE inventory_items SET stock_quantity = stock_quantity - ? WHERE id = ?",
            (amount, item_id)
        )
        self.conn.commit()
