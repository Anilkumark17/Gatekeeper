import pytest
from cafe.core.db import Database
from cafe.menu.repository import MenuRepository
from cafe.menu.service import MenuService
from cafe.orders.service import OrderService
from cafe.staff.service import StaffService
from cafe.billing_tax.service import TaxService
from cafe.checkout.service import CheckoutService
from cafe.discounts.service import DiscountService

def test_employee_discount_verification():
    db = Database()
    conn = db.connect()
    staff_svc = StaffService(conn)
    menu_svc = MenuService(MenuRepository(conn))
    order_svc = OrderService(conn, menu_svc)
    tax_svc = TaxService(default_rate_percent=10.0)
    discount_svc = DiscountService(staff_service=staff_svc)
    checkout_svc = CheckoutService(conn, order_svc, tax_svc, discount_service=discount_svc)

    active_staff = staff_svc.register_staff("Bob Barista", "barista", 1500)
    inactive_staff = staff_svc.register_staff("Charlie Former", "cleaner", 1500)
    staff_svc.deactivate_staff(inactive_staff.id)

    cat = menu_svc.create_category("Food")
    sandwich = menu_svc.create_item(cat.id, "Panini", 1000)

    # Order by active staff with 25% staff rate
    order = order_svc.create_order(staff_id=active_staff.id)
    order_svc.add_item(order.id, sandwich.id, 1)
    
    emp_discount = discount_svc.get_employee_discount(active_staff.id, custom_rate=25.0)
    assert emp_discount is not None
    bill = checkout_svc.calculate_bill(order.id, discount=emp_discount)
    assert bill.subtotal_cents == 1000
    assert bill.discount_cents == 250
    assert bill.taxable_cents == 750
    assert bill.tax_cents == 75
    assert bill.total_cents == 825

    # Inactive staff or invalid staff id must be rejected
    assert discount_svc.get_employee_discount(inactive_staff.id) is None
    assert discount_svc.get_employee_discount("non_existent_id") is None
