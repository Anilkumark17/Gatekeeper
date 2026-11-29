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

    def set_time(self, new_dt: datetime):
        self.current_dt = new_dt

    def advance_seconds(self, seconds: int):
        from datetime import timedelta
        self.current_dt += timedelta(seconds=seconds)

    def advance_days(self, days: int):
        from datetime import timedelta
        self.current_dt += timedelta(days=days)
