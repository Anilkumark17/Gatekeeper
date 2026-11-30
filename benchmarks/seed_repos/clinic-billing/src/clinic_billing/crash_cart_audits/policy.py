from ..operations_core.limits import CapacityPolicy


CAPACITY = CapacityPolicy(
    label='resuscitation supply seals',
    unit='carts',
    maximum=50,
    warning=40,
)
REPORT_METRIC = 'seal integrity'
