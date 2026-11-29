import uuid
import sqlite3
from typing import Dict, Any, Optional
from datetime import datetime, timezone, timedelta
from ecommerce.orders.service import OrderService
from ecommerce.payment.service import PaymentService
from ecommerce.inventory.service import InventoryService
from ecommerce.core.clock import Clock
from ecommerce.core.errors import ValidationError, NotFoundError, InvalidStateTransitionError, IdempotencyConflictError

class ReturnService:
    def __init__(self, conn: sqlite3.Connection, order_service: OrderService, payment_service: PaymentService, inventory_service: InventoryService, clock: Clock):
        self.conn = conn
        self.order_service = order_service
        self.payment_service = payment_service
        self.inventory_service = inventory_service
        self.clock = clock
        self._init_schema()

    def _init_schema(self):
        self.conn.executescript("""
        CREATE TABLE IF NOT EXISTS return_requests (
            id TEXT PRIMARY KEY,
            order_id TEXT NOT NULL,
            product_id TEXT NOT NULL,
            quantity INTEGER NOT NULL,
            status TEXT NOT NULL,
            rejection_reason TEXT,
            idempotency_key TEXT UNIQUE,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS refund_records (
            id TEXT PRIMARY KEY,
            return_request_id TEXT NOT NULL UNIQUE,
            order_id TEXT NOT NULL,
            amount_cents INTEGER NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS exchange_records (
            id TEXT PRIMARY KEY,
            original_order_id TEXT NOT NULL,
            return_request_id TEXT NOT NULL,
            replacement_order_id TEXT NOT NULL,
            price_difference_cents INTEGER NOT NULL
        );
        """)
        self.conn.commit()

    def create_return_request(self, order_id: str, product_id: str, quantity: int = 1) -> Dict[str, Any]:
        order = self.order_service.get_order(order_id)
        if order.status != "DELIVERED" or not order.delivered_at:
            raise ValidationError("Order is not delivered")

        delivered_dt = datetime.fromisoformat(order.delivered_at.replace("Z", "+00:00"))
        now_dt = self.clock.now()

        # Policy: 60 days for PREMIUM members at purchase time, 30 days for others
        window_days = 60 if order.customer_membership_at_purchase == "PREMIUM" else 30

        if now_dt > delivered_dt + timedelta(days=window_days):
            raise ValidationError(f"Return window of {window_days} days exceeded")

        line_item = None
        for it in order.items:
            if it.product_id == product_id:
                line_item = it
                break
        if not line_item:
            raise NotFoundError("Product not found in order")

        cur = self.conn.execute(
            "SELECT COALESCE(SUM(quantity), 0) as ret_qty FROM return_requests WHERE order_id = ? AND product_id = ? AND status != 'REJECTED'",
            (order_id, product_id)
        )
        prior_qty = cur.fetchone()["ret_qty"]
        if quantity > (line_item.quantity - prior_qty):
            raise ValidationError("Return quantity exceeds remaining eligible quantity")

        rid = str(uuid.uuid4())
        now_str = now_dt.isoformat()
        self.conn.execute(
            "INSERT INTO return_requests (id, order_id, product_id, quantity, status, created_at) VALUES (?, ?, ?, ?, 'REQUESTED', ?)",
            (rid, order_id, product_id, quantity, now_str)
        )
        self.conn.commit()
        return self.get_return_request(rid)

    def get_return_request(self, return_id: str) -> Dict[str, Any]:
        cur = self.conn.execute("SELECT * FROM return_requests WHERE id = ?", (return_id,))
        row = cur.fetchone()
        if not row:
            raise NotFoundError(f"Return request {return_id} not found")
        return dict(row)

    def approve_return(self, return_id: str):
        req = self.get_return_request(return_id)
        if req["status"] != "REQUESTED":
            raise InvalidStateTransitionError(f"Cannot approve return in status {req['status']}")
        self.conn.execute("UPDATE return_requests SET status = 'APPROVED' WHERE id = ?", (return_id,))
        self.conn.commit()

    def reject_return(self, return_id: str, reason: str = ""):
        req = self.get_return_request(return_id)
        if req["status"] != "REQUESTED":
            raise InvalidStateTransitionError(f"Cannot reject return in status {req['status']}")
        self.conn.execute("UPDATE return_requests SET status = 'REJECTED', rejection_reason = ? WHERE id = ?", (reason, return_id))
        self.conn.commit()

    def process_refund(self, return_id: str, idempotency_key: Optional[str] = None) -> Dict[str, Any]:

        if idempotency_key:
            cur = self.conn.execute("SELECT * FROM return_requests WHERE idempotency_key = ?", (idempotency_key,))
            existing = cur.fetchone()
            if existing:
                if existing["id"] != return_id:
                    raise IdempotencyConflictError("Idempotency key already used for a different return request")
                ref_cur = self.conn.execute("SELECT * FROM refund_records WHERE return_request_id = ?", (return_id,))
                rec = ref_cur.fetchone()
                if rec:
                    return dict(rec)

        req = self.get_return_request(return_id)
        if req["status"] not in ("APPROVED", "RECEIVED"):
            raise InvalidStateTransitionError("Return must be approved to issue refund")

        order = self.order_service.get_order(req["order_id"])
        line_item = [it for it in order.items if it.product_id == req["product_id"]][0]

        net_unit_price = line_item.net_total_cents // line_item.quantity
        refund_amount = net_unit_price * req["quantity"]

        if order.total_refunded_cents + refund_amount > order.total_cents:
            raise ValidationError("Refund exceeds order total paid")

        self.payment_service.refund_transaction(order.id, refund_amount)
        ref_id = str(uuid.uuid4())
        now = self.clock.now().isoformat()
        self.conn.execute(
            "INSERT INTO refund_records (id, return_request_id, order_id, amount_cents, created_at) VALUES (?, ?, ?, ?, ?)",
            (ref_id, return_id, order.id, refund_amount, now)
        )
        self.conn.execute("UPDATE orders SET total_refunded_cents = total_refunded_cents + ? WHERE id = ?", (refund_amount, order.id))

        if idempotency_key:
            self.conn.execute("UPDATE return_requests SET idempotency_key = ? WHERE id = ?", (idempotency_key, return_id))

        self.conn.commit()
        return {"id": ref_id, "return_request_id": return_id, "amount_cents": refund_amount, "created_at": now}

    def receive_and_accept_return(self, return_id: str):
        req = self.get_return_request(return_id)
        if req["status"] != "APPROVED":
            raise InvalidStateTransitionError("Return must be in APPROVED state to be received")
        self.conn.execute("UPDATE return_requests SET status = 'RECEIVED' WHERE id = ?", (return_id,))
        self.inventory_service.restock(req["product_id"], req["quantity"])
        self.conn.commit()

    def create_exchange_request(self, order_id: str, return_product_id: str, return_qty: int, replacement_product_id: str, replacement_qty: int = 1) -> Dict[str, Any]:
        ret_req = self.create_return_request(order_id, return_product_id, return_qty)
        self.approve_return(ret_req["id"])
        
        orig_order = self.order_service.get_order(order_id)
        orig_item = [it for it in orig_order.items if it.product_id == return_product_id][0]
        orig_val = (orig_item.net_total_cents // orig_item.quantity) * return_qty

        rep_order = self.order_service.place_order(orig_order.customer_id, [(replacement_product_id, replacement_qty)])
        price_diff = rep_order.subtotal_cents - orig_val

        ex_id = str(uuid.uuid4())
        self.conn.execute(
            "INSERT INTO exchange_records (id, original_order_id, return_request_id, replacement_order_id, price_difference_cents) VALUES (?, ?, ?, ?, ?)",
            (ex_id, order_id, ret_req["id"], rep_order.id, price_diff)
        )
        self.conn.commit()
        return {
            "exchange_id": ex_id,
            "return_request_id": ret_req["id"],
            "replacement_order_id": rep_order.id,
            "price_difference_cents": price_diff
        }

    def get_order_return_audit(self, order_id: str) -> Dict[str, Any]:
        cur = self.conn.execute("SELECT * FROM return_requests WHERE order_id = ?", (order_id,))
        returns = [dict(r) for r in cur.fetchall()]
        ref_cur = self.conn.execute("SELECT COALESCE(SUM(amount_cents), 0) as ref_tot FROM refund_records WHERE order_id = ?", (order_id,))
        tot_ref = ref_cur.fetchone()["ref_tot"]
        return {
            "order_id": order_id,
            "returns": returns,
            "total_refunded_cents": tot_ref
        }
