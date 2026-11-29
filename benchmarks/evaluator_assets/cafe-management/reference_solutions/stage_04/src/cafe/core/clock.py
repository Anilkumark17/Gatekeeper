from datetime import datetime, timezone
from zoneinfo import ZoneInfo

class Clock:
    def now(self) -> datetime:
        raise NotImplementedError

class SystemClock(Clock):
    def __init__(self, tz_name: str = "UTC"):
        self.tz = ZoneInfo(tz_name)

    def now(self) -> datetime:
        return datetime.now(self.tz)

class FrozenClock(Clock):
    def __init__(self, fixed_dt: datetime):
        self.current_dt = fixed_dt

    def now(self) -> datetime:
        return self.current_dt

    def advance(self, delta):
        self.current_dt += delta
