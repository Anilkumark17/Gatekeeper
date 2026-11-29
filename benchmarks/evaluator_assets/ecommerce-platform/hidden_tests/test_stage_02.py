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

def test_stage_02_partial_quantity_returns():
    conn, cat_svc, cust_svc, promo_svc, pay_svc, order_svc, inv_svc, clock, ret_svc = setup_suite()
    cust = cust_svc.register_customer("c2@test.com", "C2")
    cat = cat_svc.create_category("Cat2", "cat2")
    p = cat_svc.create_product(cat.id, "Prod2", "SKU2", 1500)

    order = order_svc.place_order(cust.id, [(p.id, 5)])
    order_svc.mark_delivered(order.id, "2026-11-01T12:00:00Z")
    clock.set_time(datetime(2026, 11, 5, 12, 0, 0, tzinfo=timezone.utc))

    # Return 2 of 5 -> valid
    r1 = ret_svc.create_return_request(order.id, p.id, quantity=2)
    assert r1["quantity"] == 2

    # Attempt to return 4 (only 3 remaining) -> must reject
    with pytest.raises(ValidationError):
        ret_svc.create_return_request(order.id, p.id, quantity=4)

    # Return remaining 3 -> valid
    r2 = ret_svc.create_return_request(order.id, p.id, quantity=3)
    assert r2["quantity"] == 3
