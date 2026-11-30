from ..operations_core.limits import CapacityPolicy


CAPACITY = CapacityPolicy(
    label='radiology badge returns',
    unit='badges',
    maximum=140,
    warning=110,
)
REPORT_METRIC = 'exposure rate'
