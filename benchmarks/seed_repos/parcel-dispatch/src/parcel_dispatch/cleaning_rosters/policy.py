from ..operations_core.limits import CapacityPolicy


CAPACITY = CapacityPolicy(
    label='cleaning crew assignment',
    unit='shifts',
    maximum=60,
    warning=48,
)
REPORT_METRIC = 'crew capacity'
