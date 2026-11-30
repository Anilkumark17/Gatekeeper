from ..operations_core.limits import CapacityPolicy


CAPACITY = CapacityPolicy(
    label='cylinder pressure checks',
    unit='tanks',
    maximum=150,
    warning=120,
)
REPORT_METRIC = 'manifold pressure'
