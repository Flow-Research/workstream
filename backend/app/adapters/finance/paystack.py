"""Paystack implementation of FinancePayoutAdapter and webhook signature verifier (§13)."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import hmac
import json
import re
import time
from typing import Any, Literal
from urllib.parse import quote, urlsplit

import httpx
from workstream_external_services import ExternalServiceAdapterIdentity

from app.interfaces.finance_payout import (
    FINANCE_PAYOUT_CAPABILITY_KEY,
    PAYSTACK_PROVIDER,
    BankDirectoryEntry,
    CreatedRecipientFact,
    FinancePayoutAmbiguousError,
    FinancePayoutProtocolError,
    FinancePayoutRejectedError,
    FinancePayoutUnavailableError,
    RecipientVerificationFact,
    ResolvedBankAccountFact,
    TransferObservationFact,
)

PAYSTACK_PRODUCTION_ORIGIN = "https://api.paystack.co"
PAYSTACK_TRANSFER_REASON = "Workstream contribution"
MAX_WEBHOOK_SIGNATURE_HEADER_BYTES = 8_192
MAX_WEBHOOK_BODY_BYTES = 256 * 1024
WEBHOOK_TIMESTAMP_TOLERANCE_SECONDS = 300
_HEX_SHA512_RE = re.compile(r"^[0-9a-f]{128}$")
_SAFE_RECIPIENT_RE = re.compile(r"^[A-Za-z0-9_-]{4,128}$")
_SAFE_REF_RE = re.compile(r"^fs_[0-9a-f]{32}$")
_NUBAN_RE = re.compile(r"^[0-9]{10}$")
_BANK_CODE_RE = re.compile(r"^[A-Za-z0-9_-]{2,20}$")


@dataclass(frozen=True, slots=True)
class PaystackAdapterConfig:
    """Validated non-secret runtime settings for the Paystack payout adapter."""

    api_base_url: str
    expected_domain: Literal["test", "live"]
    expected_integration_id: str | None
    request_timeout_seconds: float = 15.0


@dataclass(frozen=True, slots=True)
class VerifiedPaystackWebhook:
    """In-memory proof of a signature-verified, normalized Paystack webhook (§13.3)."""

    auth_mode: Literal["timestamped", "legacy_hmac"]
    event_type: str
    actionable: bool
    provider_event_key: str
    reference: str | None
    provider_transfer_code: str | None
    provider_transfer_id: str | None
    normalized_status: Literal["pending", "otp", "success", "failed", "reversed", "unknown"]
    amount_kobo: int | None
    currency: str | None
    recipient_code: str | None
    provider_recipient_id: str | None
    domain: str | None
    provider_integration_id: str | None
    provider_event_timestamp: str | None


class PaystackWebhookAuthError(ValueError):
    """Raised when Paystack webhook signature authentication fails (maps to HTTP 401)."""


class PaystackWebhookPayloadError(ValueError):
    """Raised when an authenticated Paystack actionable payload is malformed (maps to HTTP 400)."""


def _normalize_status(raw: object) -> Literal["pending", "otp", "success", "failed", "reversed", "unknown"]:
    """Handle normalize status for Finance."""
    val = str(raw or "").strip().lower()
    if val in ("success", "succeeded"):
        return "success"
    if val in ("failed", "abandoned", "rejected"):
        return "failed"
    if val == "reversed":
        return "reversed"
    if val == "otp":
        return "otp"
    if val in ("pending", "queued", "processing", "received"):
        return "pending"
    return "unknown"


def _map_failure_reason(raw_reason: object) -> str | None:
    """Handle map failure reason for Finance."""
    text = str(raw_reason or "").strip().lower()
    if not text:
        return None
    if any(tok in text for tok in ("recipient", "account", "destination", "bank", "inactive")):
        return "DESTINATION_UNAVAILABLE"
    if any(tok in text for tok in ("insufficient", "balance", "limit", "declined", "rejected")):
        return "ADAPTER_REJECTED"
    return "UNKNOWN_PROVIDER_FAILURE"


def _str_or_none(value: Any) -> str | None:
    """Handle str or none for Finance."""
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    text = str(value).strip()
    return text or None


def _int_or_none(value: Any) -> int | None:
    """Handle int or none for Finance."""
    if type(value) is int:
        return value
    return None


def _extract_recipient(data: dict[str, Any]) -> tuple[str | None, str | None]:
    """Handle extract recipient for Finance."""
    recipient = data.get("recipient")
    if isinstance(recipient, dict):
        return _str_or_none(recipient.get("recipient_code")), _str_or_none(recipient.get("id"))
    if isinstance(recipient, str):
        return _str_or_none(recipient), None
    if type(recipient) is int:
        return None, str(recipient)
    return _str_or_none(data.get("recipient_code")), _str_or_none(data.get("recipient_id"))


def _parse_transfer_data(data: dict[str, Any], *, fallback_reference: str = "") -> TransferObservationFact:
    """Handle parse transfer data for Finance."""
    reference = _str_or_none(data.get("reference")) or fallback_reference
    if not reference:
        raise FinancePayoutProtocolError("missing_transfer_reference")
    recipient_code, recipient_id = _extract_recipient(data)
    status = _normalize_status(data.get("status"))
    failure_reason = (
        _map_failure_reason(data.get("complete_message") or data.get("failures") or data.get("reason"))
        if status == "failed"
        else None
    )
    if status == "failed" and failure_reason is None:
        failure_reason = "UNKNOWN_PROVIDER_FAILURE"
    return TransferObservationFact(
        reference=reference,
        provider_transfer_code=_str_or_none(data.get("transfer_code")),
        provider_transfer_id=_str_or_none(data.get("id")),
        normalized_status=status,
        amount_kobo=_int_or_none(data.get("amount")),
        currency=_str_or_none(data.get("currency")),
        recipient_code=recipient_code,
        provider_recipient_id=recipient_id,
        domain=_str_or_none(data.get("domain")),
        provider_integration_id=_str_or_none(data.get("integration")),
        failure_reason_code=failure_reason,
    )


def verify_paystack_webhook_signature(
    *,
    raw_body: bytes,
    headers: dict[str, str],
    auth_mode: Literal["timestamped", "legacy_hmac"],
    signing_keys: tuple[str, ...] = (),
    legacy_secret_key: str | None = None,
    now_epoch: int | None = None,
) -> VerifiedPaystackWebhook:
    """Authenticate raw Paystack webhook bytes under the exact selected mode (no fallback) (§13.3)."""
    if not isinstance(raw_body, bytes) or len(raw_body) == 0 or len(raw_body) > MAX_WEBHOOK_BODY_BYTES:
        raise PaystackWebhookAuthError("invalid_webhook_body_size")
    lowered = {k.lower(): v for k, v in headers.items()}

    if auth_mode == "timestamped":
        header_val = lowered.get("paystack-signature")
        if not header_val or len(header_val.encode("utf-8")) > MAX_WEBHOOK_SIGNATURE_HEADER_BYTES:
            raise PaystackWebhookAuthError("missing_or_oversized_timestamped_signature")
        if not signing_keys or len(signing_keys) > 2:
            raise PaystackWebhookAuthError("signing_keys_not_configured")
        timestamps: list[str] = []
        v1_sigs: list[str] = []
        for part in header_val.split(","):
            item = part.strip()
            if "=" not in item:
                continue
            k, v = item.split("=", 1)
            k, v = k.strip(), v.strip()
            if k == "t":
                timestamps.append(v)
            elif k == "v1":
                if ":" in v:
                    _, sig = v.split(":", 1)
                    v1_sigs.append(sig.strip())
                else:
                    v1_sigs.append(v)
        if len(timestamps) != 1 or not re.fullmatch(r"[0-9]{1,12}", timestamps[0]) or not v1_sigs:
            raise PaystackWebhookAuthError("malformed_timestamped_signature")
        ts_int = int(timestamps[0])
        current = int(time.time()) if now_epoch is None else now_epoch
        if abs(current - ts_int) > WEBHOOK_TIMESTAMP_TOLERANCE_SECONDS:
            raise PaystackWebhookAuthError("webhook_timestamp_out_of_window")
        signed_input = timestamps[0].encode("ascii") + b"." + raw_body
        matched = False
        for sig in v1_sigs:
            if not _HEX_SHA512_RE.fullmatch(sig):
                continue
            for secret in signing_keys:
                expected = hmac.new(secret.encode("utf-8"), signed_input, hashlib.sha512).hexdigest()
                if hmac.compare_digest(expected, sig):
                    matched = True
                    break
            if matched:
                break
        if not matched:
            raise PaystackWebhookAuthError("timestamped_signature_mismatch")
    elif auth_mode == "legacy_hmac":
        header_val = lowered.get("x-paystack-signature")
        if not header_val or not _HEX_SHA512_RE.fullmatch(header_val.strip()):
            raise PaystackWebhookAuthError("missing_or_invalid_legacy_signature")
        if not legacy_secret_key:
            raise PaystackWebhookAuthError("legacy_secret_not_configured")
        expected = hmac.new(legacy_secret_key.encode("utf-8"), raw_body, hashlib.sha512).hexdigest()
        if not hmac.compare_digest(expected, header_val.strip()):
            raise PaystackWebhookAuthError("legacy_signature_mismatch")
    else:
        raise PaystackWebhookAuthError("unsupported_auth_mode")

    try:
        envelope = json.loads(raw_body.decode("utf-8"))
    except Exception as exc:
        raise PaystackWebhookPayloadError("invalid_json") from exc
    if not isinstance(envelope, dict) or not isinstance(envelope.get("event"), str):
        raise PaystackWebhookPayloadError("missing_event_type")

    event_type = envelope["event"].strip()
    actionable = event_type in ("transfer.success", "transfer.failed", "transfer.reversed")
    if not actionable:
        fallback_key = "sha256:" + hashlib.sha256(f"noop:{event_type}".encode("utf-8")).hexdigest()
        return VerifiedPaystackWebhook(
            auth_mode=auth_mode,
            event_type=event_type,
            actionable=False,
            provider_event_key=fallback_key,
            reference=None,
            provider_transfer_code=None,
            provider_transfer_id=None,
            normalized_status="unknown",
            amount_kobo=None,
            currency=None,
            recipient_code=None,
            provider_recipient_id=None,
            domain=None,
            provider_integration_id=None,
            provider_event_timestamp=None,
        )

    data = envelope.get("data")
    if not isinstance(data, dict):
        raise PaystackWebhookPayloadError("missing_actionable_data")
    reference = _str_or_none(data.get("reference"))
    if not reference:
        raise PaystackWebhookPayloadError("missing_actionable_reference")
    recipient_code, recipient_id = _extract_recipient(data)
    status_from_event: dict[str, Literal["success", "failed", "reversed"]] = {
        "transfer.success": "success",
        "transfer.failed": "failed",
        "transfer.reversed": "reversed",
    }
    normalized_status = status_from_event[event_type]
    provider_transfer_id = _str_or_none(data.get("id"))
    provider_transfer_code = _str_or_none(data.get("transfer_code"))
    provider_ts = _str_or_none(data.get("updated_at") or data.get("created_at") or envelope.get("created_at"))
    explicit_event_id = _str_or_none(envelope.get("id"))
    if explicit_event_id:
        event_key = f"evt:{explicit_event_id}"
    else:
        dedup_material = json.dumps(
            {
                "event": event_type,
                "reference": reference,
                "transfer_id": provider_transfer_id,
                "transfer_code": provider_transfer_code,
                "status": normalized_status,
                "timestamp": provider_ts,
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        event_key = "sha256:" + hashlib.sha256(dedup_material).hexdigest()

    return VerifiedPaystackWebhook(
        auth_mode=auth_mode,
        event_type=event_type,
        actionable=True,
        provider_event_key=event_key,
        reference=reference,
        provider_transfer_code=provider_transfer_code,
        provider_transfer_id=provider_transfer_id,
        normalized_status=normalized_status,
        amount_kobo=_int_or_none(data.get("amount")),
        currency=_str_or_none(data.get("currency")),
        recipient_code=recipient_code,
        provider_recipient_id=recipient_id,
        domain=_str_or_none(data.get("domain")),
        provider_integration_id=_str_or_none(data.get("integration")),
        provider_event_timestamp=provider_ts,
    )


class PaystackPayoutAdapter:
    """Bounded, non-redirecting HTTPS Paystack adapter with zero secret leakage (§13)."""

    def __init__(
        self,
        config: PaystackAdapterConfig,
        secret_key: str,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        """Handle init for Finance."""
        parsed = urlsplit(config.api_base_url)
        if parsed.scheme not in ("https", "http") or not parsed.netloc or parsed.query or parsed.fragment:
            raise FinancePayoutProtocolError("invalid_paystack_base_url")
        if not secret_key or not secret_key.strip():
            raise FinancePayoutProtocolError("missing_paystack_secret_key")
        self._config = config
        self._base_url = config.api_base_url.rstrip("/")
        self._secret_key = secret_key.strip()
        self._transport = transport
        self._identity = ExternalServiceAdapterIdentity(
            FINANCE_PAYOUT_CAPABILITY_KEY, PAYSTACK_PROVIDER
        )

    @property
    def identity(self) -> ExternalServiceAdapterIdentity:
        """Handle identity for Finance."""
        return self._identity

    def _client(self) -> httpx.AsyncClient:
        """Handle client for Finance."""
        return httpx.AsyncClient(
            base_url=self._base_url,
            headers={
                "Authorization": f"Bearer {self._secret_key}",
                "Accept": "application/json",
                "Content-Type": "application/json",
            },
            timeout=httpx.Timeout(self._config.request_timeout_seconds),
            follow_redirects=False,
            trust_env=False,
            transport=self._transport,
        )

    async def list_banks(self, *, currency: str = "NGN") -> list[BankDirectoryEntry]:
        """Fetch active supported NGN banks from Paystack GET /bank."""
        if currency != "NGN":
            raise FinancePayoutRejectedError("unsupported_currency")
        try:
            async with self._client() as client:
                response = await client.get("/bank", params={"currency": currency})
        except (httpx.TimeoutException, httpx.TransportError):
            raise FinancePayoutUnavailableError("paystack_bank_list_unavailable") from None
        if response.status_code >= 500 or response.status_code == 429:
            raise FinancePayoutUnavailableError("paystack_bank_list_unavailable")
        if response.status_code != 200:
            raise FinancePayoutUnavailableError("paystack_bank_list_error")
        try:
            payload = response.json()
        except Exception:
            raise FinancePayoutProtocolError("invalid_provider_json") from None
        if not isinstance(payload, dict) or payload.get("status") is not True or not isinstance(payload.get("data"), list):
            raise FinancePayoutProtocolError("invalid_bank_list_payload")
        banks: list[BankDirectoryEntry] = []
        for item in payload["data"]:
            if not isinstance(item, dict):
                continue
            code = _str_or_none(item.get("code"))
            name = _str_or_none(item.get("name"))
            if not code or not name or not bool(item.get("active", True)):
                continue
            banks.append(
                BankDirectoryEntry(
                    bank_code=code,
                    bank_name=name,
                    currency=_str_or_none(item.get("currency")) or currency,
                    active=True,
                )
            )
        return banks

    async def resolve_bank_account(
        self,
        *,
        account_number: str,
        bank_code: str,
    ) -> ResolvedBankAccountFact:
        """Resolve a 10-digit NUBAN account number via Paystack GET /bank/resolve."""
        if not _NUBAN_RE.fullmatch(account_number) or not _BANK_CODE_RE.fullmatch(bank_code):
            raise FinancePayoutRejectedError("invalid_bank_account_input")
        try:
            async with self._client() as client:
                response = await client.get(
                    "/bank/resolve",
                    params={"account_number": account_number, "bank_code": bank_code},
                )
        except (httpx.TimeoutException, httpx.TransportError):
            raise FinancePayoutUnavailableError("paystack_resolve_unavailable") from None
        if response.status_code >= 500 or response.status_code == 429:
            raise FinancePayoutUnavailableError("paystack_resolve_unavailable")
        try:
            payload = response.json()
        except Exception:
            raise FinancePayoutProtocolError("invalid_provider_json") from None
        if response.status_code != 200 or not isinstance(payload, dict) or payload.get("status") is not True:
            raise FinancePayoutRejectedError("bank_account_resolution_failed")
        data = payload.get("data")
        if not isinstance(data, dict):
            raise FinancePayoutProtocolError("missing_resolve_data")
        account_name = _str_or_none(data.get("account_name"))
        if not account_name:
            raise FinancePayoutRejectedError("bank_account_name_missing")
        return ResolvedBankAccountFact(
            account_number_last4=account_number[-4:],
            account_name=account_name,
            bank_code=bank_code,
        )

    async def create_transfer_recipient(
        self,
        *,
        name: str,
        account_number: str,
        bank_code: str,
        currency: str = "NGN",
    ) -> CreatedRecipientFact:
        """Create a Paystack NUBAN transfer recipient via POST /transferrecipient."""
        if not _NUBAN_RE.fullmatch(account_number) or not _BANK_CODE_RE.fullmatch(bank_code):
            raise FinancePayoutRejectedError("invalid_bank_account_input")
        if not name or not name.strip() or currency != "NGN":
            raise FinancePayoutRejectedError("invalid_recipient_input")
        try:
            async with self._client() as client:
                response = await client.post(
                    "/transferrecipient",
                    json={
                        "type": "nuban",
                        "name": name.strip()[:120],
                        "account_number": account_number,
                        "bank_code": bank_code,
                        "currency": currency,
                    },
                )
        except (httpx.TimeoutException, httpx.TransportError):
            raise FinancePayoutUnavailableError("paystack_recipient_create_unavailable") from None
        if response.status_code >= 500 or response.status_code == 429:
            raise FinancePayoutUnavailableError("paystack_recipient_create_unavailable")
        try:
            payload = response.json()
        except Exception:
            raise FinancePayoutProtocolError("invalid_provider_json") from None
        if (
            response.status_code not in (200, 201)
            or not isinstance(payload, dict)
            or payload.get("status") is not True
            or not isinstance(payload.get("data"), dict)
        ):
            raise FinancePayoutRejectedError("recipient_creation_rejected")
        data = payload["data"]
        domain = _str_or_none(data.get("domain"))
        if domain is not None and domain != self._config.expected_domain:
            raise FinancePayoutRejectedError("provider_domain_mismatch")
        integration = _str_or_none(data.get("integration"))
        if (
            self._config.expected_integration_id is not None
            and integration is not None
            and integration != self._config.expected_integration_id
        ):
            raise FinancePayoutRejectedError("provider_integration_mismatch")
        recipient_code = _str_or_none(data.get("recipient_code"))
        if not recipient_code:
            raise FinancePayoutProtocolError("missing_recipient_code")
        details = data.get("details") if isinstance(data.get("details"), dict) else {}
        return CreatedRecipientFact(
            recipient_code=recipient_code,
            provider_recipient_id=_str_or_none(data.get("id")),
            account_name=_str_or_none(data.get("name")) or name.strip(),
            bank_code=_str_or_none(details.get("bank_code")) or bank_code,
            bank_name=_str_or_none(details.get("bank_name")) or bank_code,
            currency=_str_or_none(data.get("currency")) or currency,
            domain=domain,
            provider_integration_id=integration,
        )

    async def verify_recipient(self, recipient_code: str) -> RecipientVerificationFact:
        """Handle verify recipient for Finance."""
        if not _SAFE_RECIPIENT_RE.fullmatch(recipient_code):
            raise FinancePayoutRejectedError("invalid_recipient_code")
        try:
            async with self._client() as client:
                response = await client.get(f"/transferrecipient/{quote(recipient_code, safe='')}")
        except (httpx.TimeoutException, httpx.TransportError):
            raise FinancePayoutUnavailableError("paystack_transport_unavailable") from None
        if response.status_code == 404:
            raise FinancePayoutRejectedError("recipient_not_found")
        if response.status_code >= 500 or response.status_code == 429:
            raise FinancePayoutUnavailableError("paystack_provider_unavailable")
        if response.status_code != 200:
            raise FinancePayoutRejectedError("recipient_verification_rejected")
        try:
            payload = response.json()
        except Exception:
            raise FinancePayoutProtocolError("invalid_provider_json") from None
        if not isinstance(payload, dict) or payload.get("status") is not True or not isinstance(payload.get("data"), dict):
            raise FinancePayoutRejectedError("recipient_verification_rejected")
        data = payload["data"]
        domain = _str_or_none(data.get("domain"))
        if domain is not None and domain != self._config.expected_domain:
            raise FinancePayoutRejectedError("provider_domain_mismatch")
        integration = _str_or_none(data.get("integration"))
        if (
            self._config.expected_integration_id is not None
            and integration is not None
            and integration != self._config.expected_integration_id
        ):
            raise FinancePayoutRejectedError("provider_integration_mismatch")
        return RecipientVerificationFact(
            recipient_code=_str_or_none(data.get("recipient_code")) or recipient_code,
            currency=_str_or_none(data.get("currency")) or "",
            active=bool(data.get("active", False)) and not bool(data.get("is_deleted", False)),
            provider_recipient_id=_str_or_none(data.get("id")),
            provider_integration_id=integration,
            domain=domain,
        )

    async def initiate_transfer(
        self,
        *,
        reference: str,
        recipient_code: str,
        amount_kobo: int,
        currency: str = "NGN",
    ) -> TransferObservationFact:
        """Handle initiate transfer for Finance."""
        if not _SAFE_REF_RE.fullmatch(reference):
            raise FinancePayoutProtocolError("invalid_transfer_reference")
        if not _SAFE_RECIPIENT_RE.fullmatch(recipient_code):
            raise FinancePayoutProtocolError("invalid_recipient_code")
        if type(amount_kobo) is not int or amount_kobo < 1 or currency != "NGN":
            raise FinancePayoutProtocolError("invalid_transfer_amount_or_currency")
        body = {
            "source": "balance",
            "amount": amount_kobo,
            "currency": currency,
            "recipient": recipient_code,
            "reference": reference,
            "reason": PAYSTACK_TRANSFER_REASON,
        }
        try:
            async with self._client() as client:
                response = await client.post("/transfer", json=body)
        except (httpx.TimeoutException, httpx.TransportError):
            raise FinancePayoutAmbiguousError("paystack_initiate_ambiguous") from None
        if response.status_code >= 500 or response.status_code == 429:
            raise FinancePayoutAmbiguousError("paystack_initiate_ambiguous")
        try:
            payload = response.json()
        except Exception:
            raise FinancePayoutAmbiguousError("paystack_initiate_invalid_json") from None
        if not isinstance(payload, dict):
            raise FinancePayoutAmbiguousError("paystack_initiate_invalid_body")
        if response.status_code in (400, 401, 403, 404, 422) or payload.get("status") is not True:
            msg = str(payload.get("message") or "").lower()
            if "duplicate" in msg or "reference" in msg:
                raise FinancePayoutAmbiguousError("paystack_duplicate_reference")
            raise FinancePayoutRejectedError(
                _map_failure_reason(msg) or "ADAPTER_REJECTED"
            )
        data = payload.get("data")
        if not isinstance(data, dict):
            raise FinancePayoutAmbiguousError("paystack_initiate_missing_data")
        return _parse_transfer_data(data, fallback_reference=reference)

    async def verify_transfer(self, reference: str) -> TransferObservationFact | None:
        """Handle verify transfer for Finance."""
        if not _SAFE_REF_RE.fullmatch(reference):
            raise FinancePayoutProtocolError("invalid_transfer_reference")
        try:
            async with self._client() as client:
                response = await client.get(f"/transfer/verify/{quote(reference, safe='')}")
        except (httpx.TimeoutException, httpx.TransportError):
            raise FinancePayoutUnavailableError("paystack_verify_unavailable") from None
        if response.status_code == 404:
            return None
        if response.status_code >= 500 or response.status_code == 429:
            raise FinancePayoutUnavailableError("paystack_verify_unavailable")
        if response.status_code != 200:
            raise FinancePayoutUnavailableError("paystack_verify_unexpected_status")
        try:
            payload = response.json()
        except Exception:
            raise FinancePayoutProtocolError("invalid_provider_json") from None
        if not isinstance(payload, dict) or payload.get("status") is not True or not isinstance(payload.get("data"), dict):
            return None
        return _parse_transfer_data(payload["data"], fallback_reference=reference)

    async def finalize_transfer_otp(
        self,
        *,
        transfer_code: str,
        otp: str,
    ) -> TransferObservationFact:
        """Handle finalize transfer otp for Finance."""
        if not transfer_code or not otp or not otp.isascii():
            raise FinancePayoutProtocolError("invalid_otp_input")
        try:
            async with self._client() as client:
                response = await client.post(
                    "/transfer/finalize_transfer",
                    json={"transfer_code": transfer_code, "otp": otp},
                )
        except (httpx.TimeoutException, httpx.TransportError):
            raise FinancePayoutAmbiguousError("paystack_otp_ambiguous") from None
        if response.status_code >= 500 or response.status_code == 429:
            raise FinancePayoutAmbiguousError("paystack_otp_ambiguous")
        try:
            payload = response.json()
        except Exception:
            raise FinancePayoutAmbiguousError("paystack_otp_invalid_json") from None
        if not isinstance(payload, dict):
            raise FinancePayoutAmbiguousError("paystack_otp_invalid_body")
        if response.status_code in (400, 401, 403, 404, 422) or payload.get("status") is not True:
            raise FinancePayoutRejectedError("OTP_REJECTED")
        data = payload.get("data")
        if not isinstance(data, dict):
            raise FinancePayoutAmbiguousError("paystack_otp_missing_data")
        return _parse_transfer_data(data, fallback_reference=transfer_code)
