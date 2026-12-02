"""Composition root for the Finance payout capability (ADR 0014)."""

from __future__ import annotations

import httpx
from workstream_external_services import (
    ExternalServiceAdapterFactory,
    ExternalServiceAdapterIdentity,
    ExternalServiceConfigurationError,
)

from app.adapters.finance.paystack import (
    MAX_WEBHOOK_BODY_BYTES,
    PAYSTACK_PRODUCTION_ORIGIN,
    PaystackAdapterConfig,
    PaystackPayoutAdapter,
    PaystackWebhookAuthError,
    PaystackWebhookPayloadError,
    verify_paystack_webhook_signature,
)
from app.core.config import PRODUCTION_LIKE_ENVIRONMENTS, Settings
from app.interfaces.finance_payout import (
    FINANCE_PAYOUT_CAPABILITY_KEY,
    PAYSTACK_PROVIDER,
    FinancePayoutAdapter,
)
from app.modules.finance.crypto import DestinationCryptoError, decode_aes256_key
from app.modules.finance.errors import FinanceError


def _load_secret_file(path) -> str:
    """Handle load secret file for Finance."""
    if path is None or not path.is_file():
        raise ExternalServiceConfigurationError(
            ExternalServiceAdapterIdentity(FINANCE_PAYOUT_CAPABILITY_KEY, PAYSTACK_PROVIDER)
        )
    content = path.read_text(encoding="utf-8").strip()
    if not content:
        raise ExternalServiceConfigurationError(
            ExternalServiceAdapterIdentity(FINANCE_PAYOUT_CAPABILITY_KEY, PAYSTACK_PROVIDER)
        )
    return content


def _paystack_adapter(
    settings: Settings,
    transport: httpx.AsyncBaseTransport | None,
) -> PaystackPayoutAdapter:
    """Handle paystack adapter for Finance."""
    secret_key = _load_secret_file(settings.finance_paystack_secret_key_file)
    base_url = settings.finance_paystack_api_base_url
    if (
        settings.environment in PRODUCTION_LIKE_ENVIRONMENTS
        and base_url.rstrip("/") != PAYSTACK_PRODUCTION_ORIGIN
    ):
        raise ExternalServiceConfigurationError(
            ExternalServiceAdapterIdentity(FINANCE_PAYOUT_CAPABILITY_KEY, PAYSTACK_PROVIDER)
        )
    return PaystackPayoutAdapter(
        PaystackAdapterConfig(
            api_base_url=base_url,
            expected_domain=settings.finance_paystack_expected_domain,
            expected_integration_id=settings.finance_paystack_integration_id,
            request_timeout_seconds=settings.finance_paystack_request_timeout_seconds,
        ),
        secret_key,
        transport=transport,
    )


def finance_payout_adapter_factory(
    settings: Settings,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> ExternalServiceAdapterFactory[FinancePayoutAdapter]:
    """Register exact Finance payout providers under ADR 0014."""
    factory = ExternalServiceAdapterFactory[FinancePayoutAdapter](FINANCE_PAYOUT_CAPABILITY_KEY)
    factory.register(PAYSTACK_PROVIDER, lambda: _paystack_adapter(settings, transport))
    return factory


def create_finance_router():
    """Return the composed Finance API router without circular adapter imports."""
    from app.modules.finance.router import router

    return router


__all__ = [
    "DestinationCryptoError",
    "FinanceError",
    "MAX_WEBHOOK_BODY_BYTES",
    "PaystackWebhookAuthError",
    "PaystackWebhookPayloadError",
    "create_finance_router",
    "decode_aes256_key",
    "finance_payout_adapter_factory",
    "verify_paystack_webhook_signature",
]
