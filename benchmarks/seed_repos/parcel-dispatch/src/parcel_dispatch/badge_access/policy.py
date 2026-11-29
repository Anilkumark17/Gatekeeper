from ..operations_core.limits import CapacityPolicy


CAPACITY = CapacityPolicy(
    label='access badge administration',
    unit='badges',
    maximum=65,
    warning=50,
)
REPORT_METRIC = 'access workload'
