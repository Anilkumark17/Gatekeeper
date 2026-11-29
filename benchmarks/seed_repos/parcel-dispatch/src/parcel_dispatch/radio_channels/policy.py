from ..operations_core.limits import CapacityPolicy


CAPACITY = CapacityPolicy(
    label='handheld radio coordination',
    unit='allocations',
    maximum=50,
    warning=40,
)
REPORT_METRIC = 'radio availability'
