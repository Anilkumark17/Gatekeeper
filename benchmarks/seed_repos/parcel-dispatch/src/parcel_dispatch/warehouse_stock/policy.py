from ..operations_core.limits import CapacityPolicy


CAPACITY = CapacityPolicy(
    label='stock count verification',
    unit='bins',
    maximum=220,
    warning=180,
)
REPORT_METRIC = 'count capacity'
