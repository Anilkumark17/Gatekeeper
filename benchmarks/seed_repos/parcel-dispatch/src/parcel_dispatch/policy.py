ZONE_FEES = {"METRO": 150, "RURAL_NORTH": 400}


def normalize_zone(raw):
    return raw.upper()


def zone_fee(raw):
    return ZONE_FEES[normalize_zone(raw)]
