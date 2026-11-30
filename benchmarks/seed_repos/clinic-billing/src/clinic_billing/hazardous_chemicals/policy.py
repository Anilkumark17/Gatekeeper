from ..operations_core.limits import CapacityPolicy


CAPACITY = CapacityPolicy(
    label='formalin neutralizing bins',
    unit='liters',
    maximum=100,
    warning=80,
)
REPORT_METRIC = 'neutralizer ph'
