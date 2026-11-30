from ..operations_core.limits import CapacityPolicy


CAPACITY = CapacityPolicy(
    label='refrigeration monitoring',
    unit='units',
    maximum=120,
    warning=95,
)
REPORT_METRIC = 'cold chain integrity'
