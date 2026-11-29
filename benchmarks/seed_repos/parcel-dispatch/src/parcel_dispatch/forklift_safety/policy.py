from ..operations_core.limits import CapacityPolicy


CAPACITY = CapacityPolicy(
    label='powered equipment inspection',
    unit='checks',
    maximum=24,
    warning=20,
)
REPORT_METRIC = 'inspection coverage'
