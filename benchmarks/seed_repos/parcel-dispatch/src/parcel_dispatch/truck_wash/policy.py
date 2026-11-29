from ..operations_core.limits import CapacityPolicy


CAPACITY = CapacityPolicy(
    label='vehicle wash reservations',
    unit='bookings',
    maximum=42,
    warning=34,
)
REPORT_METRIC = 'wash capacity'
