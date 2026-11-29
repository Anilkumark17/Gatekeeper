from ..operations_core.limits import CapacityPolicy


CAPACITY = CapacityPolicy(
    label='hazard inspection and follow-up',
    unit='reviews',
    maximum=68,
    warning=49,
)
REPORT_METRIC = 'inspection volume'
