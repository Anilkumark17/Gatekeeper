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

def test_stage_07_coupon_proportional_refund():
    conn, cat_svc, cust_svc, promo_svc, pay_svc, order_svc, inv_svc, clock, ret_svc = setup_suite()
    cust = cust_svc.register_customer("c7@test.com", "C7")
    cat = cat_svc.create_category("Cat7", "cat7")
    p1 = cat_svc.create_product(cat.id, "P1", "SKU7A", 2000)
    p2 = cat_svc.create_product(cat.id, "P2", "SKU7B", 8000)

    promo_svc.create_coupon("SAVE1000", "FIXED", 1000) # $10 off on $100 order
    # P1: 2000, P2: 8000. Total = 10000. Discount = 1000.
    # P1 allocated: 200, net: 1800.
    # P2 allocated: 800, net: 7200.
    order = order_svc.place_order(cust.id, [(p1.id, 1), (p2.id, 1)], coupon_code="SAVE1000")
    order_svc.mark_delivered(order.id, "2026-11-01T12:00:00Z")
    clock.set_time(datetime(2026, 11, 6, 12, 0, 0, tzinfo=timezone.utc))

    req = ret_svc.create_return_request(order.id, p1.id, quantity=1)
    ret_svc.approve_return(req["id"])
    ref = ret_svc.process_refund(req["id"])
    assert ref["amount_cents"] == 1800 # Net unit price!
