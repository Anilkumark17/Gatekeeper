import uuid
import sqlite3
from datetime import datetime, timezone

class AdminService:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def log_action(self, actor: str, action: str, entity_type: str, entity_id: str, details_json: str = None):
        lid = str(uuid.uuid4())
        now = datetime.now(timezone.utc).isoformat()
        self.conn.execute(
            "INSERT INTO admin_audit_log (id, actor, action, entity_type, entity_id, details_json, timestamp) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (lid, actor, action, entity_type, entity_id, details_json, now)
        )
        self.conn.commit()
