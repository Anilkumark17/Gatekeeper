import uuid
import sqlite3

class SupplierService:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def add_supplier(self, name: str, email: str, phone: str) -> str:
        s_id = str(uuid.uuid4())
        self.conn.execute(
            "INSERT INTO suppliers (id, name, contact_email, phone) VALUES (?, ?, ?, ?)",
            (s_id, name, email, phone)
        )
        self.conn.commit()
        return s_id
