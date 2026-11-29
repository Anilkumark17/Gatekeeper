from ..operations_core.limits import CapacityPolicy


CAPACITY = CapacityPolicy(
    label='weekly temperature checks',
    unit='probes',
    maximum=72,
    warning=58,
)
REPORT_METRIC = 'sensor health'
