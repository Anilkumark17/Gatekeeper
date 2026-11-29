import pytest
from cafe.core.db import Database
from cafe.menu.repository import MenuRepository
from cafe.menu.service import MenuService
from cafe.orders.service import OrderService
from cafe.billing_tax.service import TaxService
from cafe.checkout.service import CheckoutService
from cafe.discounts.models import Discount, DiscountType

def test_order_discounts_percentage_and_fixed():
    db = Database()
    conn = db.connect()
    menu_svc = MenuService(MenuRepository(conn))
    order_svc = OrderService(conn, menu_svc)
    tax_svc = TaxService(default_rate_percent=10.0)
    checkout_svc = CheckoutService(conn, order_svc, tax_svc)

    cat = menu_svc.create_category("Beverages")
    cappuccino = menu_svc.create_item(cat.id, "Cappuccino", 400)
    muffin = menu_svc.create_item(cat.id, "Muffin", 300)

    # 1. Percentage discount: 20% on $11.00 (1100 cents) -> 220 cents discount -> taxable 880 -> tax 88 -> total 968
    order1 = order_svc.create_order()
    order_svc.add_item(order1.id, cappuccino.id, 2) # 800
    order_svc.add_item(order1.id, muffin.id, 1)     # 300
    
    pct_discount = Discount(name="Promo20", discount_type=DiscountType.PERCENTAGE, value=20.0)
    bill1 = checkout_svc.calculate_bill(order1.id, discount=pct_discount)
    assert bill1.subtotal_cents == 1100
    assert bill1.discount_cents == 220
    assert bill1.taxable_cents == 880
    assert bill1.tax_cents == 88
    assert bill1.total_cents == 968

    # 2. Fixed discount exceeding subtotal -> never negative payable amount
    order2 = order_svc.create_order()
    order_svc.add_item(order2.id, cappuccino.id, 1) # 400 cents
    big_discount = Discount(name="Voucher", discount_type=DiscountType.FIXED_AMOUNT, value=500) # $5.00
    bill2 = checkout_svc.calculate_bill(order2.id, discount=big_discount)
    assert bill2.subtotal_cents == 400
    assert bill2.discount_cents == 400 # Capped at subtotal
    assert bill2.taxable_cents == 0
    assert bill2.tax_cents == 0
    assert bill2.total_cents == 0
