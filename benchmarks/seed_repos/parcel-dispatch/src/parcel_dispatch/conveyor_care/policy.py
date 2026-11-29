from ..operations_core.limits import CapacityPolicy


CAPACITY = CapacityPolicy(
    label='conveyor maintenance',
    unit='stations',
    maximum=80,
    warning=64,
)
REPORT_METRIC = 'station downtime'
