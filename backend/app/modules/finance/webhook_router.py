"""Authenticated Paystack webhook ingestion route (/api/v1/finance/webhooks/paystack, §13.3)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.finance import (
    MAX_WEBHOOK_BODY_BYTES,
    PaystackWebhookAuthError,
    PaystackWebhookPayloadError,
    verify_paystack_webhook_signature,
)
from app.api.deps.finance import get_finance_settings, get_paystack_webhook_secrets
from app.core.api_controls import ApiErrorResponse, error_response
from app.core.config import Settings
from app.db.session import get_db_session
from app.modules.finance.execution_service import FinanceExecutionService

router = APIRouter(
    prefix="/finance/webhooks",
    tags=["finance-webhooks"],
    responses={code: {"model": ApiErrorResponse} for code in (400, 401, 413, 503)},
)


async def _read_bounded_webhook_body(request: Request) -> bytes | None:
    """Read raw webhook bytes incrementally, aborting immediately above MAX_WEBHOOK_BODY_BYTES."""
    raw_content_length = request.headers.get("content-length")
    if raw_content_length is not None:
        try:
            declared = int(raw_content_length.strip())
        except ValueError:
            declared = -1
        if declared > MAX_WEBHOOK_BODY_BYTES:
            return None
    buf = bytearray()
    async for chunk in request.stream():
        if not chunk:
            continue
        if len(buf) + len(chunk) > MAX_WEBHOOK_BODY_BYTES:
            return None
        buf.extend(chunk)
    return bytes(buf)


@router.post("/paystack")
async def paystack_webhook(
    request: Request,
    settings: Annotated[Settings, Depends(get_finance_settings)],
    secrets: Annotated[tuple[str, tuple[str, ...], str | None], Depends(get_paystack_webhook_secrets)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> JSONResponse:
    """Verify Paystack HMAC-SHA512 signature over raw bytes and persist normalized inbox (§13.3)."""
    raw_body = await _read_bounded_webhook_body(request)
    if raw_body is None:
        return error_response(
            request,
            status_code=413,
            code="webhook_payload_too_large",
            message="Webhook payload exceeds maximum permitted size.",
        )
    auth_mode, signing_keys, legacy_secret = secrets
    try:
        verified = verify_paystack_webhook_signature(
            raw_body=raw_body,
            headers=dict(request.headers),
            auth_mode=auth_mode,  # type: ignore[arg-type]
            signing_keys=signing_keys,
            legacy_secret_key=legacy_secret,
        )
    except PaystackWebhookAuthError:
        return error_response(
            request,
            status_code=401,
            code="webhook_authentication_failed",
            message="Webhook signature verification failed.",
        )
    except PaystackWebhookPayloadError:
        return error_response(
            request,
            status_code=400,
            code="invalid_webhook_payload",
            message="Webhook payload is malformed.",
        )

    if not verified.actionable:
        return JSONResponse(status_code=200, content={"status": "ignored"})

    normalized_body = {
        "auth_mode": verified.auth_mode,
        "event_type": verified.event_type,
        "reference": verified.reference,
        "provider_transfer_code": verified.provider_transfer_code,
        "provider_transfer_id": verified.provider_transfer_id,
        "normalized_status": verified.normalized_status,
        "amount_kobo": verified.amount_kobo,
        "currency": verified.currency,
        "recipient_code": verified.recipient_code,
        "provider_recipient_id": verified.provider_recipient_id,
        "domain": verified.domain,
        "provider_integration_id": verified.provider_integration_id,
        "provider_event_timestamp": verified.provider_event_timestamp,
    }
    try:
        async with session.begin():
            exe = FinanceExecutionService(
                session,
                min_transfer_kobo=settings.finance_paystack_min_transfer_kobo,
                max_transfer_kobo=settings.finance_paystack_max_transfer_kobo,
                provider_account_key=f"paystack:{settings.finance_paystack_expected_domain}",
            )
            inbox, matched, is_new = await exe.admit_provider_webhook_event(
                provider_event_key=verified.provider_event_key,
                event_type=verified.event_type,
                reference=verified.reference,
                normalized_body=normalized_body,
            )
    except SQLAlchemyError:
        return error_response(
            request,
            status_code=503,
            code="service_unavailable",
            message="Unable to persist webhook event.",
            retryable=True,
        )
    return JSONResponse(
        status_code=200,
        content={
            "status": "admitted" if is_new else "duplicate",
            "inbox_id": str(inbox.id),
            "matched": matched is not None,
        },
    )
