from ..operations_core.limits import CapacityPolicy


CAPACITY = CapacityPolicy(
    label='puncture-proof bin swaps',
    unit='receptacles',
    maximum=180,
    warning=140,
)
REPORT_METRIC = 'fill level'
