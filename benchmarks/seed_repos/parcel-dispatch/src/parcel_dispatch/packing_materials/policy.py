from ..operations_core.limits import CapacityPolicy


CAPACITY = CapacityPolicy(
    label='box and wrap replenishment',
    unit='bundles',
    maximum=145,
    warning=110,
)
REPORT_METRIC = 'material turnover'
