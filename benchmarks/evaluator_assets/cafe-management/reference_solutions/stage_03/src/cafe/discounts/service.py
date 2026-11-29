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
