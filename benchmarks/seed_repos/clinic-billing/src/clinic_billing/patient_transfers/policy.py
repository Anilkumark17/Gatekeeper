from ..operations_core.limits import CapacityPolicy


CAPACITY = CapacityPolicy(
    label='gurney fleet alignment',
    unit='gurneys',
    maximum=60,
    warning=48,
)
REPORT_METRIC = 'caster lubricity'
