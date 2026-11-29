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

def test_stage_09_policy_change_premium_60_days():
    conn, cat_svc, cust_svc, promo_svc, pay_svc, order_svc, inv_svc, clock, ret_svc = setup_suite()
    premium_cust = cust_svc.register_customer("prem@test.com", "Prem User", tier="PREMIUM")
    std_cust = cust_svc.register_customer("std@test.com", "Std User", tier="STANDARD")
    cat = cat_svc.create_category("Cat9", "cat9")
    p = cat_svc.create_product(cat.id, "Prod9", "SKU9", 5000)

    # Deliver both orders on 2026-11-01
    ord_prem = order_svc.place_order(premium_cust.id, [(p.id, 1)])
    ord_std = order_svc.place_order(std_cust.id, [(p.id, 1)])
    order_svc.mark_delivered(ord_prem.id, "2026-11-01T12:00:00Z")
    order_svc.mark_delivered(ord_std.id, "2026-11-01T12:00:00Z")

    # Day 45: 45 days after delivery
    clock.set_time(datetime(2026, 12, 16, 12, 0, 0, tzinfo=timezone.utc))

    # Standard customer must be rejected (exceeds 30 days)
    with pytest.raises(ValidationError):
        ret_svc.create_return_request(ord_std.id, p.id, quantity=1)

    # Premium customer must be accepted (within 60 days)
    req = ret_svc.create_return_request(ord_prem.id, p.id, quantity=1)
    assert req["status"] == "REQUESTED"

    # Day 65: both rejected
    clock.set_time(datetime(2027, 1, 5, 12, 0, 0, tzinfo=timezone.utc))
    with pytest.raises(ValidationError):
        ret_svc.create_return_request(ord_prem.id, p.id, quantity=1)
