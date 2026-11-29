import uuid
import sqlite3
from datetime import datetime

class ShiftService:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def clock_in(self, staff_id: str, dt_str: str) -> str:
        shift_id = str(uuid.uuid4())
        self.conn.execute(
            "INSERT INTO shifts (id, staff_id, start_time, clock_in) VALUES (?, ?, ?, ?)",
            (shift_id, staff_id, dt_str, dt_str)
        )
        self.conn.commit()
        return shift_id

    def clock_out(self, shift_id: str, dt_str: str):
        self.conn.execute(
            "UPDATE shifts SET end_time = ?, clock_out = ? WHERE id = ?",
            (dt_str, dt_str, shift_id)
        )
        self.conn.commit()
