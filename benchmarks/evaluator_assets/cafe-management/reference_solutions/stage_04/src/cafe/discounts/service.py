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
