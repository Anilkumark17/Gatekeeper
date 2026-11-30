from ..operations_core.limits import CapacityPolicy


CAPACITY = CapacityPolicy(
    label='emergency bay turnaround',
    unit='transports',
    maximum=40,
    warning=30,
)
REPORT_METRIC = 'bay clearance'
