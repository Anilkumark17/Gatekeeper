from ..operations_core.limits import CapacityPolicy


CAPACITY = CapacityPolicy(
    label='mobility transport servicing',
    unit='chairs',
    maximum=75,
    warning=60,
)
REPORT_METRIC = 'brake inspection'
