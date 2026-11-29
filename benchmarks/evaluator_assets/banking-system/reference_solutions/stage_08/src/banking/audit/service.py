import uuid
import sqlite3
from datetime import datetime, timezone

class AuditService:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def log_event(self, actor: str, action: str, entity_type: str, entity_id: str, details_json: str = None):
        aid = str(uuid.uuid4())
        now = datetime.now(timezone.utc).isoformat()
        self.conn.execute(
            "INSERT INTO audit_logs (id, actor, action, entity_type, entity_id, details_json, timestamp) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (aid, actor, action, entity_type, entity_id, details_json, now)
        )
        self.conn.commit()
