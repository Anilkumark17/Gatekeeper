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
