from ..operations_core.limits import CapacityPolicy


CAPACITY = CapacityPolicy(
    label='scheduled narcotics inventory',
    unit='vials',
    maximum=200,
    warning=160,
)
REPORT_METRIC = 'vault audit'
