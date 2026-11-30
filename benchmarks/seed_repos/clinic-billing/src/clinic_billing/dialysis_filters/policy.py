from ..operations_core.limits import CapacityPolicy


CAPACITY = CapacityPolicy(
    label='reverse osmosis water tests',
    unit='filters',
    maximum=85,
    warning=68,
)
REPORT_METRIC = 'conductivity index'
