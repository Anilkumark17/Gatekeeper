from ..operations_core.limits import CapacityPolicy


CAPACITY = CapacityPolicy(
    label='door scheduling',
    unit='dock slots',
    maximum=48,
    warning=38,
)
REPORT_METRIC = 'door utilization'
