from ..operations_core.limits import CapacityPolicy


CAPACITY = CapacityPolicy(
    label='freezer stability logs',
    unit='vials',
    maximum=500,
    warning=400,
)
REPORT_METRIC = 'temp alarms'
