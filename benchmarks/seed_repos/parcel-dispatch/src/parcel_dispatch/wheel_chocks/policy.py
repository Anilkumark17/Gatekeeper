from ..operations_core.limits import CapacityPolicy


CAPACITY = CapacityPolicy(
    label='wheel restraint inventory',
    unit='pairs',
    maximum=250,
    warning=160,
)
REPORT_METRIC = 'restraint inventory'
