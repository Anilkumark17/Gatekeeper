class ConfigurationService:
    def __init__(self, timezone_name: str = "America/New_York", default_currency: str = "USD"):
        self.timezone_name = timezone_name
        self.default_currency = default_currency

    def get_timezone(self) -> str:
        return self.timezone_name

    def get_default_currency(self) -> str:
        return self.default_currency
