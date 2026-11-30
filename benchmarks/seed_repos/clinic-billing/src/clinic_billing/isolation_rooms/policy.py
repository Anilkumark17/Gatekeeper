from ..operations_core.limits import CapacityPolicy


CAPACITY = CapacityPolicy(
    label='negative pressure differential',
    unit='suites',
    maximum=25,
    warning=20,
)
REPORT_METRIC = 'pascal reading'
