from ..operations_core.limits import CapacityPolicy


CAPACITY = CapacityPolicy(
    label='pallet circulation planning',
    unit='pallets',
    maximum=650,
    warning=495,
)
REPORT_METRIC = 'pallet workload'
