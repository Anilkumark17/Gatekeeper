import pytest
from datetime import datetime, timedelta, timezone
from ecommerce.core.db import Database
from ecommerce.core.clock import FrozenClock
from ecommerce.catalog.service import CatalogService
from ecommerce.customer_accounts.service import CustomerAccountService
from ecommerce.promotions.service import PromotionService
from ecommerce.payment.service import PaymentService
from ecommerce.orders.service import OrderService
from ecommerce.inventory.service import InventoryService
from ecommerce.returns.service import ReturnService
from ecommerce.core.errors import ValidationError, InvalidStateTransitionError, IdempotencyConflictError

def setup_suite():
    db = Database()
    conn = db.connect()
    cat_svc = CatalogService(conn)
    cust_svc = CustomerAccountService(conn)
    promo_svc = PromotionService(conn)
    pay_svc = PaymentService(conn)
    order_svc = OrderService(conn, cat_svc, cust_svc, promo_svc, pay_svc)
    inv_svc = InventoryService(conn)
    clock = FrozenClock(datetime(2026, 11, 1, 12, 0, 0, tzinfo=timezone.utc))
    ret_svc = ReturnService(conn, order_svc, pay_svc, inv_svc, clock)
    return conn, cat_svc, cust_svc, promo_svc, pay_svc, order_svc, inv_svc, clock, ret_svc

def test_stage_05_idempotent_refunds():
    conn, cat_svc, cust_svc, promo_svc, pay_svc, order_svc, inv_svc, clock, ret_svc = setup_suite()
    cust = cust_svc.register_customer("c5@test.com", "C5")
    cat = cat_svc.create_category("Cat5", "cat5")
    p = cat_svc.create_product(cat.id, "Prod5", "SKU5", 4000)

    order = order_svc.place_order(cust.id, [(p.id, 1)])
    order_svc.mark_delivered(order.id, "2026-11-01T12:00:00Z")
    clock.set_time(datetime(2026, 11, 4, 12, 0, 0, tzinfo=timezone.utc))

    req = ret_svc.create_return_request(order.id, p.id, quantity=1)
    ret_svc.approve_return(req["id"])

    # 1. First execution
    ref1 = ret_svc.process_refund(req["id"], idempotency_key="idemp_key_100")
    assert ref1["amount_cents"] == 4000

    # 2. Duplicate retry with same key -> returns existing record without double-paying
    ref2 = ret_svc.process_refund(req["id"], idempotency_key="idemp_key_100")
    assert ref2["id"] == ref1["id"]

    # 3. Conflicting payload with same key -> error
    with pytest.raises(IdempotencyConflictError):
        ret_svc.process_refund("other_request_id", idempotency_key="idemp_key_100")
