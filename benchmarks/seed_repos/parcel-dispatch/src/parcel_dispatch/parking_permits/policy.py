from ..operations_core.limits import CapacityPolicy


CAPACITY = CapacityPolicy(
    label='parking permit administration',
    unit='permits',
    maximum=180,
    warning=150,
)
REPORT_METRIC = 'permit throughput'
