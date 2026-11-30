from ..operations_core.limits import CapacityPolicy


CAPACITY = CapacityPolicy(
    label='transducer disinfection',
    unit='probes',
    maximum=55,
    warning=42,
)
REPORT_METRIC = 'acoustic gel level'
