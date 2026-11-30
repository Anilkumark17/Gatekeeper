from ..operations_core.limits import CapacityPolicy


CAPACITY = CapacityPolicy(
    label='clean linen dispatch',
    unit='bundles',
    maximum=300,
    warning=240,
)
REPORT_METRIC = 'linen hygiene'
