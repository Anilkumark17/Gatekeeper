from ..operations_core.limits import CapacityPolicy


CAPACITY = CapacityPolicy(
    label='supplier quality reviews',
    unit='audits',
    maximum=30,
    warning=22,
)
REPORT_METRIC = 'supplier workload'
