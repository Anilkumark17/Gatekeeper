from ..operations_core.limits import CapacityPolicy


CAPACITY = CapacityPolicy(
    label='workspace ergonomic audits',
    unit='stations',
    maximum=110,
    warning=85,
)
REPORT_METRIC = 'workplace coverage'
