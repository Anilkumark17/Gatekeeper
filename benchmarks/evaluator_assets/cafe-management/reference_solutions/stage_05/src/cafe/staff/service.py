import uuid
import sqlite3
from typing import Optional
from cafe.staff.models import StaffMember
from cafe.core.errors import NotFoundError, ValidationError

class StaffService:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def register_staff(self, name: str, role: str, hourly_rate_cents: int, pin_code: str = "1234") -> StaffMember:
        if hourly_rate_cents < 0:
            raise ValidationError("Hourly rate cannot be negative")
        staff_id = str(uuid.uuid4())
        staff = StaffMember(id=staff_id, name=name, role=role, hourly_rate_cents=hourly_rate_cents, is_active=True, pin_code=pin_code)
        self.conn.execute(
            "INSERT INTO staff (id, name, role, hourly_rate_cents, is_active, pin_code) VALUES (?, ?, ?, ?, ?, ?)",
            (staff.id, staff.name, staff.role, staff.hourly_rate_cents, 1, staff.pin_code)
        )
        self.conn.commit()
        return staff

    def get_staff(self, staff_id: str) -> Optional[StaffMember]:
        cur = self.conn.execute("SELECT id, name, role, hourly_rate_cents, is_active, pin_code FROM staff WHERE id = ?", (staff_id,))
        row = cur.fetchone()
        if not row:
            return None
        return StaffMember(row["id"], row["name"], row["role"], row["hourly_rate_cents"], bool(row["is_active"]), row["pin_code"])

    def verify_active_staff(self, staff_id: str) -> bool:
        staff = self.get_staff(staff_id)
        return staff is not None and staff.is_active

    def deactivate_staff(self, staff_id: str):
        self.conn.execute("UPDATE staff SET is_active = 0 WHERE id = ?", (staff_id,))
        self.conn.commit()
