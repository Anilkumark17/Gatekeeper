import uuid
import sqlite3

class ReservationService:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def make_reservation(self, name: str, phone: str, party_size: int, time_iso: str, table_id: str = None) -> str:
        res_id = str(uuid.uuid4())
        self.conn.execute(
            "INSERT INTO reservations (id, customer_name, customer_phone, party_size, reservation_time, table_id, status) VALUES (?, ?, ?, ?, ?, ?, 'confirmed')",
            (res_id, name, phone, party_size, time_iso, table_id)
        )
        self.conn.commit()
        return res_id
