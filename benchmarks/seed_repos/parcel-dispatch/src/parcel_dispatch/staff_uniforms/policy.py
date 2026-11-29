from ..operations_core.limits import CapacityPolicy


CAPACITY = CapacityPolicy(
    label='uniform issue',
    unit='garments',
    maximum=150,
    warning=125,
)
REPORT_METRIC = 'uniform distribution'
