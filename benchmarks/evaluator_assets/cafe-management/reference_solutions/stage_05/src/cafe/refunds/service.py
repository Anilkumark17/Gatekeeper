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
