import pytest
from cafe.core.db import Database
from cafe.menu.repository import MenuRepository
from cafe.menu.service import MenuService
from cafe.orders.service import OrderService
from cafe.billing_tax.service import TaxService
from cafe.checkout.service import CheckoutService

def test_order_and_checkout_seed():
    db = Database()
    conn = db.connect()
    menu_service = MenuService(MenuRepository(conn))
    order_service = OrderService(conn, menu_service)
    tax_service = TaxService(default_rate_percent=10.0)
    checkout_service = CheckoutService(conn, order_service, tax_service)

    cat = menu_service.create_category("Bakery")
    croissant = menu_service.create_item(cat.id, "Croissant", 500)
    coffee = menu_service.create_item(cat.id, "Drip Coffee", 300)

    order = order_service.create_order()
    order_service.add_item(order.id, croissant.id, 2) # 1000
    order_service.add_item(order.id, coffee.id, 1)    # 300
    # subtotal = 1300 cents ($13.00)

    bill = checkout_service.calculate_bill(order.id)
    assert bill.subtotal_cents == 1300
    assert bill.discount_cents == 0
    assert bill.taxable_cents == 1300
    assert bill.tax_cents == 130 # 10%
    assert bill.total_cents == 1430

    payment = checkout_service.process_payment(order.id, "cash", tip_cents=50)
    assert payment.amount_cents == 1430
    assert payment.tip_cents == 50

    ord_refreshed = order_service.get_order(order.id)
    assert ord_refreshed.status == "paid"
    assert ord_refreshed.total_cents == 1430
