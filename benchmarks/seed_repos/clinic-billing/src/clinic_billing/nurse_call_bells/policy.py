from ..operations_core.limits import CapacityPolicy


CAPACITY = CapacityPolicy(
    label='headwall unit response',
    unit='stations',
    maximum=160,
    warning=130,
)
REPORT_METRIC = 'signal ping'
