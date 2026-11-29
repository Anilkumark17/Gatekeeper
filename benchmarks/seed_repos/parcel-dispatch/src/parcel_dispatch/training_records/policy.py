from ..operations_core.limits import CapacityPolicy


CAPACITY = CapacityPolicy(
    label='crew refresher scheduling',
    unit='seats',
    maximum=100,
    warning=78,
)
REPORT_METRIC = 'training utilization'
