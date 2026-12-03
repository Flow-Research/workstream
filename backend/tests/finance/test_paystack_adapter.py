"""Local HTTP & cryptographic tests for the Paystack payout adapter and webhook verifier (§13)."""

from __future__ import annotations

import hashlib
import hmac
import json
from pathlib import Path

import httpx
import pytest
from workstream_external_services import ExternalServiceConfigurationError

from app.adapters.finance import finance_payout_adapter_factory
from app.adapters.finance.paystack import (
    PAYSTACK_TRANSFER_REASON,
    PaystackAdapterConfig,
    PaystackPayoutAdapter,
    PaystackWebhookAuthError,
    verify_paystack_webhook_signature,
)
from app.core.config import Settings
from app.core.identifiers import new_record_id
from app.interfaces.finance_payout import (
    PAYSTACK_PROVIDER,
    FinancePayoutAmbiguousError,
    FinancePayoutRejectedError,
)
from app.modules.finance.conversion import provider_transfer_reference


async def test_paystack_recipient_transfer_verify_and_otp_lifecycle(tmp_path: Path) -> None:
    """Prove recipient check, transfer initiate, verify, and transient OTP finalize via HTTP."""
    secret_file = tmp_path / "paystack.key"
    secret_file.write_text("sk_test_secret_123\n", encoding="utf-8")
    seen_requests: list[tuple[str, str, dict | None]] = []
    attempt_ref = provider_transfer_reference(new_record_id())

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == "Bearer sk_test_secret_123"
        body = json.loads(request.content.decode("utf-8")) if request.content else None
        seen_requests.append((request.method, request.url.path, body))
        if request.url.path == "/transferrecipient/RCP_abc12345":
            return httpx.Response(
                200,
                json={
                    "status": True,
                    "data": {
                        "id": 98765,
                        "recipient_code": "RCP_abc12345",
                        "currency": "NGN",
                        "active": True,
                        "is_deleted": False,
                        "domain": "test",
                        "integration": 4242,
                    },
                },
            )
        if request.url.path == "/transfer":
            assert body == {
                "source": "balance",
                "amount": 302,
                "currency": "NGN",
                "recipient": "RCP_abc12345",
                "reference": attempt_ref,
                "reason": PAYSTACK_TRANSFER_REASON,
            }
            return httpx.Response(
                200,
                json={
                    "status": True,
                    "data": {
                        "id": 55511,
                        "transfer_code": "TRF_xyz999",
                        "reference": attempt_ref,
                        "status": "otp",
                        "amount": 302,
                        "currency": "NGN",
                        "recipient": "RCP_abc12345",
                        "domain": "test",
                        "integration": 4242,
                    },
                },
            )
        if request.url.path == "/transfer/finalize_transfer":
            assert body == {"transfer_code": "TRF_xyz999", "otp": "123456"}
            return httpx.Response(
                200,
                json={
                    "status": True,
                    "data": {
                        "id": 55511,
                        "transfer_code": "TRF_xyz999",
                        "reference": attempt_ref,
                        "status": "pending",
                        "amount": 302,
                        "currency": "NGN",
                    },
                },
            )
        if request.url.path == f"/transfer/verify/{attempt_ref}":
            return httpx.Response(
                200,
                json={
                    "status": True,
                    "data": {
                        "id": 55511,
                        "transfer_code": "TRF_xyz999",
                        "reference": attempt_ref,
                        "status": "success",
                        "amount": 302,
                        "currency": "NGN",
                        "recipient": {"id": 98765, "recipient_code": "RCP_abc12345"},
                        "domain": "test",
                        "integration": 4242,
                    },
                },
            )
        return httpx.Response(404, json={"status": False})

    settings = Settings(
        environment="development",
        finance_paystack_secret_key_file=secret_file,
        finance_paystack_expected_domain="test",
        finance_paystack_integration_id="4242",
        finance_paystack_api_base_url="http://paystack.local",
    )
    adapter = finance_payout_adapter_factory(
        settings, transport=httpx.MockTransport(handler)
    ).create(PAYSTACK_PROVIDER)

    rcp = await adapter.verify_recipient("RCP_abc12345")
    assert rcp.active is True
    assert rcp.provider_recipient_id == "98765"
    assert rcp.currency == "NGN"

    init = await adapter.initiate_transfer(
        reference=attempt_ref, recipient_code="RCP_abc12345", amount_kobo=302
    )
    assert init.normalized_status == "otp"
    assert init.provider_transfer_code == "TRF_xyz999"

    fin = await adapter.finalize_transfer_otp(transfer_code="TRF_xyz999", otp="123456")
    assert fin.normalized_status == "pending"

    ver = await adapter.verify_transfer(attempt_ref)
    assert ver is not None
    assert ver.normalized_status == "success"
    assert ver.amount_kobo == 302
    assert ver.provider_recipient_id == "98765"


