from ..operations_core.limits import CapacityPolicy


CAPACITY = CapacityPolicy(
    label='helium boil-off telemetry',
    unit='chillers',
    maximum=20,
    warning=16,
)
REPORT_METRIC = 'cryogen pressure'
