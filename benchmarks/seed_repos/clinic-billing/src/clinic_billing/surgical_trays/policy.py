from ..operations_core.limits import CapacityPolicy


CAPACITY = CapacityPolicy(
    label='orthopedic tray assembly',
    unit='sets',
    maximum=130,
    warning=105,
)
REPORT_METRIC = 'indicator strip'
