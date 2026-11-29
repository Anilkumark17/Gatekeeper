from ..operations_core.limits import CapacityPolicy


CAPACITY = CapacityPolicy(
    label='fleet fuel allocation',
    unit='litres',
    maximum=1800,
    warning=1400,
)
REPORT_METRIC = 'fuel demand'
