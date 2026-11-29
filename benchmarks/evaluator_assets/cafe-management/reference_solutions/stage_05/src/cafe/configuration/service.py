from cafe.configuration.models import CafeConfig

class ConfigurationService:
    def __init__(self, config: CafeConfig = None):
        self.config = config or CafeConfig()

    def get_config(self) -> CafeConfig:
        return self.config

    def get_timezone(self) -> str:
        return self.config.timezone_name

    def get_default_tax_rate(self) -> float:
        return self.config.default_tax_rate_percent
