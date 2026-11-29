from ..operations_core.limits import CapacityPolicy


CAPACITY = CapacityPolicy(
    label='site rounds and alarm reviews',
    unit='rounds',
    maximum=56,
    warning=45,
)
REPORT_METRIC = 'monitoring coverage'
