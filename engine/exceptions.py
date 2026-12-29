from __future__ import annotations


class WMSDomainError(ValueError):
    pass


class EntityNotFoundError(WMSDomainError):
    pass


class InvalidLocationTypeError(WMSDomainError):
    pass


class InsufficientStockError(WMSDomainError):
    pass


class CapacityExceededError(WMSDomainError):
    pass


class InvalidStateTransitionError(WMSDomainError):
    pass
