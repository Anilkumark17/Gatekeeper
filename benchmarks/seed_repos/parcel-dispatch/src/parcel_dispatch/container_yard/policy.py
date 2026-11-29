from ..operations_core.limits import CapacityPolicy


CAPACITY = CapacityPolicy(
    label='yard container scheduling',
    unit='positions',
    maximum=200,
    warning=165,
)
REPORT_METRIC = 'yard occupancy'
