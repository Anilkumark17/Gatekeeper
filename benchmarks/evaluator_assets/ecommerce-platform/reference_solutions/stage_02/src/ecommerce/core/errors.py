class EcommerceError(Exception):
    """Base exception for ecommerce platform."""
    pass

class NotFoundError(EcommerceError):
    pass

class ValidationError(EcommerceError):
    pass

class InvalidStateTransitionError(EcommerceError):
    pass

class IdempotencyConflictError(EcommerceError):
    pass

class PaymentError(EcommerceError):
    pass
