from ..operations_core.limits import CapacityPolicy


CAPACITY = CapacityPolicy(
    label='fire-equipment inspection',
    unit='devices',
    maximum=75,
    warning=57,
)
REPORT_METRIC = 'inspection capacity'
