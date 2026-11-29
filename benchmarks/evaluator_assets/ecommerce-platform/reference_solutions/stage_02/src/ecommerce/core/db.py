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
