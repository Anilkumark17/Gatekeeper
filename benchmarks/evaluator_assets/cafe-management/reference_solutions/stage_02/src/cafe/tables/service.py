import uuid
import sqlite3
from typing import Optional

class TableService:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def create_table(self, table_number: int, capacity: int) -> str:
        table_id = str(uuid.uuid4())
        self.conn.execute(
            "INSERT INTO tables (id, table_number, capacity, status) VALUES (?, ?, ?, 'vacant')",
            (table_id, table_number, capacity)
        )
        self.conn.commit()
        return table_id

    def set_status(self, table_id: str, status: str):
        self.conn.execute("UPDATE tables SET status = ? WHERE id = ?", (status, table_id))
        self.conn.commit()
