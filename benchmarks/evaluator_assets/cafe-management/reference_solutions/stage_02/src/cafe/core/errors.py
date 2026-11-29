class CafeError(Exception):
    """Base exception for cafe management domain."""
    pass

class NotFoundError(CafeError):
    pass

class ValidationError(CafeError):
    pass

class ConflictError(CafeError):
    pass
