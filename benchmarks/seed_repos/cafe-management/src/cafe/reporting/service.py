import sqlite3

class ReportingService:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def get_daily_sales_summary(self) -> dict:
        cur = self.conn.execute("""
            SELECT 
                COUNT(*) as paid_orders_count,
                COALESCE(SUM(subtotal_cents), 0) as total_subtotal,
                COALESCE(SUM(discount_cents), 0) as total_discounts,
                COALESCE(SUM(tax_cents), 0) as total_tax,
                COALESCE(SUM(total_cents), 0) as total_revenue
            FROM orders
            WHERE status = 'paid'
        """)
        row = cur.fetchone()
        return dict(row)
