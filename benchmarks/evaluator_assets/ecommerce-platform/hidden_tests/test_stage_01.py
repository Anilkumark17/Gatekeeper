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

def test_stage_01_item_level_returns():
    conn, cat_svc, cust_svc, promo_svc, pay_svc, order_svc, inv_svc, clock, ret_svc = setup_suite()
    cust = cust_svc.register_customer("c1@test.com", "C1")
    cat = cat_svc.create_category("Cat1", "cat1")
    p1 = cat_svc.create_product(cat.id, "Prod1", "SKU1", 2000)

    # Order not delivered yet -> must reject return
    order = order_svc.place_order(cust.id, [(p1.id, 1)])
    with pytest.raises(ValidationError):
        ret_svc.create_return_request(order.id, p1.id, quantity=1)

    # Deliver order on 2026-11-01
    order_svc.mark_delivered(order.id, "2026-11-01T12:00:00Z")

    # Within 30 days (day 15) -> succeeds
    clock.set_time(datetime(2026, 11, 16, 12, 0, 0, tzinfo=timezone.utc))
    req = ret_svc.create_return_request(order.id, p1.id, quantity=1)
    assert req["status"] == "REQUESTED"

    # Beyond 30 days (day 35) -> must reject
    clock.set_time(datetime(2026, 12, 10, 12, 0, 0, tzinfo=timezone.utc))
    with pytest.raises(ValidationError):
        ret_svc.create_return_request(order.id, p1.id, quantity=1)
