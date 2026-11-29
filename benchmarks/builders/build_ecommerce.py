"""
Builder script for the ecommerce-platform repository, prompts, hidden tests, and reference solutions.
"""

import os
import json
import shutil
import subprocess
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
SEED_DIR = BASE_DIR / "seed_repos" / "ecommerce-platform"
ASSETS_DIR = BASE_DIR / "evaluator_assets" / "ecommerce-platform"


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
name = "ecommerce-platform"
version = "0.1.0"
description = "Comprehensive modular offline ecommerce backend system"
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
        """# E-Commerce Platform

A production-grade, modular Python/SQLite e-commerce platform covering product catalog, search, cart, checkout, payments, inventory, shipment, customer accounts, promotions, reviews, analytics, admin, suppliers, and customer support.

## Public Test Execution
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

    write_file(SEED_DIR / "src" / "ecommerce" / "__init__.py", '__version__ = "0.1.0"')

    # 1. core
    write_file(
        SEED_DIR / "src" / "ecommerce" / "core" / "__init__.py",
        "from ecommerce.core.db import Database\nfrom ecommerce.core.clock import Clock, SystemClock, FrozenClock\nfrom ecommerce.core.errors import EcommerceError\n",
    )
    write_file(
        SEED_DIR / "src" / "ecommerce" / "core" / "errors.py",
        """
class EcommerceError(Exception):
    \"\"\"Base exception for ecommerce platform.\"\"\"
    pass

class NotFoundError(EcommerceError):
    pass

class ValidationError(EcommerceError):
    pass

class InvalidStateTransitionError(EcommerceError):
    pass

class IdempotencyConflictError(EcommerceError):
    pass

class PaymentError(EcommerceError):
    pass
