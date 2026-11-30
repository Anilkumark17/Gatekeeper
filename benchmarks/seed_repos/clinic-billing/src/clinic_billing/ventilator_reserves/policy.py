from ..operations_core.limits import CapacityPolicy


CAPACITY = CapacityPolicy(
    label='icu ventilator cycles',
    unit='units',
    maximum=40,
    warning=32,
)
REPORT_METRIC = 'flow sensor check'
