from ..operations_core.limits import CapacityPolicy


CAPACITY = CapacityPolicy(
    label='lift-platform certification',
    unit='reviews',
    maximum=36,
    warning=28,
)
REPORT_METRIC = 'certification workload'
