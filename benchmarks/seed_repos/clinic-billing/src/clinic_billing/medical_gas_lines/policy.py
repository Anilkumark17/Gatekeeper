from ..operations_core.limits import CapacityPolicy


CAPACITY = CapacityPolicy(
    label='nitrous oxide valve checks',
    unit='valves',
    maximum=95,
    warning=75,
)
REPORT_METRIC = 'line pressure'
