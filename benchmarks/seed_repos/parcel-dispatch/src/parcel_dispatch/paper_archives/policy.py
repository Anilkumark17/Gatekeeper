from ..operations_core.limits import CapacityPolicy


CAPACITY = CapacityPolicy(
    label='archive intake and retrieval',
    unit='boxes',
    maximum=310,
    warning=225,
)
REPORT_METRIC = 'archive intake'
