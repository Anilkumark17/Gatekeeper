TIER_FEES = {"STANDARD": 150, "SPECIALIST_URGENT": 400}


def normalize_tier(raw):
    return raw.upper()


def tier_fee(raw):
    return TIER_FEES[normalize_tier(raw)]
