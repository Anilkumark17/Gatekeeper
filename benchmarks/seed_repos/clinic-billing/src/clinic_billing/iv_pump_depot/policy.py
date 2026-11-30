from ..operations_core.limits import CapacityPolicy


CAPACITY = CapacityPolicy(
    label='infusion pump calibration',
    unit='pumps',
    maximum=110,
    warning=85,
)
REPORT_METRIC = 'calibration cert'
