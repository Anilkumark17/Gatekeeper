from ..operations_core.limits import CapacityPolicy


CAPACITY = CapacityPolicy(
    label='specimen transit bags',
    unit='coolers',
    maximum=90,
    warning=70,
)
REPORT_METRIC = 'transit temperature'
