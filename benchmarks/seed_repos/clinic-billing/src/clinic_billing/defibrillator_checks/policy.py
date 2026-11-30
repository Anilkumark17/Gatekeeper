from ..operations_core.limits import CapacityPolicy


CAPACITY = CapacityPolicy(
    label='aed shock battery tests',
    unit='units',
    maximum=35,
    warning=28,
)
REPORT_METRIC = 'pad expiry'
