class BankingError(Exception):
    """Base exception for banking domain."""
    pass

class NotFoundError(BankingError):
    pass

class ValidationError(BankingError):
    pass

class InsufficientFundsError(BankingError):
    pass

class LimitExceededError(BankingError):
    pass

class IdempotencyConflictError(BankingError):
    pass

class InvalidStateTransitionError(BankingError):
    pass

class ProviderTransientError(BankingError):
    pass

class FraudHoldError(BankingError):
    pass
