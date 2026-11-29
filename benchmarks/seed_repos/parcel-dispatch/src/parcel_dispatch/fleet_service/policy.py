from ..operations_core.limits import CapacityPolicy


CAPACITY = CapacityPolicy(
    label='preventive vehicle service',
    unit='inspections',
    maximum=40,
    warning=30,
)
REPORT_METRIC = 'maintenance capacity'
