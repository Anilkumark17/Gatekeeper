import uuid
import sqlite3

class ShipmentService:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def dispatch_shipment(self, order_id: str, carrier: str = "FastShip") -> str:
        sid = str(uuid.uuid4())
        tracking = f"TRK-{uuid.uuid4().hex[:10].upper()}"
        self.conn.execute(
            "INSERT INTO shipments (id, order_id, carrier, tracking_number, status) VALUES (?, ?, ?, ?, 'PROCESSING')",
            (sid, order_id, carrier, tracking)
        )
        self.conn.commit()
        return tracking
