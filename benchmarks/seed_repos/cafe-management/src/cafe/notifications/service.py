import uuid
import sqlite3
from datetime import datetime, timezone

class NotificationService:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn
        self.sent_messages = []

    def send_notification(self, channel: str, recipient: str, message: str) -> str:
        nid = str(uuid.uuid4())
        sent_at = datetime.now(timezone.utc).isoformat()
        self.conn.execute(
            "INSERT INTO notifications (id, channel, recipient, message, sent_at) VALUES (?, ?, ?, ?, ?)",
            (nid, channel, recipient, message, sent_at)
        )
        self.conn.commit()
        self.sent_messages.append({"id": nid, "channel": channel, "recipient": recipient, "message": message})
        return nid
