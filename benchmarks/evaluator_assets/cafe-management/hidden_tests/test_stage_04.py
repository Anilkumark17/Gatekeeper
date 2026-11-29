import pytest
from cafe.core.db import Database
from cafe.customers.service import CustomerService
from cafe.menu.repository import MenuRepository
from cafe.menu.service import MenuService
from cafe.orders.service import OrderService
from cafe.billing_tax.service import TaxService
from cafe.checkout.service import CheckoutService
from cafe.discounts.models import Discount, DiscountType
from cafe.discounts.service import DiscountService

def test_loyalty_and_best_discount_policy():
    db = Database()
    conn = db.connect()
    cust_svc = CustomerService(conn)
    menu_svc = MenuService(MenuRepository(conn))
    order_svc = OrderService(conn, menu_svc)
    tax_svc = TaxService(default_rate_percent=10.0)
    disc_svc = DiscountService(customer_service=cust_svc)
    checkout_svc = CheckoutService(conn, order_svc, tax_svc, discount_service=disc_svc)

    cust = cust_svc.get_or_create("Regular Dan", "555-9999")
    for _ in range(6):
        cust_svc.record_visit(cust.id) # 7 visits -> qualifies for 10% loyalty discount

    loyalty_disc = disc_svc.get_loyalty_discount(cust.id)
    assert loyalty_disc is not None
    assert loyalty_disc.value == 10.0

    cat = menu_svc.create_category("Meals")
    item = menu_svc.create_item(cat.id, "Feast", 5000) # $50.00
    order = order_svc.create_order()
    order_svc.add_item(order.id, item.id, 1)

    # Eligible for:
    # 1. Loyalty 10% ($5.00 = 500 cents)
    # 2. Promo fixed $8.00 (800 cents)
    # 3. Small promo 5% ($2.50 = 250 cents)
    promo_fixed = Discount(name="Promo$8", discount_type=DiscountType.FIXED_AMOUNT, value=800)
    promo_pct = Discount(name="Promo5%", discount_type=DiscountType.PERCENTAGE, value=5.0)

    best_discount = disc_svc.choose_best_discount(
        subtotal_cents=5000,
        candidate_discounts=[loyalty_disc, promo_fixed, promo_pct]
    )
    # Best must be Promo$8 (800 cents savings)
    assert best_discount.name == "Promo$8"

    bill = checkout_svc.calculate_bill(order.id, discount=best_discount)
    assert bill.discount_cents == 800
    assert bill.total_cents == 4620 # 4200 + 420 tax
