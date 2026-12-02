"""Closed Finance domain exceptions mapped cleanly to HTTP error envelopes."""

from __future__ import annotations


class FinanceError(RuntimeError):
    """Base Finance domain error with closed machine-readable code and HTTP status."""

    status_code: int = 400

    def __init__(self, code: str, message: str | None = None, *, status_code: int | None = None) -> None:
        """Initialize a Finance domain error with closed code and optional HTTP status."""
        super().__init__(message or code)
        self.code = code
        self.message = message or code
        if status_code is not None:
            self.status_code = status_code


class FinanceNotFoundError(FinanceError):
    """Raised when a requested Finance entity does not exist."""

    status_code = 404


class FinanceConflictError(FinanceError):
    """Raised when a Finance mutation conflicts with existing state or replay history."""

    status_code = 409


class FinanceValidationError(FinanceError):
    """Raised when Finance request inputs fail domain validation."""

    status_code = 422


class FinancePreconditionError(FinanceError):
    """Raised when a Finance operation's required state precondition is not met."""

    status_code = 409


class FinanceUnavailableError(FinanceError):
    """Raised when an external payout provider or required Finance dependency is unavailable."""

    status_code = 503