async def test_paystack_ambiguous_5xx_and_production_origin_guard(tmp_path: Path) -> None:
    """5xx/timeout during initiate raises ambiguous error; production rejects non-Paystack URL."""
    secret_file = tmp_path / "paystack.key"
    secret_file.write_text("sk_live_secret\n", encoding="utf-8")

    bad_prod = Settings(
        environment="production",
        finance_paystack_secret_key_file=secret_file,
        finance_paystack_api_base_url="http://paystack.local",
    )
    with pytest.raises(ExternalServiceConfigurationError):
        finance_payout_adapter_factory(bad_prod).create(PAYSTACK_PROVIDER)

    attempt_ref = provider_transfer_reference(new_record_id())
    adapter = PaystackPayoutAdapter(
        PaystackAdapterConfig(
            api_base_url="http://paystack.local",
            expected_domain="test",
            expected_integration_id=None,
        ),
        "sk_test_123",
        transport=httpx.MockTransport(lambda _req: httpx.Response(502, text="bad gateway")),
    )
    with pytest.raises(FinancePayoutAmbiguousError):
        await adapter.initiate_transfer(
            reference=attempt_ref, recipient_code="RCP_abc12345", amount_kobo=1000
        )

    adapter_404 = PaystackPayoutAdapter(
        PaystackAdapterConfig(
            api_base_url="http://paystack.local",
            expected_domain="test",
            expected_integration_id=None,
        ),
        "sk_test_123",
        transport=httpx.MockTransport(lambda _req: httpx.Response(404, json={"status": False})),
    )
    assert await adapter_404.verify_transfer(attempt_ref) is None
    with pytest.raises(FinancePayoutRejectedError):
        await adapter_404.verify_recipient("RCP_missing123")


def test_paystack_webhook_timestamped_and_legacy_modes_have_no_fallback() -> None:
    """Timestamped mode supports key rotation + ±300s window; no fallback between modes."""
    raw = json.dumps(
        {
            "event": "transfer.success",
            "data": {
                "id": 777,
                "reference": "fs_" + "a" * 32,
                "transfer_code": "TRF_111",
                "amount": 5000,
                "currency": "NGN",
                "domain": "test",
                "recipient": {"id": 99, "recipient_code": "RCP_999999"},
                "updated_at": "2026-05-01T12:00:00Z",
            },
        }
    ).encode("utf-8")
    now = 1_750_000_000
    k_old = "whsec_old_key"
    k_new = "whsec_new_key"
    sig_new = hmac.new(k_new.encode(), f"{now}.".encode() + raw, hashlib.sha512).hexdigest()
    header = f"t={now},v1=k1:{'0' * 128},v1=k2:{sig_new}"

    verified = verify_paystack_webhook_signature(
        raw_body=raw,
        headers={"Paystack-Signature": header},
        auth_mode="timestamped",
        signing_keys=(k_old, k_new),
        now_epoch=now + 120,
    )
    assert verified.actionable is True
    assert verified.normalized_status == "success"
    assert verified.reference == "fs_" + "a" * 32
    assert verified.provider_recipient_id == "99"

    # Expired timestamp (> 300s) fails closed
    with pytest.raises(PaystackWebhookAuthError, match="out_of_window"):
        verify_paystack_webhook_signature(
            raw_body=raw,
            headers={"Paystack-Signature": header},
            auth_mode="timestamped",
            signing_keys=(k_old, k_new),
            now_epoch=now + 301,
        )

    # Legacy signature is rejected when timestamped mode is selected (no fallback)
    legacy_sig = hmac.new(b"sk_test_legacy", raw, hashlib.sha512).hexdigest()
    with pytest.raises(PaystackWebhookAuthError):
        verify_paystack_webhook_signature(
            raw_body=raw,
            headers={"x-paystack-signature": legacy_sig},
            auth_mode="timestamped",
            signing_keys=(k_old, k_new),
            legacy_secret_key="sk_test_legacy",
            now_epoch=now,
        )

    # Non-ASCII Unicode digits in timestamp must fail closed as PaystackWebhookAuthError (401)
    for bad_ts in ("²", "١٧٥٠٠٠٠٠٠٠"):
        with pytest.raises(PaystackWebhookAuthError, match="malformed_timestamped_signature"):
            verify_paystack_webhook_signature(
                raw_body=raw,
                headers={"Paystack-Signature": f"t={bad_ts},v1=k2:{sig_new}"},
                auth_mode="timestamped",
                signing_keys=(k_old, k_new),
                now_epoch=now,
            )

    # Legacy mode accepts valid x-paystack-signature
    legacy_ok = verify_paystack_webhook_signature(
        raw_body=raw,
        headers={"x-paystack-signature": legacy_sig},
        auth_mode="legacy_hmac",
        legacy_secret_key="sk_test_legacy",
    )
    assert legacy_ok.auth_mode == "legacy_hmac"
    assert legacy_ok.normalized_status == "success"
