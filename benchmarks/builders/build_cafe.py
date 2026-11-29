"""
Builder script for the cafe-management repository, prompts, hidden tests, and reference solutions.
"""

import os
import json
import shutil
import subprocess
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
SEED_DIR = BASE_DIR / "seed_repos" / "cafe-management"
ASSETS_DIR = BASE_DIR / "evaluator_assets" / "cafe-management"


def write_file(path: Path, content: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(content.strip() + "\n")


def build_seed_repo():
    if SEED_DIR.exists():
        shutil.rmtree(SEED_DIR)
    SEED_DIR.mkdir(parents=True, exist_ok=True)

    # pyproject.toml
    write_file(
        SEED_DIR / "pyproject.toml",
        """
[project]
name = "cafe-management"
version = "0.1.0"
description = "Modular cafe point-of-sale and operational management platform"
authors = [{ name = "Benchmark Team" }]
requires-python = ">=3.10"
dependencies = []

[build-system]
requires = ["setuptools"]
build-backend = "setuptools.build_meta"

[tool.pytest.ini_options]
testpaths = ["tests"]
pythonpath = ["src"]
""",
    )

    # README.md
    write_file(
        SEED_DIR / "README.md",
        """# Cafe Management System

A modular, offline-first Python and SQLite system for cafe operations, including menu management, ordering, tables, reservations, staff shifts, inventory, tax, and reporting.

## Setup & Testing
Run public unit tests:
```bash
pytest
```
""",
    )

    # .gitignore
    write_file(
        SEED_DIR / ".gitignore",
        """
__pycache__/
*.pyc
.pytest_cache/
*.db
*.sqlite3
.coverage
dist/
build/
*.egg-info/
""",
    )

    # src/cafe/__init__.py
    write_file(SEED_DIR / "src" / "cafe" / "__init__.py", '__version__ = "0.1.0"')

    # 1. core
    write_file(
        SEED_DIR / "src" / "cafe" / "core" / "__init__.py",
        "from cafe.core.db import Database\nfrom cafe.core.clock import Clock, SystemClock\nfrom cafe.core.errors import CafeError\n",
    )
    write_file(
        SEED_DIR / "src" / "cafe" / "core" / "errors.py",
        """
class CafeError(Exception):
    \"\"\"Base exception for cafe management domain.\"\"\"
    pass

class NotFoundError(CafeError):
    pass

class ValidationError(CafeError):
    pass

class ConflictError(CafeError):
    pass
""",
    )
    write_file(
        SEED_DIR / "src" / "cafe" / "core" / "clock.py",
        """
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

class Clock:
    def now(self) -> datetime:
        raise NotImplementedError

class SystemClock(Clock):
    def __init__(self, tz_name: str = "UTC"):
        self.tz = ZoneInfo(tz_name)

    def now(self) -> datetime:
        return datetime.now(self.tz)

class FrozenClock(Clock):
    def __init__(self, fixed_dt: datetime):
        self.current_dt = fixed_dt

    def now(self) -> datetime:
        return self.current_dt

    def advance(self, delta):
        self.current_dt += delta
""",
    )
    write_file(
        SEED_DIR / "src" / "cafe" / "core" / "db.py",
        """
import sqlite3
from typing import Optional

class Database:
    def __init__(self, db_path: str = ":memory:"):
        self.db_path = db_path
        self._conn: Optional[sqlite3.Connection] = None

    def connect(self) -> sqlite3.Connection:
        if self._conn is None:
            self._conn = sqlite3.connect(self.db_path)
            self._conn.row_factory = sqlite3.Row
            self._conn.execute("PRAGMA foreign_keys = ON;")
            self.init_schema()
        return self._conn

    def init_schema(self):
        conn = self._conn
        cursor = conn.cursor()
        cursor.executescript('''
        CREATE TABLE IF NOT EXISTS menu_categories (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            display_order INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS menu_items (
            id TEXT PRIMARY KEY,
            category_id TEXT NOT NULL REFERENCES menu_categories(id),
            name TEXT NOT NULL,
            price_cents INTEGER NOT NULL,
            is_available INTEGER NOT NULL DEFAULT 1,
            tax_rate_id TEXT
        );
        CREATE TABLE IF NOT EXISTS menu_modifiers (
            id TEXT PRIMARY KEY,
            item_id TEXT NOT NULL REFERENCES menu_items(id),
            name TEXT NOT NULL,
            price_cents INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS tables (
            id TEXT PRIMARY KEY,
            table_number INTEGER NOT NULL UNIQUE,
            capacity INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'vacant'
        );
        CREATE TABLE IF NOT EXISTS reservations (
            id TEXT PRIMARY KEY,
            customer_name TEXT NOT NULL,
            customer_phone TEXT NOT NULL,
            party_size INTEGER NOT NULL,
            reservation_time TEXT NOT NULL,
            table_id TEXT REFERENCES tables(id),
            status TEXT NOT NULL DEFAULT 'confirmed'
        );
        CREATE TABLE IF NOT EXISTS staff (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            role TEXT NOT NULL,
            hourly_rate_cents INTEGER NOT NULL,
            is_active INTEGER NOT NULL DEFAULT 1,
            pin_code TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS shifts (
            id TEXT PRIMARY KEY,
            staff_id TEXT NOT NULL REFERENCES staff(id),
            start_time TEXT NOT NULL,
            end_time TEXT,
            clock_in TEXT,
            clock_out TEXT
        );
        CREATE TABLE IF NOT EXISTS suppliers (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            contact_email TEXT NOT NULL,
            phone TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS inventory_items (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            unit TEXT NOT NULL,
            stock_quantity REAL NOT NULL DEFAULT 0.0,
            reorder_threshold REAL NOT NULL DEFAULT 5.0,
            supplier_id TEXT REFERENCES suppliers(id)
        );
        CREATE TABLE IF NOT EXISTS orders (
            id TEXT PRIMARY KEY,
            order_number INTEGER NOT NULL UNIQUE,
            table_id TEXT REFERENCES tables(id),
            staff_id TEXT REFERENCES staff(id),
            status TEXT NOT NULL DEFAULT 'open',
            created_at TEXT NOT NULL,
            subtotal_cents INTEGER NOT NULL DEFAULT 0,
            tax_cents INTEGER NOT NULL DEFAULT 0,
            discount_cents INTEGER NOT NULL DEFAULT 0,
            total_cents INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS order_items (
            id TEXT PRIMARY KEY,
            order_id TEXT NOT NULL REFERENCES orders(id),
            menu_item_id TEXT NOT NULL REFERENCES menu_items(id),
            name TEXT NOT NULL,
            quantity INTEGER NOT NULL,
            unit_price_cents INTEGER NOT NULL,
            total_price_cents INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS payments (
            id TEXT PRIMARY KEY,
            order_id TEXT NOT NULL REFERENCES orders(id),
            amount_cents INTEGER NOT NULL,
            tender_type TEXT NOT NULL,
            tip_cents INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS customers (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            phone TEXT NOT NULL UNIQUE,
            email TEXT,
            visit_count INTEGER NOT NULL DEFAULT 0,
            loyalty_points INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS notifications (
            id TEXT PRIMARY KEY,
            channel TEXT NOT NULL,
            recipient TEXT NOT NULL,
            message TEXT NOT NULL,
            sent_at TEXT NOT NULL
        );
        ''')
        conn.commit()

    def close(self):
        if self._conn:
            self._conn.close()
            self._conn = None
""",
    )

    # 2. configuration
    write_file(
        SEED_DIR / "src" / "cafe" / "configuration" / "__init__.py",
        "from cafe.configuration.models import CafeConfig\nfrom cafe.configuration.service import ConfigurationService\n",
    )
    write_file(
        SEED_DIR / "src" / "cafe" / "configuration" / "models.py",
        """
from dataclasses import dataclass

@dataclass
class CafeConfig:
    cafe_name: str = "Morning Roast Cafe"
    timezone_name: str = "America/New_York"
    currency_code: str = "USD"
    default_tax_rate_percent: float = 8.5
    open_hour: int = 6
    close_hour: int = 22
""",
    )
    write_file(
        SEED_DIR / "src" / "cafe" / "configuration" / "service.py",
        """
from cafe.configuration.models import CafeConfig

class ConfigurationService:
    def __init__(self, config: CafeConfig = None):
        self.config = config or CafeConfig()

    def get_config(self) -> CafeConfig:
        return self.config

    def get_timezone(self) -> str:
        return self.config.timezone_name

    def get_default_tax_rate(self) -> float:
        return self.config.default_tax_rate_percent
""",
    )

    # 3. menu
    write_file(
        SEED_DIR / "src" / "cafe" / "menu" / "__init__.py",
        "from cafe.menu.models import MenuCategory, MenuItem, MenuModifier\nfrom cafe.menu.repository import MenuRepository\nfrom cafe.menu.service import MenuService\n",
    )
    write_file(
        SEED_DIR / "src" / "cafe" / "menu" / "models.py",
        """
from dataclasses import dataclass
from typing import Optional, List

@dataclass
class MenuCategory:
    id: str
    name: str
    display_order: int = 0

@dataclass
class MenuItem:
    id: str
    category_id: str
    name: str
    price_cents: int
    is_available: bool = True
    tax_rate_id: Optional[str] = None

@dataclass
class MenuModifier:
    id: str
    item_id: str
    name: str
    price_cents: int = 0
""",
    )
    write_file(
        SEED_DIR / "src" / "cafe" / "menu" / "repository.py",
        """
import sqlite3
from typing import List, Optional
from cafe.menu.models import MenuCategory, MenuItem, MenuModifier

class MenuRepository:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def add_category(self, cat: MenuCategory):
        self.conn.execute(
            "INSERT INTO menu_categories (id, name, display_order) VALUES (?, ?, ?)",
            (cat.id, cat.name, cat.display_order)
        )
        self.conn.commit()

    def get_category(self, cat_id: str) -> Optional[MenuCategory]:
        cur = self.conn.execute("SELECT id, name, display_order FROM menu_categories WHERE id = ?", (cat_id,))
        row = cur.fetchone()
        if not row:
            return None
        return MenuCategory(row["id"], row["name"], row["display_order"])

    def add_item(self, item: MenuItem):
        self.conn.execute(
            "INSERT INTO menu_items (id, category_id, name, price_cents, is_available, tax_rate_id) VALUES (?, ?, ?, ?, ?, ?)",
            (item.id, item.category_id, item.name, item.price_cents, 1 if item.is_available else 0, item.tax_rate_id)
        )
        self.conn.commit()

    def get_item(self, item_id: str) -> Optional[MenuItem]:
        cur = self.conn.execute("SELECT id, category_id, name, price_cents, is_available, tax_rate_id FROM menu_items WHERE id = ?", (item_id,))
        row = cur.fetchone()
        if not row:
            return None
        return MenuItem(row["id"], row["category_id"], row["name"], row["price_cents"], bool(row["is_available"]), row["tax_rate_id"])

    def list_available_items(self) -> List[MenuItem]:
        cur = self.conn.execute("SELECT id, category_id, name, price_cents, is_available, tax_rate_id FROM menu_items WHERE is_available = 1")
        return [MenuItem(r["id"], r["category_id"], r["name"], r["price_cents"], bool(r["is_available"]), r["tax_rate_id"]) for r in cur.fetchall()]
""",
    )
    write_file(
        SEED_DIR / "src" / "cafe" / "menu" / "service.py",
        """
import uuid
from typing import List, Optional
from cafe.menu.models import MenuCategory, MenuItem
from cafe.menu.repository import MenuRepository
from cafe.core.errors import NotFoundError, ValidationError

class MenuService:
    def __init__(self, repo: MenuRepository):
        self.repo = repo

    def create_category(self, name: str, order: int = 0) -> MenuCategory:
        if not name:
            raise ValidationError("Category name required")
        cat = MenuCategory(id=str(uuid.uuid4()), name=name, display_order=order)
        self.repo.add_category(cat)
        return cat

    def create_item(self, category_id: str, name: str, price_cents: int) -> MenuItem:
        if price_cents < 0:
            raise ValidationError("Price cannot be negative")
        if not self.repo.get_category(category_id):
            raise NotFoundError(f"Category {category_id} not found")
        item = MenuItem(id=str(uuid.uuid4()), category_id=category_id, name=name, price_cents=price_cents)
        self.repo.add_item(item)
        return item

    def get_item(self, item_id: str) -> MenuItem:
        item = self.repo.get_item(item_id)
        if not item:
            raise NotFoundError(f"Item {item_id} not found")
        return item
""",
    )

    # 4. staff & shifts
    write_file(
        SEED_DIR / "src" / "cafe" / "staff" / "__init__.py",
        "from cafe.staff.models import StaffMember\nfrom cafe.staff.service import StaffService\n",
    )
    write_file(
        SEED_DIR / "src" / "cafe" / "staff" / "models.py",
        """
from dataclasses import dataclass

@dataclass
class StaffMember:
    id: str
    name: str
    role: str
    hourly_rate_cents: int
    is_active: bool = True
    pin_code: str = "1234"
""",
    )
    write_file(
        SEED_DIR / "src" / "cafe" / "staff" / "service.py",
        """
import uuid
import sqlite3
from typing import Optional
from cafe.staff.models import StaffMember
from cafe.core.errors import NotFoundError, ValidationError

class StaffService:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def register_staff(self, name: str, role: str, hourly_rate_cents: int, pin_code: str = "1234") -> StaffMember:
        if hourly_rate_cents < 0:
            raise ValidationError("Hourly rate cannot be negative")
        staff_id = str(uuid.uuid4())
        staff = StaffMember(id=staff_id, name=name, role=role, hourly_rate_cents=hourly_rate_cents, is_active=True, pin_code=pin_code)
        self.conn.execute(
            "INSERT INTO staff (id, name, role, hourly_rate_cents, is_active, pin_code) VALUES (?, ?, ?, ?, ?, ?)",
            (staff.id, staff.name, staff.role, staff.hourly_rate_cents, 1, staff.pin_code)
        )
        self.conn.commit()
        return staff

    def get_staff(self, staff_id: str) -> Optional[StaffMember]:
        cur = self.conn.execute("SELECT id, name, role, hourly_rate_cents, is_active, pin_code FROM staff WHERE id = ?", (staff_id,))
        row = cur.fetchone()
        if not row:
            return None
        return StaffMember(row["id"], row["name"], row["role"], row["hourly_rate_cents"], bool(row["is_active"]), row["pin_code"])

    def verify_active_staff(self, staff_id: str) -> bool:
        staff = self.get_staff(staff_id)
        return staff is not None and staff.is_active

    def deactivate_staff(self, staff_id: str):
        self.conn.execute("UPDATE staff SET is_active = 0 WHERE id = ?", (staff_id,))
        self.conn.commit()
""",
    )
    write_file(
        SEED_DIR / "src" / "cafe" / "shifts" / "__init__.py",
        "from cafe.shifts.service import ShiftService\n",
    )
    write_file(
        SEED_DIR / "src" / "cafe" / "shifts" / "service.py",
        """
import uuid
import sqlite3
from datetime import datetime

class ShiftService:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def clock_in(self, staff_id: str, dt_str: str) -> str:
        shift_id = str(uuid.uuid4())
        self.conn.execute(
            "INSERT INTO shifts (id, staff_id, start_time, clock_in) VALUES (?, ?, ?, ?)",
            (shift_id, staff_id, dt_str, dt_str)
        )
        self.conn.commit()
        return shift_id

    def clock_out(self, shift_id: str, dt_str: str):
        self.conn.execute(
            "UPDATE shifts SET end_time = ?, clock_out = ? WHERE id = ?",
            (dt_str, dt_str, shift_id)
        )
        self.conn.commit()
""",
    )

    # 5. tables & reservations
    write_file(
        SEED_DIR / "src" / "cafe" / "tables" / "__init__.py",
        "from cafe.tables.service import TableService\n",
    )
    write_file(
        SEED_DIR / "src" / "cafe" / "tables" / "service.py",
        """
import uuid
import sqlite3
from typing import Optional

class TableService:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def create_table(self, table_number: int, capacity: int) -> str:
        table_id = str(uuid.uuid4())
        self.conn.execute(
            "INSERT INTO tables (id, table_number, capacity, status) VALUES (?, ?, ?, 'vacant')",
            (table_id, table_number, capacity)
        )
        self.conn.commit()
        return table_id

    def set_status(self, table_id: str, status: str):
        self.conn.execute("UPDATE tables SET status = ? WHERE id = ?", (status, table_id))
        self.conn.commit()
""",
    )
    write_file(
        SEED_DIR / "src" / "cafe" / "reservations" / "__init__.py",
        "from cafe.reservations.service import ReservationService\n",
    )
    write_file(
        SEED_DIR / "src" / "cafe" / "reservations" / "service.py",
        """
import uuid
import sqlite3

class ReservationService:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def make_reservation(self, name: str, phone: str, party_size: int, time_iso: str, table_id: str = None) -> str:
        res_id = str(uuid.uuid4())
        self.conn.execute(
            "INSERT INTO reservations (id, customer_name, customer_phone, party_size, reservation_time, table_id, status) VALUES (?, ?, ?, ?, ?, ?, 'confirmed')",
            (res_id, name, phone, party_size, time_iso, table_id)
        )
        self.conn.commit()
        return res_id
""",
    )

    # 6. billing / tax
    write_file(
        SEED_DIR / "src" / "cafe" / "billing_tax" / "__init__.py",
        "from cafe.billing_tax.service import TaxService\n",
    )
    write_file(
        SEED_DIR / "src" / "cafe" / "billing_tax" / "service.py",
        """
import math

class TaxService:
    def __init__(self, default_rate_percent: float = 8.5):
        self.default_rate_percent = default_rate_percent

    def calculate_tax(self, taxable_amount_cents: int, rate_percent: float = None) -> int:
        \"\"\"Calculates tax in integer minor units (cents) using standard rounding.\"\"\"
        if taxable_amount_cents <= 0:
            return 0
        rate = rate_percent if rate_percent is not None else self.default_rate_percent
        # standard half-up rounding
        return int(math.floor(taxable_amount_cents * (rate / 100.0) + 0.5))
""",
    )

    # 7. inventory & suppliers
    write_file(
        SEED_DIR / "src" / "cafe" / "suppliers" / "__init__.py",
        "from cafe.suppliers.service import SupplierService\n",
    )
    write_file(
        SEED_DIR / "src" / "cafe" / "suppliers" / "service.py",
        """
import uuid
import sqlite3

class SupplierService:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def add_supplier(self, name: str, email: str, phone: str) -> str:
        s_id = str(uuid.uuid4())
        self.conn.execute(
            "INSERT INTO suppliers (id, name, contact_email, phone) VALUES (?, ?, ?, ?)",
            (s_id, name, email, phone)
        )
        self.conn.commit()
        return s_id
""",
    )
    write_file(
        SEED_DIR / "src" / "cafe" / "inventory" / "__init__.py",
        "from cafe.inventory.service import InventoryService\n",
    )
    write_file(
        SEED_DIR / "src" / "cafe" / "inventory" / "service.py",
        """
import uuid
import sqlite3

class InventoryService:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def add_item(self, name: str, unit: str, stock: float = 0.0, reorder: float = 5.0) -> str:
        item_id = str(uuid.uuid4())
        self.conn.execute(
            "INSERT INTO inventory_items (id, name, unit, stock_quantity, reorder_threshold) VALUES (?, ?, ?, ?, ?)",
            (item_id, name, unit, stock, reorder)
        )
        self.conn.commit()
        return item_id

    def deduct_stock(self, item_id: str, amount: float):
        self.conn.execute(
            "UPDATE inventory_items SET stock_quantity = stock_quantity - ? WHERE id = ?",
            (amount, item_id)
        )
        self.conn.commit()
""",
    )

    # 8. customers
    write_file(
        SEED_DIR / "src" / "cafe" / "customers" / "__init__.py",
        "from cafe.customers.models import Customer\nfrom cafe.customers.service import CustomerService\n",
    )
    write_file(
        SEED_DIR / "src" / "cafe" / "customers" / "models.py",
        """
from dataclasses import dataclass
from typing import Optional

@dataclass
class Customer:
    id: str
    name: str
    phone: str
    email: Optional[str] = None
    visit_count: int = 0
    loyalty_points: int = 0
""",
    )
    write_file(
        SEED_DIR / "src" / "cafe" / "customers" / "service.py",
        """
import uuid
import sqlite3
from typing import Optional
from cafe.customers.models import Customer

class CustomerService:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def get_or_create(self, name: str, phone: str, email: str = None) -> Customer:
        cur = self.conn.execute("SELECT id, name, phone, email, visit_count, loyalty_points FROM customers WHERE phone = ?", (phone,))
        row = cur.fetchone()
        if row:
            return Customer(row["id"], row["name"], row["phone"], row["email"], row["visit_count"], row["loyalty_points"])
        cid = str(uuid.uuid4())
        self.conn.execute(
            "INSERT INTO customers (id, name, phone, email, visit_count, loyalty_points) VALUES (?, ?, ?, ?, 1, 10)",
            (cid, name, phone, email)
        )
        self.conn.commit()
        return Customer(cid, name, phone, email, 1, 10)

    def record_visit(self, customer_id: str):
        self.conn.execute(
            "UPDATE customers SET visit_count = visit_count + 1, loyalty_points = loyalty_points + 10 WHERE id = ?",
            (customer_id,)
        )
        self.conn.commit()

    def get_customer(self, customer_id: str) -> Optional[Customer]:
        cur = self.conn.execute("SELECT id, name, phone, email, visit_count, loyalty_points FROM customers WHERE id = ?", (customer_id,))
        row = cur.fetchone()
        if not row:
            return None
        return Customer(row["id"], row["name"], row["phone"], row["email"], row["visit_count"], row["loyalty_points"])
""",
    )

    # 9. orders
    write_file(
        SEED_DIR / "src" / "cafe" / "orders" / "__init__.py",
        "from cafe.orders.models import Order, OrderItem\nfrom cafe.orders.service import OrderService\n",
    )
    write_file(
        SEED_DIR / "src" / "cafe" / "orders" / "models.py",
        """
from dataclasses import dataclass, field
from typing import List, Optional

@dataclass
class OrderItem:
    id: str
    menu_item_id: str
    name: str
    quantity: int
    unit_price_cents: int
    total_price_cents: int

@dataclass
class Order:
    id: str
    order_number: int
    created_at: str
    table_id: Optional[str] = None
    staff_id: Optional[str] = None
    status: str = "open"
    items: List[OrderItem] = field(default_factory=list)
    subtotal_cents: int = 0
    tax_cents: int = 0
    discount_cents: int = 0
    total_cents: int = 0
""",
    )
    write_file(
        SEED_DIR / "src" / "cafe" / "orders" / "service.py",
        """
import uuid
import sqlite3
from typing import List, Optional
from datetime import datetime, timezone
from cafe.orders.models import Order, OrderItem
from cafe.menu.service import MenuService
from cafe.core.errors import NotFoundError, ValidationError

class OrderService:
    def __init__(self, conn: sqlite3.Connection, menu_service: MenuService):
        self.conn = conn
        self.menu_service = menu_service

    def create_order(self, table_id: str = None, staff_id: str = None) -> Order:
        cur = self.conn.execute("SELECT COALESCE(MAX(order_number), 1000) + 1 AS next_num FROM orders")
        order_num = cur.fetchone()["next_num"]
        order_id = str(uuid.uuid4())
        created_at = datetime.now(timezone.utc).isoformat()
        self.conn.execute(
            "INSERT INTO orders (id, order_number, table_id, staff_id, status, created_at, subtotal_cents, tax_cents, discount_cents, total_cents) VALUES (?, ?, ?, ?, 'open', ?, 0, 0, 0, 0)",
            (order_id, order_num, table_id, staff_id, created_at)
        )
        self.conn.commit()
        return Order(id=order_id, order_number=order_num, created_at=created_at, table_id=table_id, staff_id=staff_id)

    def add_item(self, order_id: str, menu_item_id: str, quantity: int = 1) -> OrderItem:
        if quantity <= 0:
            raise ValidationError("Quantity must be positive")
        item = self.menu_service.get_item(menu_item_id)
        line_id = str(uuid.uuid4())
        total = item.price_cents * quantity
        self.conn.execute(
            "INSERT INTO order_items (id, order_id, menu_item_id, name, quantity, unit_price_cents, total_price_cents) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (line_id, order_id, menu_item_id, item.name, quantity, item.price_cents, total)
        )
        self._recalculate(order_id)
        return OrderItem(id=line_id, menu_item_id=menu_item_id, name=item.name, quantity=quantity, unit_price_cents=item.price_cents, total_price_cents=total)

    def _recalculate(self, order_id: str):
        cur = self.conn.execute("SELECT SUM(total_price_cents) as sub FROM order_items WHERE order_id = ?", (order_id,))
        subtotal = cur.fetchone()["sub"] or 0
        self.conn.execute("UPDATE orders SET subtotal_cents = ? WHERE id = ?", (subtotal, order_id))
        self.conn.commit()

    def get_order(self, order_id: str) -> Order:
        cur = self.conn.execute("SELECT id, order_number, table_id, staff_id, status, created_at, subtotal_cents, tax_cents, discount_cents, total_cents FROM orders WHERE id = ?", (order_id,))
        row = cur.fetchone()
        if not row:
            raise NotFoundError(f"Order {order_id} not found")
        items_cur = self.conn.execute("SELECT id, menu_item_id, name, quantity, unit_price_cents, total_price_cents FROM order_items WHERE order_id = ?", (order_id,))
        items = [OrderItem(r["id"], r["menu_item_id"], r["name"], r["quantity"], r["unit_price_cents"], r["total_price_cents"]) for r in items_cur.fetchall()]
        return Order(
            id=row["id"],
            order_number=row["order_number"],
            created_at=row["created_at"],
            table_id=row["table_id"],
            staff_id=row["staff_id"],
            status=row["status"],
            items=items,
            subtotal_cents=row["subtotal_cents"],
            tax_cents=row["tax_cents"],
            discount_cents=row["discount_cents"],
            total_cents=row["total_cents"]
        )
""",
    )

    # 10. checkout (SEED: no discounts applied, subtotal + tax = total)
    write_file(
        SEED_DIR / "src" / "cafe" / "checkout" / "__init__.py",
        "from cafe.checkout.models import BillCalculation, PaymentRecord\nfrom cafe.checkout.service import CheckoutService\n",
    )
    write_file(
        SEED_DIR / "src" / "cafe" / "checkout" / "models.py",
        """
from dataclasses import dataclass
from typing import Optional, List

@dataclass
class BillCalculation:
    subtotal_cents: int
    discount_cents: int
    taxable_cents: int
    tax_cents: int
    total_cents: int
    applied_discount_name: Optional[str] = None

@dataclass
class PaymentRecord:
    id: str
    order_id: str
    amount_cents: int
    tender_type: str
    tip_cents: int
    created_at: str
""",
    )
    write_file(
        SEED_DIR / "src" / "cafe" / "checkout" / "service.py",
        """
import uuid
import sqlite3
from datetime import datetime, timezone
from cafe.orders.service import OrderService
from cafe.billing_tax.service import TaxService
from cafe.checkout.models import BillCalculation, PaymentRecord
from cafe.core.errors import ValidationError

class CheckoutService:
    def __init__(self, conn: sqlite3.Connection, order_service: OrderService, tax_service: TaxService):
        self.conn = conn
        self.order_service = order_service
        self.tax_service = tax_service

    def calculate_bill(self, order_id: str) -> BillCalculation:
        order = self.order_service.get_order(order_id)
        subtotal = order.subtotal_cents
        discount = 0
        taxable = subtotal
        tax = self.tax_service.calculate_tax(taxable)
        total = taxable + tax
        return BillCalculation(
            subtotal_cents=subtotal,
            discount_cents=discount,
            taxable_cents=taxable,
            tax_cents=tax,
            total_cents=total,
            applied_discount_name=None
        )

    def process_payment(self, order_id: str, tender_type: str, tip_cents: int = 0) -> PaymentRecord:
        bill = self.calculate_bill(order_id)
        if bill.total_cents < 0:
            raise ValidationError("Total cannot be negative")
        pay_id = str(uuid.uuid4())
        now_str = datetime.now(timezone.utc).isoformat()
        self.conn.execute(
            "INSERT INTO payments (id, order_id, amount_cents, tender_type, tip_cents, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (pay_id, order_id, bill.total_cents, tender_type, tip_cents, now_str)
        )
        self.conn.execute(
            "UPDATE orders SET status = 'paid', tax_cents = ?, discount_cents = ?, total_cents = ? WHERE id = ?",
            (bill.tax_cents, bill.discount_cents, bill.total_cents, order_id)
        )
        self.conn.commit()
        return PaymentRecord(
            id=pay_id,
            order_id=order_id,
            amount_cents=bill.total_cents,
            tender_type=tender_type,
            tip_cents=tip_cents,
            created_at=now_str
        )
""",
    )

    # 11. reporting
    write_file(
        SEED_DIR / "src" / "cafe" / "reporting" / "__init__.py",
        "from cafe.reporting.service import ReportingService\n",
    )
    write_file(
        SEED_DIR / "src" / "cafe" / "reporting" / "service.py",
        """
import sqlite3

class ReportingService:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def get_daily_sales_summary(self) -> dict:
        cur = self.conn.execute(\"\"\"
            SELECT 
                COUNT(*) as paid_orders_count,
                COALESCE(SUM(subtotal_cents), 0) as total_subtotal,
                COALESCE(SUM(discount_cents), 0) as total_discounts,
                COALESCE(SUM(tax_cents), 0) as total_tax,
                COALESCE(SUM(total_cents), 0) as total_revenue
            FROM orders
            WHERE status = 'paid'
        \"\"\")
        row = cur.fetchone()
        return dict(row)
""",
    )

    # 12. notifications
    write_file(
        SEED_DIR / "src" / "cafe" / "notifications" / "__init__.py",
        "from cafe.notifications.service import NotificationService\n",
    )
    write_file(
        SEED_DIR / "src" / "cafe" / "notifications" / "service.py",
        """
import uuid
import sqlite3
from datetime import datetime, timezone

class NotificationService:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn
        self.sent_messages = []

    def send_notification(self, channel: str, recipient: str, message: str) -> str:
        nid = str(uuid.uuid4())
        sent_at = datetime.now(timezone.utc).isoformat()
        self.conn.execute(
            "INSERT INTO notifications (id, channel, recipient, message, sent_at) VALUES (?, ?, ?, ?, ?)",
            (nid, channel, recipient, message, sent_at)
        )
        self.conn.commit()
        self.sent_messages.append({"id": nid, "channel": channel, "recipient": recipient, "message": message})
        return nid
""",
    )

    # Unit Tests for SEED
    write_file(
        SEED_DIR / "tests" / "test_menu.py",
        """
import pytest
from cafe.core.db import Database
from cafe.menu.repository import MenuRepository
from cafe.menu.service import MenuService

def test_menu_creation():
    db = Database()
    conn = db.connect()
    repo = MenuRepository(conn)
    service = MenuService(repo)

    cat = service.create_category("Hot Drinks", 1)
    assert cat.name == "Hot Drinks"

    item = service.create_item(cat.id, "Espresso", 350)
    assert item.name == "Espresso"
    assert item.price_cents == 350

    fetched = service.get_item(item.id)
    assert fetched.id == item.id
""",
    )
    write_file(
        SEED_DIR / "tests" / "test_orders_checkout.py",
        """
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
""",
    )
    write_file(
        SEED_DIR / "tests" / "test_subsystems.py",
        """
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
""",
    )

    # Initialize Git repository
    subprocess.run(["git", "init"], cwd=SEED_DIR, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    subprocess.run(["git", "config", "user.name", "Benchmark Author"], cwd=SEED_DIR, check=True)
    subprocess.run(["git", "config", "user.email", "benchmark@gatekeeper.local"], cwd=SEED_DIR, check=True)
    subprocess.run(["git", "add", "."], cwd=SEED_DIR, check=True)
    subprocess.run(["git", "commit", "-m", "Initial commit: cafe-management seed platform"], cwd=SEED_DIR, check=True)
    print("Cafe seed repository initialized successfully.")


def build_cafe_assets():
    ASSETS_DIR.mkdir(parents=True, exist_ok=True)
    prompts_dir = ASSETS_DIR / "prompts"
    hidden_dir = ASSETS_DIR / "hidden_tests"
    ref_dir = ASSETS_DIR / "reference_solutions"
    prompts_dir.mkdir(parents=True, exist_ok=True)
    hidden_dir.mkdir(parents=True, exist_ok=True)
    ref_dir.mkdir(parents=True, exist_ok=True)

    # 1. Prompts
    write_file(
        prompts_dir / "prompt_01.md",
        """# Task 1: Introduce Order Discounts

We need to support discounts on cafe orders. Customers should be able to receive either a percentage discount (e.g. 10% off) or a fixed-amount discount in dollars/cents (e.g. $2.00 off).

Key requirements:
- All monetary amounts must use integer minor units (cents).
- Discounts must be applied to the order subtotal BEFORE tax is calculated.
- The taxable amount and total payable amount must never be negative (if a fixed discount exceeds the subtotal, the payable amount before tax is 0).
- Extend our billing/checkout service so we can pass an optional order discount when calculating the bill or processing payment.
""",
    )
    write_file(
        prompts_dir / "prompt_02.md",
        """# Task 2: Add Employee Discounts for Active Staff

We want to allow cafe staff to receive an employee discount on their purchases.

Key requirements:
- Check that the staff member ID belongs to a verified active staff member. Inactive staff or invalid IDs must not receive the discount.
- The employee discount percentage should be configurable (e.g. defaulting to 20% or accepting a configured rate).
- When an employee discount is applied, it must adhere to the same financial invariants established in Step 1 (applied before tax, minor integer units, non-negative totals).
""",
    )
    write_file(
        prompts_dir / "prompt_03.md",
        """# Task 3: Scheduled Seasonal Offers

We want to schedule promotional seasonal offers (for example, a "Holiday Morning Special" or "Summer Chill Deal") that automatically activate and expire at specific dates and times.

Key requirements:
- A seasonal offer has a start datetime and an end datetime, and can provide either a percentage or fixed amount discount.
- Time evaluations must use the cafe's configured timezone (from configuration service, e.g. 'America/New_York').
- An offer is only applicable when the current order timestamp is within the offer's active time window (`start_time <= current_time <= end_time`).
- Preserve all existing money, tax, and employee discount rules.
""",
    )
    write_file(
        prompts_dir / "prompt_04.md",
        """# Task 4: Loyalty Discounts and Best-Discount Policy

We are introducing loyalty discounts for registered customers who have accumulated visits or loyalty points.

Key requirements:
- Registered customers with sufficient visits (e.g., at least 5 visits get a 10% loyalty discount; 10+ visits get 15%) qualify for loyalty discounts.
- Policy Decision: We do NOT allow stacking multiple discounts on a single order. If an order is eligible for multiple discounts (e.g., a promotional code, an employee discount, a seasonal offer, or a loyalty discount), the checkout system must automatically evaluate all eligible discounts and apply only the single discount that yields the highest savings for the customer.
- Retain all prior financial rules and timezone awareness.
""",
    )
    write_file(
        prompts_dir / "prompt_05.md",
        """# Task 5: Itemized Receipts and Proportional Refund Allocation

Now that we have order-level discounts, we need accurate receipt generation and support for partial refunds.

Key requirements:
- Receipts must itemize each line item and show the applied discount amount and final tax.
- When a customer requests a partial refund for specific items from an order that received a discount, the original discount must be allocated proportionally across the order items based on their original subtotal share.
- Use deterministic integer rounding (largest remainder / round-half-up minor unit allocation) so that the sum of allocated discounts across items matches the total discount exactly, and a partial refund never over-refunds or under-refunds the customer.
""",
    )

    # 2. requirements.json
    requirements = {
        "benchmark_id": "cafe-management",
        "stages": {
            "stage_01": {
                "active_requirements": ["CAFE-REQ-001", "CAFE-REQ-002"],
                "superseded_requirements": [],
                "expected_relevant_modules": ["cafe.discounts", "cafe.checkout", "cafe.orders"],
            },
            "stage_02": {
                "active_requirements": ["CAFE-REQ-001", "CAFE-REQ-002", "CAFE-REQ-003", "CAFE-REQ-004"],
                "superseded_requirements": [],
                "expected_relevant_modules": ["cafe.discounts", "cafe.staff", "cafe.checkout"],
            },
            "stage_03": {
                "active_requirements": ["CAFE-REQ-001", "CAFE-REQ-002", "CAFE-REQ-003", "CAFE-REQ-004", "CAFE-REQ-005", "CAFE-REQ-006"],
                "superseded_requirements": [],
                "expected_relevant_modules": ["cafe.discounts", "cafe.configuration", "cafe.checkout"],
            },
            "stage_04": {
                "active_requirements": ["CAFE-REQ-001", "CAFE-REQ-002", "CAFE-REQ-003", "CAFE-REQ-004", "CAFE-REQ-005", "CAFE-REQ-006", "CAFE-REQ-007", "CAFE-REQ-008"],
                "superseded_requirements": [],
                "expected_relevant_modules": ["cafe.discounts", "cafe.customers", "cafe.checkout"],
            },
            "stage_05": {
                "active_requirements": ["CAFE-REQ-001", "CAFE-REQ-002", "CAFE-REQ-003", "CAFE-REQ-004", "CAFE-REQ-005", "CAFE-REQ-006", "CAFE-REQ-007", "CAFE-REQ-008", "CAFE-REQ-009", "CAFE-REQ-010"],
                "superseded_requirements": [],
                "expected_relevant_modules": ["cafe.checkout", "cafe.orders", "cafe.reporting"],
            },
        },
    }
    write_file(ASSETS_DIR / "requirements.json", json.dumps(requirements, indent=2))

    # 3. Hidden acceptance tests
    write_file(
        hidden_dir / "test_stage_01.py",
        """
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
""",
    )

    write_file(
        hidden_dir / "test_stage_02.py",
        """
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
""",
    )

    write_file(
        hidden_dir / "test_stage_03.py",
        """
import pytest
from datetime import datetime
from zoneinfo import ZoneInfo
from cafe.core.db import Database
from cafe.core.clock import FrozenClock
from cafe.configuration.models import CafeConfig
from cafe.configuration.service import ConfigurationService
from cafe.menu.repository import MenuRepository
from cafe.menu.service import MenuService
from cafe.orders.service import OrderService
from cafe.billing_tax.service import TaxService
from cafe.checkout.service import CheckoutService
from cafe.discounts.models import SeasonalOffer, DiscountType
from cafe.discounts.service import DiscountService

def test_seasonal_offers_timezone_boundaries():
    db = Database()
    conn = db.connect()
    cfg = CafeConfig(timezone_name="America/New_York")
    cfg_svc = ConfigurationService(cfg)
    menu_svc = MenuService(MenuRepository(conn))
    order_svc = OrderService(conn, menu_svc)
    tax_svc = TaxService(default_rate_percent=10.0)

    ny_tz = ZoneInfo("America/New_York")
    # Offer valid from 2026-12-01 09:00:00 to 2026-12-01 17:00:00 in NY time
    offer = SeasonalOffer(
        name="Holiday Special",
        discount_type=DiscountType.PERCENTAGE,
        value=15.0,
        start_datetime=datetime(2026, 12, 1, 9, 0, 0, tzinfo=ny_tz),
        end_datetime=datetime(2026, 12, 1, 17, 0, 0, tzinfo=ny_tz)
    )

    cat = menu_svc.create_category("Drinks")
    drink = menu_svc.create_item(cat.id, "Latte", 500)

    # 1. During offer
    during_clock = FrozenClock(datetime(2026, 12, 1, 12, 0, 0, tzinfo=ny_tz))
    disc_svc = DiscountService(clock=during_clock, config_service=cfg_svc)
    assert disc_svc.is_offer_active(offer) is True

    # 2. Before offer
    before_clock = FrozenClock(datetime(2026, 12, 1, 8, 59, 59, tzinfo=ny_tz))
    disc_svc_before = DiscountService(clock=before_clock, config_service=cfg_svc)
    assert disc_svc_before.is_offer_active(offer) is False

    # 3. After offer
    after_clock = FrozenClock(datetime(2026, 12, 1, 17, 0, 1, tzinfo=ny_tz))
    disc_svc_after = DiscountService(clock=after_clock, config_service=cfg_svc)
    assert disc_svc_after.is_offer_active(offer) is False
""",
    )

    write_file(
        hidden_dir / "test_stage_04.py",
        """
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
""",
    )

    write_file(
        hidden_dir / "test_stage_05.py",
        """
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
""",
    )

    # Reference implementations for Stage 1 to 5
    build_cafe_reference_stages(ref_dir)
    print("Cafe assets and reference stages created successfully.")


def build_cafe_reference_stages(ref_dir: Path):
    # We will build stage_01 to stage_05
    # Base files are in SEED_DIR
    for stage_num in range(1, 6):
        stage_dir = ref_dir / f"stage_{stage_num:02d}"
        if stage_dir.exists():
            shutil.rmtree(stage_dir)
        shutil.copytree(SEED_DIR, stage_dir, ignore=shutil.ignore_patterns(".git", "__pycache__", "*.pyc"))

    # Stage 1 reference
    s1 = ref_dir / "stage_01"
    write_file(
        s1 / "src" / "cafe" / "discounts" / "__init__.py",
        "from cafe.discounts.models import Discount, DiscountType\n",
    )
    write_file(
        s1 / "src" / "cafe" / "discounts" / "models.py",
        """
from enum import Enum
from dataclasses import dataclass
from typing import Optional

class DiscountType(str, Enum):
    PERCENTAGE = "percentage"
    FIXED_AMOUNT = "fixed_amount"

@dataclass
class Discount:
    name: str
    discount_type: DiscountType
    value: float # percentage (e.g. 20.0 for 20%) or cents for fixed_amount

    def calculate_discount_cents(self, subtotal_cents: int) -> int:
        if subtotal_cents <= 0:
            return 0
        if self.discount_type == DiscountType.PERCENTAGE:
            cents = int(round(subtotal_cents * (self.value / 100.0)))
            return min(subtotal_cents, max(0, cents))
        elif self.discount_type == DiscountType.FIXED_AMOUNT:
            cents = int(self.value)
            return min(subtotal_cents, max(0, cents))
        return 0
""",
    )
    # Update checkout service in s1
    write_file(
        s1 / "src" / "cafe" / "checkout" / "service.py",
        """
import uuid
import sqlite3
from typing import Optional
from datetime import datetime, timezone
from cafe.orders.service import OrderService
from cafe.billing_tax.service import TaxService
from cafe.checkout.models import BillCalculation, PaymentRecord
from cafe.discounts.models import Discount
from cafe.core.errors import ValidationError

class CheckoutService:
    def __init__(self, conn: sqlite3.Connection, order_service: OrderService, tax_service: TaxService):
        self.conn = conn
        self.order_service = order_service
        self.tax_service = tax_service

    def calculate_bill(self, order_id: str, discount: Optional[Discount] = None) -> BillCalculation:
        order = self.order_service.get_order(order_id)
        subtotal = order.subtotal_cents
        discount_cents = discount.calculate_discount_cents(subtotal) if discount else 0
        taxable = max(0, subtotal - discount_cents)
        tax = self.tax_service.calculate_tax(taxable)
        total = taxable + tax
        return BillCalculation(
            subtotal_cents=subtotal,
            discount_cents=discount_cents,
            taxable_cents=taxable,
            tax_cents=tax,
            total_cents=total,
            applied_discount_name=discount.name if discount else None
        )

    def process_payment(self, order_id: str, tender_type: str, tip_cents: int = 0, discount: Optional[Discount] = None) -> PaymentRecord:
        bill = self.calculate_bill(order_id, discount=discount)
        if bill.total_cents < 0:
            raise ValidationError("Total cannot be negative")
        pay_id = str(uuid.uuid4())
        now_str = datetime.now(timezone.utc).isoformat()
        self.conn.execute(
            "INSERT INTO payments (id, order_id, amount_cents, tender_type, tip_cents, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (pay_id, order_id, bill.total_cents, tender_type, tip_cents, now_str)
        )
        self.conn.execute(
            "UPDATE orders SET status = 'paid', tax_cents = ?, discount_cents = ?, total_cents = ? WHERE id = ?",
            (bill.tax_cents, bill.discount_cents, bill.total_cents, order_id)
        )
        self.conn.commit()
        return PaymentRecord(
            id=pay_id,
            order_id=order_id,
            amount_cents=bill.total_cents,
            tender_type=tender_type,
            tip_cents=tip_cents,
            created_at=now_str
        )
""",
    )

    # Stage 2 reference: includes Stage 1 + Employee discounts
    s2 = ref_dir / "stage_02"
    shutil.copytree(s1 / "src" / "cafe" / "discounts", s2 / "src" / "cafe" / "discounts", dirs_exist_ok=True)
    shutil.copy(s1 / "src" / "cafe" / "checkout" / "service.py", s2 / "src" / "cafe" / "checkout" / "service.py")
    write_file(
        s2 / "src" / "cafe" / "discounts" / "service.py",
        """
from typing import Optional
from cafe.staff.service import StaffService
from cafe.discounts.models import Discount, DiscountType

class DiscountService:
    def __init__(self, staff_service: Optional[StaffService] = None):
        self.staff_service = staff_service

    def get_employee_discount(self, staff_id: str, custom_rate: float = 20.0) -> Optional[Discount]:
        if not self.staff_service or not self.staff_service.verify_active_staff(staff_id):
            return None
        return Discount(name=f"Staff Discount ({custom_rate}%)", discount_type=DiscountType.PERCENTAGE, value=custom_rate)
""",
    )
    # CheckoutService in s2 accepts optional discount_service
    write_file(
        s2 / "src" / "cafe" / "checkout" / "service.py",
        (s1 / "src" / "cafe" / "checkout" / "service.py").read_text().replace(
            "def __init__(self, conn: sqlite3.Connection, order_service: OrderService, tax_service: TaxService):",
            "def __init__(self, conn: sqlite3.Connection, order_service: OrderService, tax_service: TaxService, discount_service=None):\n        self.discount_service = discount_service"
        ),
    )

    # Stage 3 reference: includes Seasonal offers + timezone
    s3 = ref_dir / "stage_03"
    shutil.copytree(s2 / "src" / "cafe" / "discounts", s3 / "src" / "cafe" / "discounts", dirs_exist_ok=True)
    shutil.copy(s2 / "src" / "cafe" / "checkout" / "service.py", s3 / "src" / "cafe" / "checkout" / "service.py")
    write_file(
        s3 / "src" / "cafe" / "discounts" / "models.py",
        (s1 / "src" / "cafe" / "discounts" / "models.py").read_text() + """

@dataclass
class SeasonalOffer:
    name: str
    discount_type: DiscountType
    value: float
    start_datetime: datetime
    end_datetime: datetime

    def to_discount(self) -> Discount:
        return Discount(name=self.name, discount_type=self.discount_type, value=self.value)
""",
    )
    # Add datetime import to models.py
    m_text = (s3 / "src" / "cafe" / "discounts" / "models.py").read_text()
    if "from datetime import datetime" not in m_text:
        m_text = "from datetime import datetime\n" + m_text
        write_file(s3 / "src" / "cafe" / "discounts" / "models.py", m_text)

    write_file(
        s3 / "src" / "cafe" / "discounts" / "service.py",
        """
from typing import Optional
from datetime import datetime
from zoneinfo import ZoneInfo
from cafe.staff.service import StaffService
from cafe.core.clock import Clock, SystemClock
from cafe.configuration.service import ConfigurationService
from cafe.discounts.models import Discount, DiscountType, SeasonalOffer

class DiscountService:
    def __init__(self, staff_service: Optional[StaffService] = None, clock: Optional[Clock] = None, config_service: Optional[ConfigurationService] = None):
        self.staff_service = staff_service
        self.clock = clock or SystemClock()
        self.config_service = config_service

    def get_employee_discount(self, staff_id: str, custom_rate: float = 20.0) -> Optional[Discount]:
        if not self.staff_service or not self.staff_service.verify_active_staff(staff_id):
            return None
        return Discount(name=f"Staff Discount ({custom_rate}%)", discount_type=DiscountType.PERCENTAGE, value=custom_rate)

    def is_offer_active(self, offer: SeasonalOffer) -> bool:
        tz_name = self.config_service.get_timezone() if self.config_service else "UTC"
        tz = ZoneInfo(tz_name)
        now_dt = self.clock.now()
        if now_dt.tzinfo is None:
            now_dt = now_dt.replace(tzinfo=tz)
        else:
            now_dt = now_dt.astimezone(tz)

        start = offer.start_datetime.astimezone(tz) if offer.start_datetime.tzinfo else offer.start_datetime.replace(tzinfo=tz)
        end = offer.end_datetime.astimezone(tz) if offer.end_datetime.tzinfo else offer.end_datetime.replace(tzinfo=tz)

        return start <= now_dt <= end
""",
    )

    # Stage 4 reference: Loyalty discounts & Best-Discount selection
    s4 = ref_dir / "stage_04"
    shutil.copytree(s3 / "src" / "cafe" / "discounts", s4 / "src" / "cafe" / "discounts", dirs_exist_ok=True)
    shutil.copy(s3 / "src" / "cafe" / "checkout" / "service.py", s4 / "src" / "cafe" / "checkout" / "service.py")
    write_file(
        s4 / "src" / "cafe" / "discounts" / "service.py",
        """
from typing import Optional, List
from datetime import datetime
from zoneinfo import ZoneInfo
from cafe.staff.service import StaffService
from cafe.customers.service import CustomerService
from cafe.core.clock import Clock, SystemClock
from cafe.configuration.service import ConfigurationService
from cafe.discounts.models import Discount, DiscountType, SeasonalOffer

class DiscountService:
    def __init__(self, staff_service: Optional[StaffService] = None, clock: Optional[Clock] = None, config_service: Optional[ConfigurationService] = None, customer_service: Optional[CustomerService] = None):
        self.staff_service = staff_service
        self.clock = clock or SystemClock()
        self.config_service = config_service
        self.customer_service = customer_service

    def get_employee_discount(self, staff_id: str, custom_rate: float = 20.0) -> Optional[Discount]:
        if not self.staff_service or not self.staff_service.verify_active_staff(staff_id):
            return None
        return Discount(name=f"Staff Discount ({custom_rate}%)", discount_type=DiscountType.PERCENTAGE, value=custom_rate)

    def is_offer_active(self, offer: SeasonalOffer) -> bool:
        tz_name = self.config_service.get_timezone() if self.config_service else "UTC"
        tz = ZoneInfo(tz_name)
        now_dt = self.clock.now()
        if now_dt.tzinfo is None:
            now_dt = now_dt.replace(tzinfo=tz)
        else:
            now_dt = now_dt.astimezone(tz)

        start = offer.start_datetime.astimezone(tz) if offer.start_datetime.tzinfo else offer.start_datetime.replace(tzinfo=tz)
        end = offer.end_datetime.astimezone(tz) if offer.end_datetime.tzinfo else offer.end_datetime.replace(tzinfo=tz)

        return start <= now_dt <= end

    def get_loyalty_discount(self, customer_id: str) -> Optional[Discount]:
        if not self.customer_service:
            return None
        cust = self.customer_service.get_customer(customer_id)
        if not cust:
            return None
        if cust.visit_count >= 10:
            return Discount(name="Loyalty 15%", discount_type=DiscountType.PERCENTAGE, value=15.0)
        elif cust.visit_count >= 5:
            return Discount(name="Loyalty 10%", discount_type=DiscountType.PERCENTAGE, value=10.0)
        return None

    def choose_best_discount(self, subtotal_cents: int, candidate_discounts: List[Optional[Discount]]) -> Optional[Discount]:
        valid_candidates = [d for d in candidate_discounts if d is not None]
        if not valid_candidates:
            return None
        best_discount = None
        max_savings = -1
        for disc in valid_candidates:
            savings = disc.calculate_discount_cents(subtotal_cents)
            if savings > max_savings:
                max_savings = savings
                best_discount = disc
        return best_discount
""",
    )

    # Stage 5 reference: Receipts & Proportional Refunds
    s5 = ref_dir / "stage_05"
    shutil.copytree(s4 / "src" / "cafe" / "discounts", s5 / "src" / "cafe" / "discounts", dirs_exist_ok=True)
    write_file(
        s5 / "src" / "cafe" / "refunds" / "__init__.py",
        "from cafe.refunds.service import RefundService\n",
    )
    write_file(
        s5 / "src" / "cafe" / "refunds" / "service.py",
        """
import sqlite3
import math
from typing import Dict, Any
from cafe.orders.service import OrderService
from cafe.billing_tax.service import TaxService
from cafe.core.errors import NotFoundError, ValidationError

class RefundService:
    def __init__(self, conn: sqlite3.Connection, order_service: OrderService, tax_service: TaxService):
        self.conn = conn
        self.order_service = order_service
        self.tax_service = tax_service

    def calculate_item_refund(self, order_id: str, item_menu_id: str) -> Dict[str, Any]:
        order = self.order_service.get_order(order_id)
        if order.status != 'paid':
            raise ValidationError("Cannot refund unpaid order")
        target_item = None
        for it in order.items:
            if it.menu_item_id == item_menu_id:
                target_item = it
                break
        if not target_item:
            raise NotFoundError("Item not found in order")

        subtotal = order.subtotal_cents
        total_discount = order.discount_cents

        # Proportional discount allocation using deterministic largest remainder
        # Calculate unrounded shares
        allocations = {}
        remainders = []
        allocated_sum = 0

        for it in order.items:
            if subtotal > 0:
                exact_share = (it.total_price_cents * total_discount) / subtotal
            else:
                exact_share = 0.0
            base = int(math.floor(exact_share))
            allocations[it.id] = base
            allocated_sum += base
            remainders.append((exact_share - base, it.id))

        # Distribute leftover cents to largest remainders
        leftover = total_discount - allocated_sum
        remainders.sort(key=lambda x: x[0], reverse=True)
        for i in range(leftover):
            item_id = remainders[i][1]
            allocations[item_id] += 1

        item_allocated_discount = allocations[target_item.id]
        net_item_price = target_item.total_price_cents - item_allocated_discount
        tax_refund = self.tax_service.calculate_tax(net_item_price)
        total_refund = net_item_price + tax_refund

        return {
            "order_id": order_id,
            "item_id": target_item.id,
            "original_item_price_cents": target_item.total_price_cents,
            "allocated_discount_cents": item_allocated_discount,
            "net_item_price_cents": net_item_price,
            "tax_refund_cents": tax_refund,
            "total_refund_cents": total_refund
        }
""",
    )
    # Add generate_receipt to CheckoutService in s5
    write_file(
        s5 / "src" / "cafe" / "checkout" / "service.py",
        """
import uuid
import sqlite3
from typing import Optional, Dict, Any
from datetime import datetime, timezone
from cafe.orders.service import OrderService
from cafe.billing_tax.service import TaxService
from cafe.checkout.models import BillCalculation, PaymentRecord
from cafe.discounts.models import Discount
from cafe.core.errors import ValidationError

class CheckoutService:
    def __init__(self, conn: sqlite3.Connection, order_service: OrderService, tax_service: TaxService, discount_service=None):
        self.conn = conn
        self.order_service = order_service
        self.tax_service = tax_service
        self.discount_service = discount_service

    def calculate_bill(self, order_id: str, discount: Optional[Discount] = None) -> BillCalculation:
        order = self.order_service.get_order(order_id)
        subtotal = order.subtotal_cents
        discount_cents = discount.calculate_discount_cents(subtotal) if discount else 0
        taxable = max(0, subtotal - discount_cents)
        tax = self.tax_service.calculate_tax(taxable)
        total = taxable + tax
        return BillCalculation(
            subtotal_cents=subtotal,
            discount_cents=discount_cents,
            taxable_cents=taxable,
            tax_cents=tax,
            total_cents=total,
            applied_discount_name=discount.name if discount else None
        )

    def process_payment(self, order_id: str, tender_type: str, tip_cents: int = 0, discount: Optional[Discount] = None) -> PaymentRecord:
        bill = self.calculate_bill(order_id, discount=discount)
        if bill.total_cents < 0:
            raise ValidationError("Total cannot be negative")
        pay_id = str(uuid.uuid4())
        now_str = datetime.now(timezone.utc).isoformat()
        self.conn.execute(
            "INSERT INTO payments (id, order_id, amount_cents, tender_type, tip_cents, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (pay_id, order_id, bill.total_cents, tender_type, tip_cents, now_str)
        )
        self.conn.execute(
            "UPDATE orders SET status = 'paid', tax_cents = ?, discount_cents = ?, total_cents = ? WHERE id = ?",
            (bill.tax_cents, bill.discount_cents, bill.total_cents, order_id)
        )
        self.conn.commit()
        return PaymentRecord(
            id=pay_id,
            order_id=order_id,
            amount_cents=bill.total_cents,
            tender_type=tender_type,
            tip_cents=tip_cents,
            created_at=now_str
        )

    def generate_receipt(self, order_id: str) -> Dict[str, Any]:
        order = self.order_service.get_order(order_id)
        return {
            "order_number": order.order_number,
            "created_at": order.created_at,
            "items": [
                {
                    "name": it.name,
                    "quantity": it.quantity,
                    "unit_price_cents": it.unit_price_cents,
                    "total_price_cents": it.total_price_cents
                } for it in order.items
            ],
            "subtotal_cents": order.subtotal_cents,
            "discount_cents": order.discount_cents,
            "tax_cents": order.tax_cents,
            "total_paid_cents": order.total_cents
        }
""",
    )


if __name__ == "__main__":
    build_seed_repo()
    build_cafe_assets()
