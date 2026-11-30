from ..operations_core.limits import CapacityPolicy


CAPACITY = CapacityPolicy(
    label='legionella filter flushes',
    unit='outlets',
    maximum=220,
    warning=175,
)
REPORT_METRIC = 'chlorine residual'
