from .policy import CAPACITY


def remaining_capacity(amount):
    return max(CAPACITY.maximum - amount, 0)


def capacity_state(amount):
    return CAPACITY.classify(amount)
