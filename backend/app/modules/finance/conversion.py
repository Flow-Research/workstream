"""Exact Finance decimal conversion, settlement plan hashing, and transfer references (§12–13)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal, ROUND_HALF_UP, localcontext
import re
from uuid import UUID

from app.core.financial_wire import format_award_quantity, require_canonical_quantity
from app.core.hashing import canonical_json_hash

MAX_PROVIDER_KOBO = 9_007_199_254_740_991
DECIMAL_PRECISION = 80
_MAX_EXACT_PRODUCT = Decimal("1e40")
_RATE_RE = re.compile(r"^(?:0|[1-9][0-9]{0,19})(?:\.[0-9]{1,18})?$")


class FinanceConversionError(ValueError):
    """Raised when conversion inputs or bounds violate Finance exact-arithmetic rules."""

    def __init__(self, code: str, message: str | None = None) -> None:
        """Handle init for Finance."""
        super().__init__(message or code)
        self.code = code


@dataclass(frozen=True, slots=True)
class PayoutConversionResult:
    """Exact derived NGN product, rounded NGN payout, and integer kobo."""

    exact_ngn_product: str
    payout_ngn: str
    payout_kobo: int


@dataclass(frozen=True, slots=True)
class SettlementPlanHashInput:
    """Complete 21-field immutable settlement-plan payload per §12.1."""

    plan_id: UUID
    obligation_id: UUID
    plan_version: int
    source_award_digest: str
    finance_rule_version_id: UUID
    arrangement_version_id: UUID
    payee_id: UUID
    payee_project_profile_id: UUID
    mode: str
    original_instrument_type: str
    original_unit_code: str
    original_quantity: str
    destination_id: UUID | None
    destination_digest: str | None
    ngn_per_point: str | None
    exact_ngn_product: str | None
    payout_ngn: str | None
    payout_kobo: int | None
    agreement_reference: str | None
    agreement_sha256: str | None
    created_at: datetime


def _validate_kobo_bounds(kobo: int, *, min_kobo: int, max_kobo: int) -> None:
    """Handle validate kobo bounds for Finance."""
    if type(min_kobo) is not int or type(max_kobo) is not int:
        raise FinanceConversionError("invalid_provider_bounds")
    if min_kobo < 1 or max_kobo < min_kobo or max_kobo > MAX_PROVIDER_KOBO:
        raise FinanceConversionError("invalid_provider_bounds")
    if kobo < 1 or kobo < min_kobo or kobo > max_kobo:
        raise FinanceConversionError("payout_out_of_provider_bounds")


def validate_ngn_per_point(rate: str) -> Decimal:
    """Validate positive Finance conversion rate with at most 18 fractional digits."""
    if not isinstance(rate, str) or not _RATE_RE.fullmatch(rate):
        raise FinanceConversionError("invalid_conversion_rate")
    if "." in rate and rate.endswith("0"):
        raise FinanceConversionError("noncanonical_conversion_rate")
    with localcontext() as ctx:
        ctx.prec = DECIMAL_PRECISION
        parsed = Decimal(rate)
    if parsed <= 0:
        raise FinanceConversionError("invalid_conversion_rate")
    return parsed


def compute_money_ngn_payout(
    original_quantity: str,
    *,
    min_kobo: int,
    max_kobo: int,
) -> PayoutConversionResult:
    """Convert exact money/NGN award without rounding; reject fractional kobo (§12.2)."""
    try:
        require_canonical_quantity(original_quantity, "money")
    except ValueError as exc:
        raise FinanceConversionError("invalid_money_quantity") from exc
    with localcontext() as ctx:
        ctx.prec = DECIMAL_PRECISION
        amount = Decimal(original_quantity)
        kobo_dec = amount * Decimal(100)
        if kobo_dec != kobo_dec.to_integral_value():
            raise FinanceConversionError("fractional_kobo_rejected")
        kobo = int(kobo_dec)
    _validate_kobo_bounds(kobo, min_kobo=min_kobo, max_kobo=max_kobo)
    canonical_amount = format_award_quantity(amount)
    return PayoutConversionResult(
        exact_ngn_product=canonical_amount,
        payout_ngn=canonical_amount,
        payout_kobo=kobo,
    )


def compute_points_to_ngn_payout(
    original_quantity: str,
    ngn_per_point: str,
    *,
    min_kobo: int,
    max_kobo: int,
) -> PayoutConversionResult:
    """Multiply whole points by pinned rate at 80-digit precision, round once HALF_UP (§12.2)."""
    try:
        require_canonical_quantity(original_quantity, "project_points")
    except ValueError as exc:
        raise FinanceConversionError("invalid_points_quantity") from exc
    rate = validate_ngn_per_point(ngn_per_point)
    with localcontext() as ctx:
        ctx.prec = DECIMAL_PRECISION
        points = Decimal(original_quantity)
        exact_product = points * rate
        if exact_product <= 0 or exact_product >= _MAX_EXACT_PRODUCT:
            raise FinanceConversionError("exact_product_out_of_range")
        rounded_ngn = exact_product.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        kobo = int(rounded_ngn * Decimal(100))
    _validate_kobo_bounds(kobo, min_kobo=min_kobo, max_kobo=max_kobo)
    return PayoutConversionResult(
        exact_ngn_product=format_award_quantity(exact_product),
        payout_ngn=format_award_quantity(rounded_ngn),
        payout_kobo=kobo,
    )


def build_settlement_plan_hash(data: SettlementPlanHashInput) -> tuple[dict, str]:
    """Build the canonical 21-field settlement plan object and its sha256 plan_hash (§12.1)."""
    if data.plan_version < 1:
        raise FinanceConversionError("invalid_plan_version")
    if data.mode not in ("money_ngn", "points_credit", "points_to_ngn"):
        raise FinanceConversionError("invalid_plan_mode")
    if data.mode == "points_credit":
        if any(
            v is not None
            for v in (
                data.destination_id,
                data.destination_digest,
                data.ngn_per_point,
                data.exact_ngn_product,
                data.payout_ngn,
                data.payout_kobo,
                data.agreement_reference,
                data.agreement_sha256,
            )
        ):
            raise FinanceConversionError("points_credit_forbids_transfer_fields")
    else:
        if any(
            v is None
            for v in (
                data.destination_id,
                data.destination_digest,
                data.exact_ngn_product,
                data.payout_ngn,
                data.payout_kobo,
                data.agreement_reference,
                data.agreement_sha256,
            )
        ):
            raise FinanceConversionError("bank_transfer_requires_destination_and_agreement")
        if data.mode == "money_ngn" and data.ngn_per_point is not None:
            raise FinanceConversionError("money_ngn_forbids_conversion_rate")
        if data.mode == "points_to_ngn" and data.ngn_per_point is None:
            raise FinanceConversionError("points_to_ngn_requires_conversion_rate")
    payload = {
        "plan_id": str(data.plan_id),
        "obligation_id": str(data.obligation_id),
        "plan_version": data.plan_version,
        "source_award_digest": data.source_award_digest,
        "finance_rule_version_id": str(data.finance_rule_version_id),
        "arrangement_version_id": str(data.arrangement_version_id),
        "payee_id": str(data.payee_id),
        "payee_project_profile_id": str(data.payee_project_profile_id),
        "mode": data.mode,
        "original_instrument_type": data.original_instrument_type,
        "original_unit_code": data.original_unit_code,
        "original_quantity": data.original_quantity,
        "destination_id": str(data.destination_id) if data.destination_id is not None else None,
        "destination_digest": data.destination_digest,
        "ngn_per_point": data.ngn_per_point,
        "exact_ngn_product": data.exact_ngn_product,
        "payout_ngn": data.payout_ngn,
        "payout_kobo": data.payout_kobo,
        "agreement_reference": data.agreement_reference,
        "agreement_sha256": data.agreement_sha256,
        "created_at": data.created_at.astimezone(UTC)
        .isoformat(timespec="microseconds")
        .replace("+00:00", "Z"),
    }
    return payload, canonical_json_hash(payload)


def provider_transfer_reference(attempt_id: UUID) -> str:
    """Derive exact 35-char Paystack transfer reference from UUIDv7 attempt ID (§13.2)."""
    if attempt_id.version != 7:
        raise FinanceConversionError("attempt_id_must_be_uuid7")
    return f"fs_{attempt_id.hex}"
