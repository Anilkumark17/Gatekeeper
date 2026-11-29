from ..operations_core.limits import CapacityPolicy


CAPACITY = CapacityPolicy(
    label='water-meter review',
    unit='readings',
    maximum=99,
    warning=74,
)
REPORT_METRIC = 'inspection workload'
