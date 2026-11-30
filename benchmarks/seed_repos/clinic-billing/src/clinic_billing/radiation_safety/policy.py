from ..operations_core.limits import CapacityPolicy


CAPACITY = CapacityPolicy(
    label='lead apron inspection',
    unit='badges',
    maximum=80,
    warning=60,
)
REPORT_METRIC = 'dosimeter levels'
