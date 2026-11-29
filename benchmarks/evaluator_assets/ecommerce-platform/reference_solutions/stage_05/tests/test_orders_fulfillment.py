import pytest
from ecommerce.core.db import Database
from ecommerce.catalog.service import CatalogService
from ecommerce.customer_accounts.service import CustomerAccountService
from ecommerce.promotions.service import PromotionService
from ecommerce.payment.service import PaymentService
from ecommerce.orders.service import OrderService

def test_order_creation_and_delivery():
    db = Database()
    conn = db.connect()
    cat_svc = CatalogService(conn)
    cust_svc = CustomerAccountService(conn)
    promo_svc = PromotionService(conn)
    pay_svc = PaymentService(conn)
    order_svc = OrderService(conn, cat_svc, cust_svc, promo_svc, pay_svc)

    cust = cust_svc.register_customer("buyer@example.com", "Alice Smith", "STANDARD")
    cat = cat_svc.create_category("Books", "books")
    book = cat_svc.create_product(cat.id, "Python Guide", "SKU-PY-BOOK", 3000)

    order = order_svc.place_order(cust.id, [(book.id, 2)])
    assert order.status == "PAID"
    assert order.subtotal_cents == 6000
    assert order.total_cents == 7100 # 6000 + 600 tax + 500 shipping

    order_svc.mark_delivered(order.id, "2026-11-20T12:00:00Z")
    delivered = order_svc.get_order(order.id)
    assert delivered.status == "DELIVERED"
    assert delivered.delivered_at == "2026-11-20T12:00:00Z"
