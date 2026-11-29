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
