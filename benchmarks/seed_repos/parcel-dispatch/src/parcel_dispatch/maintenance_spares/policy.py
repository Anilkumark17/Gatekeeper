from ..operations_core.limits import CapacityPolicy


CAPACITY = CapacityPolicy(
    label='service-parts inventory',
    unit='parts',
    maximum=380,
    warning=300,
)
REPORT_METRIC = 'spare-parts demand'
