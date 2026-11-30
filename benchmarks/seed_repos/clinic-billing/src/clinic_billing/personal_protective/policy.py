from ..operations_core.limits import CapacityPolicy


CAPACITY = CapacityPolicy(
    label='n95 respirator fit tests',
    unit='masks',
    maximum=400,
    warning=320,
)
REPORT_METRIC = 'particulate filter'
