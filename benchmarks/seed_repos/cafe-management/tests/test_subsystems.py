import pytest
from cafe.core.db import Database
from cafe.staff.service import StaffService
from cafe.shifts.service import ShiftService
from cafe.tables.service import TableService
from cafe.reservations.service import ReservationService
from cafe.customers.service import CustomerService
from cafe.reporting.service import ReportingService

def test_subsystems_operations():
    db = Database()
    conn = db.connect()

    staff_svc = StaffService(conn)
    staff = staff_svc.register_staff("Alice", "barista", 1800)
    assert staff_svc.verify_active_staff(staff.id) is True

    shift_svc = ShiftService(conn)
    shift_id = shift_svc.clock_in(staff.id, "2026-11-29T08:00:00Z")
    assert shift_id is not None

    table_svc = TableService(conn)
    t_id = table_svc.create_table(12, 4)
    table_svc.set_status(t_id, "occupied")

    res_svc = ReservationService(conn)
    r_id = res_svc.make_reservation("Bob", "555-1234", 4, "2026-11-29T19:00:00Z", t_id)
    assert r_id is not None

    cust_svc = CustomerService(conn)
    cust = cust_svc.get_or_create("Bob", "555-1234")
    assert cust.visit_count == 1
    cust_svc.record_visit(cust.id)
    updated = cust_svc.get_customer(cust.id)
    assert updated.visit_count == 2
