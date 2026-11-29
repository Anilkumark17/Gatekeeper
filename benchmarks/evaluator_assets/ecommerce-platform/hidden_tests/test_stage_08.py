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

def test_stage_08_exchange_requests():
    conn, cat_svc, cust_svc, promo_svc, pay_svc, order_svc, inv_svc, clock, ret_svc = setup_suite()
    cust = cust_svc.register_customer("c8@test.com", "C8")
    cat = cat_svc.create_category("Cat8", "cat8")
    p_orig = cat_svc.create_product(cat.id, "Orig", "SKU8A", 3000)
    p_new = cat_svc.create_product(cat.id, "New", "SKU8B", 4000)
    inv_svc.set_stock(p_new.id, 5)

    order = order_svc.place_order(cust.id, [(p_orig.id, 1)])
    order_svc.mark_delivered(order.id, "2026-11-01T12:00:00Z")
    clock.set_time(datetime(2026, 11, 7, 12, 0, 0, tzinfo=timezone.utc))

    ex = ret_svc.create_exchange_request(order.id, p_orig.id, return_qty=1, replacement_product_id=p_new.id, replacement_qty=1)
    assert ex["price_difference_cents"] == 1000 # 4000 - 3000 = customer owes 1000
    assert ex["replacement_order_id"] is not None
