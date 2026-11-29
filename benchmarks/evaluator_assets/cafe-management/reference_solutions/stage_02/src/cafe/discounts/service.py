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
