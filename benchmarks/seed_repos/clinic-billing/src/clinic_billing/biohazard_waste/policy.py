from ..operations_core.limits import CapacityPolicy


CAPACITY = CapacityPolicy(
    label='sterilization autoclave',
    unit='loads',
    maximum=70,
    warning=50,
)
REPORT_METRIC = 'autoclave temp'
