from ..operations_core.limits import CapacityPolicy


CAPACITY = CapacityPolicy(
    label='fixture replacement',
    unit='fixtures',
    maximum=90,
    warning=70,
)
REPORT_METRIC = 'fixture availability'
