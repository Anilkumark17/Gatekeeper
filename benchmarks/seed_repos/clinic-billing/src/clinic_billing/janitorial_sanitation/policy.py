from ..operations_core.limits import CapacityPolicy


CAPACITY = CapacityPolicy(
    label='terminal cleaning audits',
    unit='rooms',
    maximum=65,
    warning=50,
)
REPORT_METRIC = 'uv sanitation'
