from ..operations_core.limits import CapacityPolicy


CAPACITY = CapacityPolicy(
    label='physical key sign-out',
    unit='keys',
    maximum=40,
    warning=31,
)
REPORT_METRIC = 'key distribution'
