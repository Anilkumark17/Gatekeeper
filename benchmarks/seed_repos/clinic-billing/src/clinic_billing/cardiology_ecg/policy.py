from ..operations_core.limits import CapacityPolicy


CAPACITY = CapacityPolicy(
    label='holter monitor maintenance',
    unit='devices',
    maximum=45,
    warning=35,
)
REPORT_METRIC = 'electrode integrity'
