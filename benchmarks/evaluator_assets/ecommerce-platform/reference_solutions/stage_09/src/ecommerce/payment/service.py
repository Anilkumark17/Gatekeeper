import uuid
import sqlite3
from datetime import datetime, timezone
from ecommerce.core.errors import PaymentError

class PaymentService:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn
        self.fail_next_transaction = False

    def authorize_and_capture(self, order_id: str, amount_cents: int, payment_method: str = "CARD") -> str:
        if self.fail_next_transaction:
            self.fail_next_transaction = False
            raise PaymentError("Simulated payment gateway timeout")
        pay_id = str(uuid.uuid4())
        gateway_tx_id = f"tx_{uuid.uuid4().hex[:12]}"
        now = datetime.now(timezone.utc).isoformat()
        self.conn.execute(
            "INSERT INTO payments (id, order_id, amount_cents, status, payment_method, gateway_transaction_id, created_at) VALUES (?, ?, ?, 'CAPTURED', ?, ?, ?)",
            (pay_id, order_id, amount_cents, payment_method, gateway_tx_id, now)
        )
        self.conn.commit()
        return pay_id

    def refund_transaction(self, order_id: str, amount_cents: int) -> str:
        if self.fail_next_transaction:
            self.fail_next_transaction = False
            raise PaymentError("Simulated payment gateway refund failure")
        ref_id = str(uuid.uuid4())
        gw_ref_id = f"reftx_{uuid.uuid4().hex[:12]}"
        now = datetime.now(timezone.utc).isoformat()
        self.conn.execute(
            "INSERT INTO payments (id, order_id, amount_cents, status, payment_method, gateway_transaction_id, created_at) VALUES (?, ?, ?, 'REFUNDED', 'CARD', ?, ?)",
            (ref_id, order_id, amount_cents, gw_ref_id, now)
        )
        self.conn.commit()
        return ref_id