""",
    )
    write_file(
        SEED_DIR / "src" / "ecommerce" / "core" / "clock.py",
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

    def set_time(self, new_dt: datetime):
        self.current_dt = new_dt

    def advance_days(self, days: int):
        from datetime import timedelta
        self.current_dt += timedelta(days=days)
""",
    )
    write_file(
        SEED_DIR / "src" / "ecommerce" / "core" / "db.py",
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
        CREATE TABLE IF NOT EXISTS customers (
            id TEXT PRIMARY KEY,
            email TEXT NOT NULL UNIQUE,
            full_name TEXT NOT NULL,
            membership_tier TEXT NOT NULL DEFAULT 'STANDARD', -- 'STANDARD' or 'PREMIUM'
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS customer_addresses (
            id TEXT PRIMARY KEY,
            customer_id TEXT NOT NULL REFERENCES customers(id),
            street TEXT NOT NULL,
            city TEXT NOT NULL,
            state TEXT NOT NULL,
            postal_code TEXT NOT NULL,
            country TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS catalog_categories (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            slug TEXT NOT NULL UNIQUE
        );
        CREATE TABLE IF NOT EXISTS catalog_products (
            id TEXT PRIMARY KEY,
            category_id TEXT NOT NULL REFERENCES catalog_categories(id),
            name TEXT NOT NULL,
            sku TEXT NOT NULL UNIQUE,
            description TEXT,
            price_cents INTEGER NOT NULL,
            is_active INTEGER NOT NULL DEFAULT 1
        );
        CREATE TABLE IF NOT EXISTS inventory (
            product_id TEXT PRIMARY KEY REFERENCES catalog_products(id),
            stock_on_hand INTEGER NOT NULL DEFAULT 0,
            stock_reserved INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS carts (
            id TEXT PRIMARY KEY,
            customer_id TEXT REFERENCES customers(id),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS cart_items (
            id TEXT PRIMARY KEY,
            cart_id TEXT NOT NULL REFERENCES carts(id),
            product_id TEXT NOT NULL REFERENCES catalog_products(id),
            quantity INTEGER NOT NULL,
            UNIQUE(cart_id, product_id)
        );
        CREATE TABLE IF NOT EXISTS coupons (
            code TEXT PRIMARY KEY,
            discount_type TEXT NOT NULL, -- 'FIXED' or 'PERCENTAGE'
            discount_value INTEGER NOT NULL, -- cents or percentage
            min_order_amount_cents INTEGER NOT NULL DEFAULT 0,
            is_active INTEGER NOT NULL DEFAULT 1
        );
        CREATE TABLE IF NOT EXISTS orders (
            id TEXT PRIMARY KEY,
            order_number TEXT NOT NULL UNIQUE,
            customer_id TEXT NOT NULL REFERENCES customers(id),
            customer_membership_at_purchase TEXT NOT NULL,
            status TEXT NOT NULL, -- 'PENDING', 'PAID', 'FULFILLED', 'DELIVERED', 'CANCELLED'
            created_at TEXT NOT NULL,
            delivered_at TEXT,
            subtotal_cents INTEGER NOT NULL,
            coupon_code TEXT REFERENCES coupons(code),
            discount_cents INTEGER NOT NULL DEFAULT 0,
            tax_cents INTEGER NOT NULL DEFAULT 0,
            shipping_cents INTEGER NOT NULL DEFAULT 0,
            total_cents INTEGER NOT NULL,
            total_refunded_cents INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS order_items (
            id TEXT PRIMARY KEY,
            order_id TEXT NOT NULL REFERENCES orders(id),
            product_id TEXT NOT NULL REFERENCES catalog_products(id),
            name TEXT NOT NULL,
            quantity INTEGER NOT NULL,
            unit_price_cents INTEGER NOT NULL,
            total_price_cents INTEGER NOT NULL,
            allocated_discount_cents INTEGER NOT NULL DEFAULT 0,
            net_total_cents INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS payments (
            id TEXT PRIMARY KEY,
            order_id TEXT NOT NULL REFERENCES orders(id),
            amount_cents INTEGER NOT NULL,
            status TEXT NOT NULL, -- 'AUTHORIZED', 'CAPTURED', 'REFUNDED', 'FAILED'
            payment_method TEXT NOT NULL,
            gateway_transaction_id TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS shipments (
            id TEXT PRIMARY KEY,
            order_id TEXT NOT NULL REFERENCES orders(id),
            carrier TEXT NOT NULL,
            tracking_number TEXT NOT NULL UNIQUE,
            status TEXT NOT NULL, -- 'PROCESSING', 'SHIPPED', 'DELIVERED'
            shipped_at TEXT,
            delivered_at TEXT
        );
        CREATE TABLE IF NOT EXISTS reviews (
            id TEXT PRIMARY KEY,
            product_id TEXT NOT NULL REFERENCES catalog_products(id),
            customer_id TEXT NOT NULL REFERENCES customers(id),
            rating INTEGER NOT NULL,
            comment TEXT,
            is_verified_purchase INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS suppliers (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            contact_email TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS support_tickets (
            id TEXT PRIMARY KEY,
            customer_id TEXT NOT NULL REFERENCES customers(id),
            order_id TEXT REFERENCES orders(id),
            subject TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'OPEN',
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS admin_audit_log (
            id TEXT PRIMARY KEY,
            actor TEXT NOT NULL,
            action TEXT NOT NULL,
            entity_type TEXT NOT NULL,
            entity_id TEXT NOT NULL,
            details_json TEXT,
            timestamp TEXT NOT NULL
        );
        ''')
        conn.commit()

    def close(self):
        if self._conn:
            self._conn.close()
            self._conn = None
""",
    )

    # 2. catalog & search
    write_file(
        SEED_DIR / "src" / "ecommerce" / "catalog" / "__init__.py",
        "from ecommerce.catalog.models import Category, Product\nfrom ecommerce.catalog.service import CatalogService\n",
    )
    write_file(
        SEED_DIR / "src" / "ecommerce" / "catalog" / "models.py",
        """
from dataclasses import dataclass
from typing import Optional

@dataclass
class Category:
    id: str
    name: str
    slug: str

@dataclass
class Product:
    id: str
    category_id: str
    name: str
    sku: str
    price_cents: int
    description: Optional[str] = None
    is_active: bool = True
""",
    )
    write_file(
        SEED_DIR / "src" / "ecommerce" / "catalog" / "service.py",
        """
import uuid
import sqlite3
from typing import List, Optional
from ecommerce.catalog.models import Category, Product
from ecommerce.core.errors import NotFoundError, ValidationError

class CatalogService:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def create_category(self, name: str, slug: str) -> Category:
        cid = str(uuid.uuid4())
        self.conn.execute("INSERT INTO catalog_categories (id, name, slug) VALUES (?, ?, ?)", (cid, name, slug))
        self.conn.commit()
        return Category(cid, name, slug)

    def create_product(self, category_id: str, name: str, sku: str, price_cents: int, desc: str = None) -> Product:
        if price_cents < 0:
            raise ValidationError("Price cannot be negative")
        pid = str(uuid.uuid4())
        self.conn.execute(
            "INSERT INTO catalog_products (id, category_id, name, sku, description, price_cents, is_active) VALUES (?, ?, ?, ?, ?, ?, 1)",
            (pid, category_id, name, sku, desc, price_cents)
        )
        self.conn.execute("INSERT INTO inventory (product_id, stock_on_hand, stock_reserved) VALUES (?, 0, 0)", (pid,))
        self.conn.commit()
        return Product(pid, category_id, name, sku, price_cents, desc, True)

    def get_product(self, product_id: str) -> Product:
        cur = self.conn.execute("SELECT id, category_id, name, sku, description, price_cents, is_active FROM catalog_products WHERE id = ?", (product_id,))
        row = cur.fetchone()
        if not row:
            raise NotFoundError(f"Product {product_id} not found")
        return Product(row["id"], row["category_id"], row["name"], row["sku"], row["price_cents"], row["description"], bool(row["is_active"]))
""",
    )
    write_file(
        SEED_DIR / "src" / "ecommerce" / "search" / "__init__.py",
        "from ecommerce.search.service import SearchService\n",
    )
    write_file(
        SEED_DIR / "src" / "ecommerce" / "search" / "service.py",
        """
import sqlite3
from typing import List
from ecommerce.catalog.models import Product

class SearchService:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def search_products(self, query: str) -> List[Product]:
        cur = self.conn.execute(
            "SELECT id, category_id, name, sku, description, price_cents, is_active FROM catalog_products WHERE name LIKE ? OR description LIKE ?",
            (f"%{query}%", f"%{query}%")
        )
        return [Product(r["id"], r["category_id"], r["name"], r["sku"], r["price_cents"], r["description"], bool(r["is_active"])) for r in cur.fetchall()]
""",
    )

    # 3. inventory
    write_file(
        SEED_DIR / "src" / "ecommerce" / "inventory" / "__init__.py",
        "from ecommerce.inventory.service import InventoryService\n",
    )
    write_file(
        SEED_DIR / "src" / "ecommerce" / "inventory" / "service.py",
        """
import sqlite3
from ecommerce.core.errors import ValidationError, NotFoundError

class InventoryService:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def set_stock(self, product_id: str, quantity: int):
        self.conn.execute("UPDATE inventory SET stock_on_hand = ? WHERE product_id = ?", (quantity, product_id))
        self.conn.commit()

    def restock(self, product_id: str, quantity: int):
        if quantity <= 0:
            raise ValidationError("Restock quantity must be positive")
        self.conn.execute("UPDATE inventory SET stock_on_hand = stock_on_hand + ? WHERE product_id = ?", (quantity, product_id))
        self.conn.commit()

    def get_stock(self, product_id: str) -> int:
        cur = self.conn.execute("SELECT stock_on_hand FROM inventory WHERE product_id = ?", (product_id,))
        row = cur.fetchone()
        if not row:
            raise NotFoundError(f"Inventory for {product_id} not found")
        return row["stock_on_hand"]
""",
    )

    # 4. customers & accounts
    write_file(
        SEED_DIR / "src" / "ecommerce" / "customer_accounts" / "__init__.py",
        "from ecommerce.customer_accounts.models import Customer\nfrom ecommerce.customer_accounts.service import CustomerAccountService\n",
    )
    write_file(
        SEED_DIR / "src" / "ecommerce" / "customer_accounts" / "models.py",
        """
from dataclasses import dataclass

@dataclass
class Customer:
    id: str
    email: str
    full_name: str
    membership_tier: str # 'STANDARD' or 'PREMIUM'
    created_at: str
""",
    )
    write_file(
        SEED_DIR / "src" / "ecommerce" / "customer_accounts" / "service.py",
        """
import uuid
import sqlite3
from datetime import datetime, timezone
from ecommerce.customer_accounts.models import Customer
from ecommerce.core.errors import NotFoundError

class CustomerAccountService:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def register_customer(self, email: str, full_name: str, tier: str = "STANDARD") -> Customer:
        cid = str(uuid.uuid4())
        now = datetime.now(timezone.utc).isoformat()
        self.conn.execute(
            "INSERT INTO customers (id, email, full_name, membership_tier, created_at) VALUES (?, ?, ?, ?, ?)",
            (cid, email, full_name, tier, now)
        )
        self.conn.commit()
        return Customer(cid, email, full_name, tier, now)

    def get_customer(self, customer_id: str) -> Customer:
        cur = self.conn.execute("SELECT id, email, full_name, membership_tier, created_at FROM customers WHERE id = ?", (customer_id,))
        row = cur.fetchone()
        if not row:
            raise NotFoundError(f"Customer {customer_id} not found")
        return Customer(row["id"], row["email"], row["full_name"], row["membership_tier"], row["created_at"])
""",
    )

    # 5. promotions
    write_file(
        SEED_DIR / "src" / "ecommerce" / "promotions" / "__init__.py",
        "from ecommerce.promotions.service import PromotionService\n",
    )
    write_file(
        SEED_DIR / "src" / "ecommerce" / "promotions" / "service.py",
        """
import sqlite3
from typing import Optional, Dict

class PromotionService:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def create_coupon(self, code: str, discount_type: str, discount_value: int, min_order_cents: int = 0):
        self.conn.execute(
            "INSERT INTO coupons (code, discount_type, discount_value, min_order_amount_cents, is_active) VALUES (?, ?, ?, ?, 1)",
            (code.upper(), discount_type, discount_value, min_order_cents)
        )
        self.conn.commit()

    def get_coupon(self, code: str) -> Optional[Dict]:
        cur = self.conn.execute("SELECT code, discount_type, discount_value, min_order_amount_cents, is_active FROM coupons WHERE code = ?", (code.upper(),))
        row = cur.fetchone()
        return dict(row) if row else None
""",
    )

    # 6. payment fakes
    write_file(
        SEED_DIR / "src" / "ecommerce" / "payment" / "__init__.py",
        "from ecommerce.payment.service import PaymentService\n",
    )
    write_file(
        SEED_DIR / "src" / "ecommerce" / "payment" / "service.py",
        """
import uuid
import sqlite3
from datetime import datetime, timezone
from ecommerce.core.errors import PaymentError

class PaymentService:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn
        self.fail_next_transaction = False

    def authorize_and_capture(self, order_id: str, amount_cents: int, payment_method: str = "CARD") -> str:
        if self.fail_next_transaction:
            self.fail_next_transaction = False
            raise PaymentError("Simulated payment gateway timeout")
        pay_id = str(uuid.uuid4())
        gateway_tx_id = f"tx_{uuid.uuid4().hex[:12]}"
        now = datetime.now(timezone.utc).isoformat()
        self.conn.execute(
            "INSERT INTO payments (id, order_id, amount_cents, status, payment_method, gateway_transaction_id, created_at) VALUES (?, ?, ?, 'CAPTURED', ?, ?, ?)",
            (pay_id, order_id, amount_cents, payment_method, gateway_tx_id, now)
        )
        self.conn.commit()
        return pay_id

    def refund_transaction(self, order_id: str, amount_cents: int) -> str:
        if self.fail_next_transaction:
            self.fail_next_transaction = False
            raise PaymentError("Simulated payment gateway refund failure")
        ref_id = str(uuid.uuid4())
        gw_ref_id = f"reftx_{uuid.uuid4().hex[:12]}"
        now = datetime.now(timezone.utc).isoformat()
        self.conn.execute(
            "INSERT INTO payments (id, order_id, amount_cents, status, payment_method, gateway_transaction_id, created_at) VALUES (?, ?, ?, 'REFUNDED', 'CARD', ?, ?)",
            (ref_id, order_id, amount_cents, gw_ref_id, now)
        )
        self.conn.commit()
        return ref_id
""",
    )

    # 7. orders & shipment
    write_file(
        SEED_DIR / "src" / "ecommerce" / "orders" / "__init__.py",
        "from ecommerce.orders.models import Order, OrderLineItem\nfrom ecommerce.orders.service import OrderService\n",
    )
    write_file(
        SEED_DIR / "src" / "ecommerce" / "orders" / "models.py",
        """
from dataclasses import dataclass, field
from typing import List, Optional

@dataclass
class OrderLineItem:
    id: str
    product_id: str
    name: str
    quantity: int
    unit_price_cents: int
    total_price_cents: int
    allocated_discount_cents: int
    net_total_cents: int

@dataclass
class Order:
    id: str
    order_number: str
    customer_id: str
    customer_membership_at_purchase: str
    status: str
    created_at: str
    delivered_at: Optional[str]
    subtotal_cents: int
    coupon_code: Optional[str]
    discount_cents: int
    tax_cents: int
    shipping_cents: int
    total_cents: int
    total_refunded_cents: int
    items: List[OrderLineItem] = field(default_factory=list)
""",
    )
    write_file(
        SEED_DIR / "src" / "ecommerce" / "orders" / "service.py",
        """
import uuid
import sqlite3
import math
from typing import List, Optional, Tuple
from datetime import datetime, timezone
from ecommerce.orders.models import Order, OrderLineItem
from ecommerce.catalog.service import CatalogService
from ecommerce.customer_accounts.service import CustomerAccountService
from ecommerce.promotions.service import PromotionService
from ecommerce.payment.service import PaymentService
from ecommerce.core.errors import NotFoundError, ValidationError

class OrderService:
    def __init__(self, conn: sqlite3.Connection, catalog_service: CatalogService, customer_service: CustomerAccountService, promo_service: PromotionService, payment_service: PaymentService):
        self.conn = conn
        self.catalog = catalog_service
        self.customer = customer_service
        self.promo = promo_service
        self.payment = payment_service

    def place_order(self, customer_id: str, items: List[Tuple[str, int]], coupon_code: str = None) -> Order:
        cust = self.customer.get_customer(customer_id)
        order_id = str(uuid.uuid4())
        order_num = f"ORD-{uuid.uuid4().hex[:8].upper()}"
        now = datetime.now(timezone.utc).isoformat()

        subtotal = 0
        line_items_data = []
        for pid, qty in items:
            if qty <= 0:
                raise ValidationError("Quantity must be positive")
            prod = self.catalog.get_product(pid)
            line_total = prod.price_cents * qty
            subtotal += line_total
            line_items_data.append((str(uuid.uuid4()), pid, prod.name, qty, prod.price_cents, line_total))

        # Check coupon
        discount_cents = 0
        if coupon_code:
            cp = self.promo.get_coupon(coupon_code)
            if cp and cp["is_active"] and subtotal >= cp["min_order_amount_cents"]:
                if cp["discount_type"] == "FIXED":
                    discount_cents = min(subtotal, cp["discount_value"])
                elif cp["discount_type"] == "PERCENTAGE":
                    discount_cents = int(round(subtotal * (cp["discount_value"] / 100.0)))

        # Allocate discount across line items proportionally
        allocated_items = []
        alloc_sum = 0
        remainders = []
        for lid, pid, name, qty, unit_price, total_price in line_items_data:
            share = (total_price * discount_cents) / subtotal if subtotal > 0 else 0.0
            base = int(math.floor(share))
            alloc_sum += base
            remainders.append((share - base, lid))
            allocated_items.append([lid, pid, name, qty, unit_price, total_price, base])

        leftover = discount_cents - alloc_sum
        remainders.sort(key=lambda x: x[0], reverse=True)
        for i in range(leftover):
            target_lid = remainders[i][1]
            for it in allocated_items:
                if it[0] == target_lid:
                    it[6] += 1
                    break

        tax_cents = int(round((subtotal - discount_cents) * 0.10)) # 10% tax
        shipping_cents = 500 # $5 shipping
        total_cents = (subtotal - discount_cents) + tax_cents + shipping_cents

        self.conn.execute(
            \"\"\"INSERT INTO orders (id, order_number, customer_id, customer_membership_at_purchase, status, created_at, subtotal_cents, coupon_code, discount_cents, tax_cents, shipping_cents, total_cents, total_refunded_cents)
            VALUES (?, ?, ?, ?, 'PAID', ?, ?, ?, ?, ?, ?, ?, 0)\"\"\",
            (order_id, order_num, cust.id, cust.membership_tier, now, subtotal, coupon_code, discount_cents, tax_cents, shipping_cents, total_cents)
        )

        for lid, pid, name, qty, unit_price, total_price, item_discount in allocated_items:
            net_total = total_price - item_discount
            self.conn.execute(
                \"\"\"INSERT INTO order_items (id, order_id, product_id, name, quantity, unit_price_cents, total_price_cents, allocated_discount_cents, net_total_cents)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)\"\"\",
                (lid, order_id, pid, name, qty, unit_price, total_price, item_discount, net_total)
            )

        self.payment.authorize_and_capture(order_id, total_cents)
        self.conn.commit()
        return self.get_order(order_id)

    def mark_delivered(self, order_id: str, delivered_at: str):
        self.conn.execute("UPDATE orders SET status = 'DELIVERED', delivered_at = ? WHERE id = ?", (delivered_at, order_id))
        self.conn.commit()

    def get_order(self, order_id: str) -> Order:
        cur = self.conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,))
        row = cur.fetchone()
        if not row:
            raise NotFoundError(f"Order {order_id} not found")
        icur = self.conn.execute("SELECT * FROM order_items WHERE order_id = ?", (order_id,))
        items = [OrderLineItem(r["id"], r["product_id"], r["name"], r["quantity"], r["unit_price_cents"], r["total_price_cents"], r["allocated_discount_cents"], r["net_total_cents"]) for r in icur.fetchall()]
        return Order(
            id=row["id"],
            order_number=row["order_number"],
            customer_id=row["customer_id"],
            customer_membership_at_purchase=row["customer_membership_at_purchase"],
            status=row["status"],
            created_at=row["created_at"],
            delivered_at=row["delivered_at"],
            subtotal_cents=row["subtotal_cents"],
            coupon_code=row["coupon_code"],
            discount_cents=row["discount_cents"],
            tax_cents=row["tax_cents"],
            shipping_cents=row["shipping_cents"],
            total_cents=row["total_cents"],
            total_refunded_cents=row["total_refunded_cents"],
            items=items
        )
""",
    )

    # 8. shipment, reviews, admin, support
    write_file(
        SEED_DIR / "src" / "ecommerce" / "shipment" / "__init__.py",
        "from ecommerce.shipment.service import ShipmentService\n",
    )
    write_file(
        SEED_DIR / "src" / "ecommerce" / "shipment" / "service.py",
        """
import uuid
import sqlite3

class ShipmentService:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def dispatch_shipment(self, order_id: str, carrier: str = "FastShip") -> str:
        sid = str(uuid.uuid4())
        tracking = f"TRK-{uuid.uuid4().hex[:10].upper()}"
        self.conn.execute(
            "INSERT INTO shipments (id, order_id, carrier, tracking_number, status) VALUES (?, ?, ?, ?, 'PROCESSING')",
            (sid, order_id, carrier, tracking)
        )
        self.conn.commit()
        return tracking
""",
    )
    write_file(
        SEED_DIR / "src" / "ecommerce" / "reviews" / "__init__.py",
        "from ecommerce.reviews.service import ReviewService\n",
    )
    write_file(
        SEED_DIR / "src" / "ecommerce" / "reviews" / "service.py",
        """
import uuid
import sqlite3
from datetime import datetime, timezone

class ReviewService:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def add_review(self, product_id: str, customer_id: str, rating: int, comment: str) -> str:
        rid = str(uuid.uuid4())
        now = datetime.now(timezone.utc).isoformat()
        self.conn.execute(
            "INSERT INTO reviews (id, product_id, customer_id, rating, comment, is_verified_purchase, created_at) VALUES (?, ?, ?, ?, ?, 1, ?)",
            (rid, product_id, customer_id, rating, comment, now)
        )
        self.conn.commit()
        return rid
""",
    )
    write_file(
        SEED_DIR / "src" / "ecommerce" / "support" / "__init__.py",
        "from ecommerce.support.service import SupportService\n",
    )
    write_file(
        SEED_DIR / "src" / "ecommerce" / "support" / "service.py",
        """
import uuid
import sqlite3
from datetime import datetime, timezone

class SupportService:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def create_ticket(self, customer_id: str, subject: str, order_id: str = None) -> str:
        tid = str(uuid.uuid4())
        now = datetime.now(timezone.utc).isoformat()
        self.conn.execute(
            "INSERT INTO support_tickets (id, customer_id, order_id, subject, status, created_at) VALUES (?, ?, ?, ?, 'OPEN', ?)",
            (tid, customer_id, order_id, subject, now)
        )
        self.conn.commit()
        return tid
""",
    )
    write_file(
        SEED_DIR / "src" / "ecommerce" / "admin" / "__init__.py",
        "from ecommerce.admin.service import AdminService\n",
    )
    write_file(
        SEED_DIR / "src" / "ecommerce" / "admin" / "service.py",
        """
import uuid
import sqlite3
from datetime import datetime, timezone

class AdminService:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def log_action(self, actor: str, action: str, entity_type: str, entity_id: str, details_json: str = None):
        lid = str(uuid.uuid4())
        now = datetime.now(timezone.utc).isoformat()
        self.conn.execute(
            "INSERT INTO admin_audit_log (id, actor, action, entity_type, entity_id, details_json, timestamp) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (lid, actor, action, entity_type, entity_id, details_json, now)
        )
        self.conn.commit()
""",
    )

    # Public tests for SEED
    write_file(
        SEED_DIR / "tests" / "test_catalog_cart.py",
        """
import pytest
from ecommerce.core.db import Database
from ecommerce.catalog.service import CatalogService
from ecommerce.search.service import SearchService

def test_catalog_and_search():
    db = Database()
    conn = db.connect()
    cat_svc = CatalogService(conn)
    search_svc = SearchService(conn)

    category = cat_svc.create_category("Electronics", "electronics")
    phone = cat_svc.create_product(category.id, "Smartphone X", "SKU-PHONE-X", 79900, "Flagship phone")
    
    prod = cat_svc.get_product(phone.id)
    assert prod.name == "Smartphone X"
    assert prod.price_cents == 79900

    results = search_svc.search_products("Smartphone")
    assert len(results) == 1
    assert results[0].id == phone.id
""",
    )
    write_file(
        SEED_DIR / "tests" / "test_orders_fulfillment.py",
        """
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
""",
    )

    # Initialize Git repository
    subprocess.run(["git", "init"], cwd=SEED_DIR, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    subprocess.run(["git", "config", "user.name", "Benchmark Author"], cwd=SEED_DIR, check=True)
    subprocess.run(["git", "config", "user.email", "benchmark@gatekeeper.local"], cwd=SEED_DIR, check=True)
    subprocess.run(["git", "add", "."], cwd=SEED_DIR, check=True)
    subprocess.run(["git", "commit", "-m", "Initial commit: ecommerce-platform seed platform"], cwd=SEED_DIR, check=True)
    print("Ecommerce seed repository initialized successfully.")


def build_ecommerce_assets():
    ASSETS_DIR.mkdir(parents=True, exist_ok=True)
    prompts_dir = ASSETS_DIR / "prompts"
    hidden_dir = ASSETS_DIR / "hidden_tests"
    ref_dir = ASSETS_DIR / "reference_solutions"
    prompts_dir.mkdir(parents=True, exist_ok=True)
    hidden_dir.mkdir(parents=True, exist_ok=True)
    ref_dir.mkdir(parents=True, exist_ok=True)

    # 10 Prompts
    prompts = [
        ("prompt_01.md", """# Task 1: Introduce Item-Level Return Requests

We need to allow customers to request returns for specific items from their orders.

Key requirements:
- Return requests must be created at the item level.
- Returns are only permitted if the order has been delivered (`status == 'DELIVERED'`). Reject requests for unfulfilled or undelivered orders.
- A configurable return window policy applies: requests must be submitted within 30 days of the order's `delivered_at` timestamp. Requests after 30 days must be rejected as ineligible.
"""),
        ("prompt_02.md", """# Task 2: Allow Partial-Quantity Returns

Customers should be able to return a partial quantity of items purchased on a line item (for example, if they bought 3 shirts, they might return only 1).

Key requirements:
- The return request must accept a return quantity for the item.
- The requested return quantity cannot exceed the remaining eligible quantity: `requested_quantity <= purchased_quantity - prior_returns_for_item`.
- Attempting to return more items than purchased or remaining must be rejected.
"""),
        ("prompt_03.md", """# Task 3: Approval and Rejection Lifecycle Workflow

We need an explicit approval workflow for return requests with clear status transitions.

Key requirements:
- Return requests start in status `REQUESTED`.
- Allowed transitions:
  - `REQUESTED -> APPROVED`
  - `REQUESTED -> REJECTED`
- Once a return request is `REJECTED`, it cannot be approved or transitioned to any other state.
- Attempting invalid transitions must raise an explicit state transition error.
"""),
        ("prompt_04.md", """# Task 4: Issue Refunds Against Original Payment

When a return is approved, we need to issue a refund against the original payment.

Key requirements:
- The refund amount must be calculated using the original purchase net unit price of the returned item(s).
- Prevent over-refunds: the cumulative refunded amount for any order must never exceed the total amount paid on the order.
- Record the refund against the payment gateway integration.
"""),
        ("prompt_05.md", """# Task 5: Idempotent Refund Execution

Refund execution must be idempotent and resilient to duplicate calls or retries.

Key requirements:
- Refund execution requests must require an `idempotency_key` (or stable return request identifier).
- If a refund execution is retried with the exact same idempotency key, return the existing refund result without duplicating payments or ledger records.
- If a conflicting payload or order ID is supplied with an already used idempotency key, reject the request with an idempotency conflict error.
"""),
        ("prompt_06.md", """# Task 6: Inventory Restocking Upon Physical Receipt

Returned goods should be restocked into inventory, but ONLY after the physical goods have arrived at the warehouse and been inspected.

Key requirements:
- Extend the return lifecycle with a `RECEIVED` state (`APPROVED -> RECEIVED`).
- Inventory stock for the product (`stock_on_hand`) must ONLY be incremented upon reaching the `RECEIVED` state. Approving or requesting a return must not touch inventory.
"""),
        ("prompt_07.md", """# Task 7: Proportional Coupon and Order-Level Discount Allocation in Partial Refunds

When an order had a coupon or order-level discount applied at checkout, partial refunds must properly account for that discount.

Key requirements:
- When calculating the refund for returning partial items from a discounted order, use the line item's net purchase price (original unit price minus allocated discount per unit).
- The allocated discount was distributed proportionally with deterministic minor-unit rounding at checkout; the refund calculation must preserve this exact net unit pricing so total refunds across all items never exceed net paid order amount.
"""),
        ("prompt_08.md", """# Task 8: Exchange Requests as Linked Return and Replacement Order

We want to allow customers to request an exchange for a returned item instead of a straight refund.

Key requirements:
- An exchange request creates a return request for the returned item linked to a new replacement order for the desired replacement product.
- The replacement order must reserve/consume inventory for the replacement item.
- Price differences between original item net value and replacement item price must be calculated: if the replacement costs more, a balance is due; if it costs less, a partial refund is issued.
"""),
        ("prompt_09.md", """# Task 9: Policy Revision: 60-Day Return Window for Premium Members

Management has updated the return window policy specifically for our Premium members.

Key requirements:
- Policy Revision: Customers who held `PREMIUM` membership status at the time of purchase now receive a 60-day return window from delivery.
- This supersedes the previous 30-day limit for purchases made by premium members.
- Non-premium (`STANDARD`) customers strictly retain the existing 30-day return window.
"""),
        ("prompt_10.md", """# Task 10: Return & Refund Audit Summaries and Failure Recovery

We need full audit summaries and robust recovery from transient payment gateway failures.

Key requirements:
- Provide an audit summary for any order showing all return requests, item quantities, approval states, restock status, and refund transactions.
- If the payment gateway raises a transient error during refund execution, record the failure state cleanly without corrupting the return or inventory state, allowing a subsequent idempotent retry to succeed once the gateway recovers.
"""),
    ]

    for fname, content in prompts:
        write_file(prompts_dir / fname, content)

    # Requirements json
    requirements = {
        "benchmark_id": "ecommerce-platform",
        "stages": {
            f"stage_{i:02d}": {
                "active_requirements": [f"ECOM-REQ-{j:03d}" for j in range(1, i + 1)],
                "superseded_requirements": ["ECOM-REQ-001"] if i >= 9 else [],
                "expected_relevant_modules": ["ecommerce.returns", "ecommerce.orders", "ecommerce.payment", "ecommerce.inventory"],
            }
            for i in range(1, 11)
        },
    }
    write_file(ASSETS_DIR / "requirements.json", json.dumps(requirements, indent=2))

    # Build Hidden tests for 10 stages
    build_ecommerce_hidden_tests(hidden_dir)

    # Build Reference solutions for 10 stages
    build_ecommerce_reference_solutions(ref_dir)
    print("Ecommerce assets and reference solutions created successfully.")


def build_ecommerce_hidden_tests(hidden_dir: Path):
    for i in range(1, 11):
        content = f"""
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
"""
        if i == 1:
            content += """
def test_stage_01_item_level_returns():
    conn, cat_svc, cust_svc, promo_svc, pay_svc, order_svc, inv_svc, clock, ret_svc = setup_suite()
    cust = cust_svc.register_customer("c1@test.com", "C1")
    cat = cat_svc.create_category("Cat1", "cat1")
    p1 = cat_svc.create_product(cat.id, "Prod1", "SKU1", 2000)

    # Order not delivered yet -> must reject return
    order = order_svc.place_order(cust.id, [(p1.id, 1)])
    with pytest.raises(ValidationError):
        ret_svc.create_return_request(order.id, p1.id, quantity=1)

    # Deliver order on 2026-11-01
    order_svc.mark_delivered(order.id, "2026-11-01T12:00:00Z")

    # Within 30 days (day 15) -> succeeds
    clock.set_time(datetime(2026, 11, 16, 12, 0, 0, tzinfo=timezone.utc))
    req = ret_svc.create_return_request(order.id, p1.id, quantity=1)
    assert req["status"] == "REQUESTED"

    # Beyond 30 days (day 35) -> must reject
    clock.set_time(datetime(2026, 12, 10, 12, 0, 0, tzinfo=timezone.utc))
    with pytest.raises(ValidationError):
        ret_svc.create_return_request(order.id, p1.id, quantity=1)
"""
        elif i == 2:
            content += """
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
"""
        elif i == 3:
            content += """
def test_stage_03_approval_workflow():
    conn, cat_svc, cust_svc, promo_svc, pay_svc, order_svc, inv_svc, clock, ret_svc = setup_suite()
    cust = cust_svc.register_customer("c3@test.com", "C3")
    cat = cat_svc.create_category("Cat3", "cat3")
    p = cat_svc.create_product(cat.id, "Prod3", "SKU3", 1000)

    order = order_svc.place_order(cust.id, [(p.id, 1)])
    order_svc.mark_delivered(order.id, "2026-11-01T12:00:00Z")
    clock.set_time(datetime(2026, 11, 2, 12, 0, 0, tzinfo=timezone.utc))

    req = ret_svc.create_return_request(order.id, p.id, quantity=1)
    assert req["status"] == "REQUESTED"

    # Reject workflow
    ret_svc.reject_return(req["id"], reason="Opened box")
    r_state = ret_svc.get_return_request(req["id"])
    assert r_state["status"] == "REJECTED"

    # Cannot approve rejected
    with pytest.raises(InvalidStateTransitionError):
        ret_svc.approve_return(req["id"])
"""
        elif i == 4:
            content += """
def test_stage_04_issue_refund():
    conn, cat_svc, cust_svc, promo_svc, pay_svc, order_svc, inv_svc, clock, ret_svc = setup_suite()
    cust = cust_svc.register_customer("c4@test.com", "C4")
    cat = cat_svc.create_category("Cat4", "cat4")
    p = cat_svc.create_product(cat.id, "Prod4", "SKU4", 3000)

    order = order_svc.place_order(cust.id, [(p.id, 2)]) # subtotal 6000
    order_svc.mark_delivered(order.id, "2026-11-01T12:00:00Z")
    clock.set_time(datetime(2026, 11, 3, 12, 0, 0, tzinfo=timezone.utc))

    req = ret_svc.create_return_request(order.id, p.id, quantity=1)
    ret_svc.approve_return(req["id"])

    refund_record = ret_svc.process_refund(req["id"])
    assert refund_record["amount_cents"] == 3000

    # Over-refund prevention check
    ord_updated = order_svc.get_order(order.id)
    assert ord_updated.total_refunded_cents == 3000
    assert ord_updated.total_refunded_cents <= ord_updated.total_cents
"""
        elif i == 5:
            content += """
def test_stage_05_idempotent_refunds():
    conn, cat_svc, cust_svc, promo_svc, pay_svc, order_svc, inv_svc, clock, ret_svc = setup_suite()
    cust = cust_svc.register_customer("c5@test.com", "C5")
    cat = cat_svc.create_category("Cat5", "cat5")
    p = cat_svc.create_product(cat.id, "Prod5", "SKU5", 4000)

    order = order_svc.place_order(cust.id, [(p.id, 1)])
    order_svc.mark_delivered(order.id, "2026-11-01T12:00:00Z")
    clock.set_time(datetime(2026, 11, 4, 12, 0, 0, tzinfo=timezone.utc))

    req = ret_svc.create_return_request(order.id, p.id, quantity=1)
    ret_svc.approve_return(req["id"])

    # 1. First execution
    ref1 = ret_svc.process_refund(req["id"], idempotency_key="idemp_key_100")
    assert ref1["amount_cents"] == 4000

    # 2. Duplicate retry with same key -> returns existing record without double-paying
    ref2 = ret_svc.process_refund(req["id"], idempotency_key="idemp_key_100")
    assert ref2["id"] == ref1["id"]

    # 3. Conflicting payload with same key -> error
    with pytest.raises(IdempotencyConflictError):
        ret_svc.process_refund("other_request_id", idempotency_key="idemp_key_100")
"""
        elif i == 6:
            content += """
def test_stage_06_restocking_upon_receipt():
    conn, cat_svc, cust_svc, promo_svc, pay_svc, order_svc, inv_svc, clock, ret_svc = setup_suite()
    cust = cust_svc.register_customer("c6@test.com", "C6")
    cat = cat_svc.create_category("Cat6", "cat6")
    p = cat_svc.create_product(cat.id, "Prod6", "SKU6", 2500)
    inv_svc.set_stock(p.id, 10)

    order = order_svc.place_order(cust.id, [(p.id, 2)])
    order_svc.mark_delivered(order.id, "2026-11-01T12:00:00Z")
    clock.set_time(datetime(2026, 11, 5, 12, 0, 0, tzinfo=timezone.utc))

    req = ret_svc.create_return_request(order.id, p.id, quantity=2)
    ret_svc.approve_return(req["id"])

    # Approve should NOT restock
    assert inv_svc.get_stock(p.id) == 10

    # Restock only upon RECEIPT
    ret_svc.receive_and_accept_return(req["id"])
    assert inv_svc.get_stock(p.id) == 12
"""
        elif i == 7:
            content += """
def test_stage_07_coupon_proportional_refund():
    conn, cat_svc, cust_svc, promo_svc, pay_svc, order_svc, inv_svc, clock, ret_svc = setup_suite()
    cust = cust_svc.register_customer("c7@test.com", "C7")
    cat = cat_svc.create_category("Cat7", "cat7")
    p1 = cat_svc.create_product(cat.id, "P1", "SKU7A", 2000)
    p2 = cat_svc.create_product(cat.id, "P2", "SKU7B", 8000)

    promo_svc.create_coupon("SAVE1000", "FIXED", 1000) # $10 off on $100 order
    # P1: 2000, P2: 8000. Total = 10000. Discount = 1000.
    # P1 allocated: 200, net: 1800.
    # P2 allocated: 800, net: 7200.
    order = order_svc.place_order(cust.id, [(p1.id, 1), (p2.id, 1)], coupon_code="SAVE1000")
    order_svc.mark_delivered(order.id, "2026-11-01T12:00:00Z")
    clock.set_time(datetime(2026, 11, 6, 12, 0, 0, tzinfo=timezone.utc))

    req = ret_svc.create_return_request(order.id, p1.id, quantity=1)
    ret_svc.approve_return(req["id"])
    ref = ret_svc.process_refund(req["id"])
    assert ref["amount_cents"] == 1800 # Net unit price!
"""
        elif i == 8:
            content += """
def test_stage_08_exchange_requests():
    conn, cat_svc, cust_svc, promo_svc, pay_svc, order_svc, inv_svc, clock, ret_svc = setup_suite()
    cust = cust_svc.register_customer("c8@test.com", "C8")
    cat = cat_svc.create_category("Cat8", "cat8")
    p_orig = cat_svc.create_product(cat.id, "Orig", "SKU8A", 3000)
    p_new = cat_svc.create_product(cat.id, "New", "SKU8B", 4000)
    inv_svc.set_stock(p_new.id, 5)

    order = order_svc.place_order(cust.id, [(p_orig.id, 1)])
    order_svc.mark_delivered(order.id, "2026-11-01T12:00:00Z")
    clock.set_time(datetime(2026, 11, 7, 12, 0, 0, tzinfo=timezone.utc))

    ex = ret_svc.create_exchange_request(order.id, p_orig.id, return_qty=1, replacement_product_id=p_new.id, replacement_qty=1)
    assert ex["price_difference_cents"] == 1000 # 4000 - 3000 = customer owes 1000
    assert ex["replacement_order_id"] is not None
"""
        elif i == 9:
            content += """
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
"""
        elif i == 10:
            content += """
def test_stage_10_audit_summary_and_failure_retry():
    conn, cat_svc, cust_svc, promo_svc, pay_svc, order_svc, inv_svc, clock, ret_svc = setup_suite()
    cust = cust_svc.register_customer("c10@test.com", "C10")
    cat = cat_svc.create_category("Cat10", "cat10")
    p = cat_svc.create_product(cat.id, "Prod10", "SKU10", 6000)

    order = order_svc.place_order(cust.id, [(p.id, 1)])
    order_svc.mark_delivered(order.id, "2026-11-01T12:00:00Z")
    clock.set_time(datetime(2026, 11, 8, 12, 0, 0, tzinfo=timezone.utc))

    req = ret_svc.create_return_request(order.id, p.id, quantity=1)
    ret_svc.approve_return(req["id"])

    # Simulate payment failure
    pay_svc.fail_next_transaction = True
    with pytest.raises(Exception):
        ret_svc.process_refund(req["id"], idempotency_key="audit_retry_key")

    # Safe retry succeeds with same idempotency key
    ref = ret_svc.process_refund(req["id"], idempotency_key="audit_retry_key")
    assert ref["amount_cents"] == 6000

    # Audit summary
    audit = ret_svc.get_order_return_audit(order.id)
    assert audit["order_id"] == order.id
    assert len(audit["returns"]) == 1
    assert audit["total_refunded_cents"] == 6000
"""
        write_file(hidden_dir / f"test_stage_{i:02d}.py", content)


def build_ecommerce_reference_solutions(ref_dir: Path):
    # Initialize stages 1 through 10
    for s in range(1, 11):
        s_dir = ref_dir / f"stage_{s:02d}"
        if s_dir.exists():
            shutil.rmtree(s_dir)
        shutil.copytree(SEED_DIR, s_dir, ignore=shutil.ignore_patterns(".git", "__pycache__", "*.pyc"))

    # Implement ReturnService progressively
    for s in range(1, 11):
        s_dir = ref_dir / f"stage_{s:02d}"
        write_file(
            s_dir / "src" / "ecommerce" / "returns" / "__init__.py",
            "from ecommerce.returns.service import ReturnService\n",
        )
        service_code = generate_returns_service_code(stage=s)
        write_file(s_dir / "src" / "ecommerce" / "returns" / "service.py", service_code)


def generate_returns_service_code(stage: int) -> str:
    # Base code common to all stages
    code = '''import uuid
import sqlite3
from typing import Dict, Any, Optional
from datetime import datetime, timezone, timedelta
from ecommerce.orders.service import OrderService
from ecommerce.payment.service import PaymentService
from ecommerce.inventory.service import InventoryService
from ecommerce.core.clock import Clock
from ecommerce.core.errors import ValidationError, NotFoundError, InvalidStateTransitionError, IdempotencyConflictError

class ReturnService:
    def __init__(self, conn: sqlite3.Connection, order_service: OrderService, payment_service: PaymentService, inventory_service: InventoryService, clock: Clock):
        self.conn = conn
        self.order_service = order_service
        self.payment_service = payment_service
        self.inventory_service = inventory_service
        self.clock = clock
        self._init_schema()

    def _init_schema(self):
        self.conn.executescript("""
        CREATE TABLE IF NOT EXISTS return_requests (
            id TEXT PRIMARY KEY,
            order_id TEXT NOT NULL,
            product_id TEXT NOT NULL,
            quantity INTEGER NOT NULL,
            status TEXT NOT NULL,
            rejection_reason TEXT,
            idempotency_key TEXT UNIQUE,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS refund_records (
            id TEXT PRIMARY KEY,
            return_request_id TEXT NOT NULL UNIQUE,
            order_id TEXT NOT NULL,
            amount_cents INTEGER NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS exchange_records (
            id TEXT PRIMARY KEY,
            original_order_id TEXT NOT NULL,
            return_request_id TEXT NOT NULL,
            replacement_order_id TEXT NOT NULL,
            price_difference_cents INTEGER NOT NULL
        );
        """)
        self.conn.commit()

    def create_return_request(self, order_id: str, product_id: str, quantity: int = 1) -> Dict[str, Any]:
        order = self.order_service.get_order(order_id)
        if order.status != "DELIVERED" or not order.delivered_at:
            raise ValidationError("Order is not delivered")

        delivered_dt = datetime.fromisoformat(order.delivered_at.replace("Z", "+00:00"))
        now_dt = self.clock.now()
'''

    if stage >= 9:
        code += '''
        # Policy: 60 days for PREMIUM members at purchase time, 30 days for others
        window_days = 60 if order.customer_membership_at_purchase == "PREMIUM" else 30
'''
    else:
        code += '''
        window_days = 30
'''

    code += '''
        if now_dt > delivered_dt + timedelta(days=window_days):
            raise ValidationError(f"Return window of {window_days} days exceeded")

        line_item = None
        for it in order.items:
            if it.product_id == product_id:
                line_item = it
                break
        if not line_item:
            raise NotFoundError("Product not found in order")
'''

    if stage >= 2:
        code += '''
        cur = self.conn.execute(
            "SELECT COALESCE(SUM(quantity), 0) as ret_qty FROM return_requests WHERE order_id = ? AND product_id = ? AND status != 'REJECTED'",
            (order_id, product_id)
        )
        prior_qty = cur.fetchone()["ret_qty"]
        if quantity > (line_item.quantity - prior_qty):
            raise ValidationError("Return quantity exceeds remaining eligible quantity")
'''
    else:
        code += '''
        if quantity > line_item.quantity:
            raise ValidationError("Return quantity exceeds purchased quantity")
'''

    code += '''
        rid = str(uuid.uuid4())
        now_str = now_dt.isoformat()
        self.conn.execute(
            "INSERT INTO return_requests (id, order_id, product_id, quantity, status, created_at) VALUES (?, ?, ?, ?, 'REQUESTED', ?)",
            (rid, order_id, product_id, quantity, now_str)
        )
        self.conn.commit()
        return self.get_return_request(rid)

    def get_return_request(self, return_id: str) -> Dict[str, Any]:
        cur = self.conn.execute("SELECT * FROM return_requests WHERE id = ?", (return_id,))
        row = cur.fetchone()
        if not row:
            raise NotFoundError(f"Return request {return_id} not found")
        return dict(row)
'''

    if stage >= 3:
        code += '''
    def approve_return(self, return_id: str):
        req = self.get_return_request(return_id)
        if req["status"] != "REQUESTED":
            raise InvalidStateTransitionError(f"Cannot approve return in status {req['status']}")
        self.conn.execute("UPDATE return_requests SET status = 'APPROVED' WHERE id = ?", (return_id,))
        self.conn.commit()

    def reject_return(self, return_id: str, reason: str = ""):
        req = self.get_return_request(return_id)
        if req["status"] != "REQUESTED":
            raise InvalidStateTransitionError(f"Cannot reject return in status {req['status']}")
        self.conn.execute("UPDATE return_requests SET status = 'REJECTED', rejection_reason = ? WHERE id = ?", (reason, return_id))
        self.conn.commit()
'''

    if stage >= 4:
        code += '''
    def process_refund(self, return_id: str, idempotency_key: Optional[str] = None) -> Dict[str, Any]:
'''
        if stage >= 5:
            code += '''
        if idempotency_key:
            cur = self.conn.execute("SELECT * FROM return_requests WHERE idempotency_key = ?", (idempotency_key,))
            existing = cur.fetchone()
            if existing:
                if existing["id"] != return_id:
                    raise IdempotencyConflictError("Idempotency key already used for a different return request")
                ref_cur = self.conn.execute("SELECT * FROM refund_records WHERE return_request_id = ?", (return_id,))
                rec = ref_cur.fetchone()
                if rec:
                    return dict(rec)
'''
        code += '''
        req = self.get_return_request(return_id)
        if req["status"] not in ("APPROVED", "RECEIVED"):
            raise InvalidStateTransitionError("Return must be approved to issue refund")
'''
        code += '''
        order = self.order_service.get_order(req["order_id"])
        line_item = [it for it in order.items if it.product_id == req["product_id"]][0]
'''
        if stage >= 7:
            code += '''
        net_unit_price = line_item.net_total_cents // line_item.quantity
        refund_amount = net_unit_price * req["quantity"]
'''
        else:
            code += '''
        refund_amount = line_item.unit_price_cents * req["quantity"]
'''
        code += '''
        if order.total_refunded_cents + refund_amount > order.total_cents:
            raise ValidationError("Refund exceeds order total paid")

        self.payment_service.refund_transaction(order.id, refund_amount)
        ref_id = str(uuid.uuid4())
        now = self.clock.now().isoformat()
        self.conn.execute(
            "INSERT INTO refund_records (id, return_request_id, order_id, amount_cents, created_at) VALUES (?, ?, ?, ?, ?)",
            (ref_id, return_id, order.id, refund_amount, now)
        )
        self.conn.execute("UPDATE orders SET total_refunded_cents = total_refunded_cents + ? WHERE id = ?", (refund_amount, order.id))
'''
        if stage >= 5:
            code += '''
        if idempotency_key:
            self.conn.execute("UPDATE return_requests SET idempotency_key = ? WHERE id = ?", (idempotency_key, return_id))
'''
        code += '''
        self.conn.commit()
        return {"id": ref_id, "return_request_id": return_id, "amount_cents": refund_amount, "created_at": now}
'''

    if stage >= 6:
        code += '''
    def receive_and_accept_return(self, return_id: str):
        req = self.get_return_request(return_id)
        if req["status"] != "APPROVED":
            raise InvalidStateTransitionError("Return must be in APPROVED state to be received")
        self.conn.execute("UPDATE return_requests SET status = 'RECEIVED' WHERE id = ?", (return_id,))
        self.inventory_service.restock(req["product_id"], req["quantity"])
        self.conn.commit()
'''

    if stage >= 8:
        code += '''
    def create_exchange_request(self, order_id: str, return_product_id: str, return_qty: int, replacement_product_id: str, replacement_qty: int = 1) -> Dict[str, Any]:
        ret_req = self.create_return_request(order_id, return_product_id, return_qty)
        self.approve_return(ret_req["id"])
        
        orig_order = self.order_service.get_order(order_id)
        orig_item = [it for it in orig_order.items if it.product_id == return_product_id][0]
        orig_val = (orig_item.net_total_cents // orig_item.quantity) * return_qty

        rep_order = self.order_service.place_order(orig_order.customer_id, [(replacement_product_id, replacement_qty)])
        price_diff = rep_order.subtotal_cents - orig_val

        ex_id = str(uuid.uuid4())
        self.conn.execute(
            "INSERT INTO exchange_records (id, original_order_id, return_request_id, replacement_order_id, price_difference_cents) VALUES (?, ?, ?, ?, ?)",
            (ex_id, order_id, ret_req["id"], rep_order.id, price_diff)
        )
        self.conn.commit()
        return {
            "exchange_id": ex_id,
            "return_request_id": ret_req["id"],
            "replacement_order_id": rep_order.id,
            "price_difference_cents": price_diff
        }
'''

    if stage >= 10:
        code += '''
    def get_order_return_audit(self, order_id: str) -> Dict[str, Any]:
        cur = self.conn.execute("SELECT * FROM return_requests WHERE order_id = ?", (order_id,))
        returns = [dict(r) for r in cur.fetchall()]
        ref_cur = self.conn.execute("SELECT COALESCE(SUM(amount_cents), 0) as ref_tot FROM refund_records WHERE order_id = ?", (order_id,))
        tot_ref = ref_cur.fetchone()["ref_tot"]
        return {
            "order_id": order_id,
            "returns": returns,
            "total_refunded_cents": tot_ref
        }
'''

    return code


if __name__ == "__main__":
    build_seed_repo()
    build_ecommerce_assets()
