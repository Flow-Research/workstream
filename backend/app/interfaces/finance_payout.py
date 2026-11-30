"""Typed capability port for Finance external payout providers (ADR 0014, §13)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Protocol

from workstream_external_services import ExternalServiceAdapter

FINANCE_PAYOUT_CAPABILITY_KEY = "finance_payout"
PAYSTACK_PROVIDER = "paystack"


class FinancePayoutError(RuntimeError):
    """Base closed error for Finance payout provider operations (never chains secrets)."""

    def __init__(self, code: str, message: str | None = None) -> None:
        super().__init__(message or code)
        self.code = code


class FinancePayoutUnavailableError(FinancePayoutError):
    """Retryable transport/5xx/rate-limit failure where no conclusive result was received."""


class FinancePayoutAmbiguousError(FinancePayoutError):
    """Outcome is uncertain after possible provider initiation; reconcile by same reference."""


class FinancePayoutRejectedError(FinancePayoutError):
    """Conclusive provider refusal (e.g., invalid/inactive destination or refused transfer)."""


class FinancePayoutProtocolError(FinancePayoutError):
    """Malformed, mismatched, or unexpected provider payload."""


@dataclass(frozen=True, slots=True)
class BankDirectoryEntry:
    """One supported NGN bank entry from the payout provider directory."""

    bank_code: str
    bank_name: str
    currency: str
    active: bool


@dataclass(frozen=True, slots=True)
class ResolvedBankAccountFact:
    """Verified NUBAN account holder name resolved via provider."""

    account_number_last4: str
    account_name: str
    bank_code: str


@dataclass(frozen=True, slots=True)
class CreatedRecipientFact:
    """Provider recipient created from a verified NUBAN bank account."""

    recipient_code: str
    provider_recipient_id: str | None
    account_name: str
    bank_code: str
    bank_name: str
    currency: str
    domain: str | None
    provider_integration_id: str | None


@dataclass(frozen=True, slots=True)
class RecipientVerificationFact:
    """Normalized active recipient identity verified with the provider."""

    recipient_code: str
    currency: str
    active: bool
    provider_recipient_id: str | None
    provider_integration_id: str | None
    domain: str | None


@dataclass(frozen=True, slots=True)
class TransferObservationFact:
    """Normalized provider transfer state returned by initiate, verify, or OTP finalize."""

    reference: str
    provider_transfer_code: str | None
    provider_transfer_id: str | None
    normalized_status: Literal["pending", "otp", "success", "failed", "reversed", "unknown"]
    amount_kobo: int | None
    currency: str | None
    recipient_code: str | None
    provider_recipient_id: str | None
    domain: str | None
    provider_integration_id: str | None
    failure_reason_code: str | None


class FinancePayoutAdapter(ExternalServiceAdapter, Protocol):
    """Provider-neutral Finance payout capability port (§13.1)."""

    async def list_banks(self, *, currency: str = "NGN") -> list[BankDirectoryEntry]:
        """List active supported banks for the given currency."""
        ...

    async def resolve_bank_account(
        self,
        *,
        account_number: str,
        bank_code: str,
    ) -> ResolvedBankAccountFact:
        """Resolve a 10-digit NUBAN account number to its verified account holder name."""
        ...

    async def create_transfer_recipient(
        self,
        *,
        name: str,
        account_number: str,
        bank_code: str,
        currency: str = "NGN",
    ) -> CreatedRecipientFact:
        """Create a provider transfer recipient from a verified NUBAN bank account."""
        ...

    async def verify_recipient(self, recipient_code: str) -> RecipientVerificationFact:
        """Fetch and validate an existing provider recipient by code."""
        ...

    async def initiate_transfer(
        self,
        *,
        reference: str,
        recipient_code: str,
        amount_kobo: int,
        currency: str = "NGN",
    ) -> TransferObservationFact:
        """Initiate a transfer with fixed reason 'Workstream contribution' and exact reference."""
        ...

    async def verify_transfer(self, reference: str) -> TransferObservationFact | None:
        """Verify transfer state by persisted reference; None means provider 404 (not conclusive)."""
        ...

    async def finalize_transfer_otp(
        self,
        *,
        transfer_code: str,
        otp: str,
    ) -> TransferObservationFact:
        """Submit transient in-memory OTP for an existing transfer; never log or persist OTP."""
        ...
