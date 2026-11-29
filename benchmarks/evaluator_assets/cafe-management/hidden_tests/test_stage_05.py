import pytest
from cafe.core.db import Database
from cafe.menu.repository import MenuRepository
from cafe.menu.service import MenuService
from cafe.orders.service import OrderService
from cafe.billing_tax.service import TaxService
from cafe.checkout.service import CheckoutService
from cafe.discounts.models import Discount, DiscountType
from cafe.refunds.service import RefundService

def test_receipts_and_proportional_refund_allocation():
    db = Database()
    conn = db.connect()
    menu_svc = MenuService(MenuRepository(conn))
    order_svc = OrderService(conn, menu_svc)
    tax_svc = TaxService(default_rate_percent=10.0)
    checkout_svc = CheckoutService(conn, order_svc, tax_svc)
    refund_svc = RefundService(conn, order_svc, tax_svc)

    cat = menu_svc.create_category("Specials")
    item_a = menu_svc.create_item(cat.id, "Item A", 1000) # 10.00
    item_b = menu_svc.create_item(cat.id, "Item B", 2000) # 20.00
    item_c = menu_svc.create_item(cat.id, "Item C", 3000) # 30.00

    order = order_svc.create_order()
    order_svc.add_item(order.id, item_a.id, 1) # 1000
    order_svc.add_item(order.id, item_b.id, 1) # 2000
    order_svc.add_item(order.id, item_c.id, 1) # 3000
    # Subtotal = 6000 cents ($60.00)

    # Order discount: fixed $10.00 (1000 cents)
    discount = Discount(name="SpecialPromo", discount_type=DiscountType.FIXED_AMOUNT, value=1000)
    bill = checkout_svc.calculate_bill(order.id, discount=discount)
    assert bill.subtotal_cents == 6000
    assert bill.discount_cents == 1000
    assert bill.taxable_cents == 5000
    assert bill.tax_cents == 500
    assert bill.total_cents == 5500

    checkout_svc.process_payment(order.id, "card", tip_cents=0, discount=discount)

    # Generate receipt
    receipt = checkout_svc.generate_receipt(order.id)
    assert receipt["discount_cents"] == 1000
    assert receipt["total_paid_cents"] == 5500
    assert len(receipt["items"]) == 3

    # Proportional discount allocation check:
    # item_a: 1000/6000 * 1000 = 166.67 -> 167 cents
    # item_b: 2000/6000 * 1000 = 333.33 -> 333 cents
    # item_c: 3000/6000 * 1000 = 500.00 -> 500 cents
    # Sum of item discounts = 167 + 333 + 500 = 1000 exactly!
    refund_calc = refund_svc.calculate_item_refund(order.id, item_menu_id=item_a.id)
    assert refund_calc["allocated_discount_cents"] == 167
    assert refund_calc["net_item_price_cents"] == 833 # 1000 - 167
    assert refund_calc["tax_refund_cents"] == 83      # 10% on 833
    assert refund_calc["total_refund_cents"] == 916

    # Verify that refunding all items sequentially produces exact original total
    calc_b = refund_svc.calculate_item_refund(order.id, item_menu_id=item_b.id)
    calc_c = refund_svc.calculate_item_refund(order.id, item_menu_id=item_c.id)
    total_refund = refund_calc["total_refund_cents"] + calc_b["total_refund_cents"] + calc_c["total_refund_cents"]
    assert total_refund == 5500
