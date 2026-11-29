from ..operations_core.limits import CapacityPolicy


CAPACITY = CapacityPolicy(
    label='spent battery collections',
    unit='packs',
    maximum=95,
    warning=75,
)
REPORT_METRIC = 'returns capacity'
