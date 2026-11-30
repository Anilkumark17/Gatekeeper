from ..operations_core.limits import CapacityPolicy


CAPACITY = CapacityPolicy(
    label='ultra-low specimen storage',
    unit='freezers',
    maximum=30,
    warning=24,
)
REPORT_METRIC = 'temp logging'
