"""FastAPI dependencies and error mapping for Finance HTTP routes."""

from __future__ import annotations

from dataclasses import dataclass
import json
from uuid import UUID

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.compensation import fulfillment_source_currentness_port
from app.adapters.finance import (
    DestinationCryptoError,
    FinanceError,
    decode_aes256_key,
    finance_payout_adapter_factory,
)
from app.api.deps.api_controls import (
    enforce_admin_mutation_rate_limit,
    enforce_authorization_read_rate_limit,
)
from app.api.deps.auth import get_auth_verification_result
from app.api.deps.authorization import (
    find_active_finance_authority_grant_id,
    get_authorization_actor,
    has_any_active_finance_authority_grant,
)
from app.api.deps.rate_controls import get_rate_control_service
from app.core.api_controls import StructuredHTTPException
from app.core.config import Settings
from app.db.session import get_db_session
from app.adapters.submission_feedback_email import submission_feedback_email_factory
from app.interfaces.finance_payout import PAYSTACK_PROVIDER, FinancePayoutAdapter
from app.interfaces.fulfillment_currentness import FulfillmentSourceCurrentnessPort
from app.interfaces.submission_feedback_email import (
    RESEND_PROVIDER,
    SubmissionFeedbackEmailAdapter,
)
from app.modules.actors.api.service_identities import ServiceIdentity
from app.schemas.auth import AuthVerificationResult


@dataclass(frozen=True, slots=True)
class FinanceCallerPrincipal:
    """Dependency-free authenticated caller identity for Finance routes."""

    actor_id: UUID
    identity_link_id: UUID
    kind: str
    service_identity: str | None
    grant_id: UUID | None = None
    display_name: str | None = None
    email: str | None = None


def finance_http_error(exc: FinanceError) -> StructuredHTTPException:
    """Translate a closed Finance domain error into the canonical API error envelope."""
    return StructuredHTTPException(
        status_code=exc.status_code,
        detail=exc.message,
        error_code=exc.code.lower(),
        error_message=exc.message,
        retryable=exc.status_code >= 500,
    )


def get_finance_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_fulfillment_currentness_port(
    session: AsyncSession = Depends(get_db_session),
) -> FulfillmentSourceCurrentnessPort:
    return fulfillment_source_currentness_port(session)


def get_finance_source_instance_id(request: Request) -> UUID:
    settings: Settings = request.app.state.settings
    if settings.source_instance_id is None:
        raise StructuredHTTPException(
            status_code=503,
            detail="Finance source instance is not configured.",
            error_code="service_unavailable",
            error_message="Finance source instance is not configured.",
            retryable=True,
        )
    return settings.source_instance_id


def get_finance_encryption_key(request: Request) -> tuple[str, bytes]:
    settings: Settings = request.app.state.settings
    key_file = settings.finance_encryption_key_file
    if key_file is None or not key_file.is_file():
        raise StructuredHTTPException(
            status_code=503,
            detail="Finance encryption key is not configured.",
            error_code="service_unavailable",
            error_message="Finance encryption key is not configured.",
            retryable=True,
        )
    try:
        key_bytes = decode_aes256_key(key_file.read_text(encoding="utf-8"))
    except (OSError, DestinationCryptoError):
        raise StructuredHTTPException(
            status_code=503,
            detail="Finance encryption key is invalid.",
            error_code="service_unavailable",
            error_message="Finance encryption key is invalid.",
            retryable=True,
        ) from None
    return settings.finance_encryption_key_id, key_bytes


def get_finance_payout_adapter(request: Request) -> FinancePayoutAdapter:
    settings: Settings = request.app.state.settings
    transport = getattr(request.app.state, "finance_payout_transport", None)
    try:
        return finance_payout_adapter_factory(settings, transport=transport).create(PAYSTACK_PROVIDER)
    except Exception:
        raise StructuredHTTPException(
            status_code=503,
            detail="Finance payout provider is not configured.",
            error_code="service_unavailable",
            error_message="Finance payout provider is not configured.",
            retryable=True,
        ) from None


def get_optional_finance_email_adapter(
    request: Request,
) -> SubmissionFeedbackEmailAdapter | None:
    """Return the configured Resend email adapter when available, else None."""
    override = getattr(request.app.state, "finance_email_adapter", None)
    if override is not None:
        return override
    settings: Settings = request.app.state.settings
    if settings.resend_api_key_file is None:
        return None
    try:
        return submission_feedback_email_factory(settings).create(RESEND_PROVIDER)
    except Exception:
        return None


def get_paystack_webhook_secrets(request: Request) -> tuple[str, tuple[str, ...], str | None]:
    """Load exact secrets for the configured Paystack webhook authentication mode."""
    settings: Settings = request.app.state.settings
    mode = settings.finance_paystack_webhook_auth_mode
    if mode == "timestamped":
        path = settings.finance_paystack_signing_keys_file
        if path is None or not path.is_file():
            raise StructuredHTTPException(
                status_code=503,
                detail="Webhook signing keys unavailable.",
                error_code="service_unavailable",
                error_message="Webhook signing keys unavailable.",
                retryable=True,
            )
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(raw, list) or not (1 <= len(raw) <= 2) or not all(isinstance(k, str) and k for k in raw):
                raise ValueError("invalid signing keys")
            return mode, tuple(raw), None
        except Exception:
            raise StructuredHTTPException(
                status_code=503,
                detail="Webhook signing keys unavailable.",
                error_code="service_unavailable",
                error_message="Webhook signing keys unavailable.",
                retryable=True,
            ) from None
    secret_path = settings.finance_paystack_secret_key_file
    if secret_path is None or not secret_path.is_file():
        raise StructuredHTTPException(
            status_code=503,
            detail="Webhook secret unavailable.",
            error_code="service_unavailable",
            error_message="Webhook secret unavailable.",
            retryable=True,
        )
    try:
        secret = secret_path.read_text(encoding="utf-8").strip()
    except OSError:
        raise StructuredHTTPException(
            status_code=503,
            detail="Webhook secret unavailable.",
            error_code="service_unavailable",
            error_message="Webhook secret unavailable.",
            retryable=True,
        ) from None
    return mode, (), secret or None


def _principal_from_identity(identity, *, grant_id: UUID | None = None) -> FinanceCallerPrincipal:
    raw_kind = getattr(identity, "actor_kind", None)
    if raw_kind is None:
        raw_kind = getattr(identity, "kind", "")
    kind_val = raw_kind.value if hasattr(raw_kind, "value") else str(raw_kind)
    svc_val = (
        identity.service_identity.value
        if hasattr(identity.service_identity, "value")
        else identity.service_identity
    )
    return FinanceCallerPrincipal(
        actor_id=UUID(str(identity.actor_profile_id)),
        identity_link_id=UUID(str(identity.identity_link_id)),
        kind=kind_val,
        service_identity=svc_val,
        grant_id=grant_id,
    )


def _status_value(raw: object) -> str:
    return raw.value if hasattr(raw, "value") else str(raw)


def _principal_from_resolved(resolved, *, grant_id: UUID | None = None) -> tuple[FinanceCallerPrincipal, str, str]:
    """Read ORM fields before rollback so expired attributes never trigger MissingGreenlet."""
    raw_kind = getattr(resolved.profile, "actor_kind", "")
    kind_val = raw_kind.value if hasattr(raw_kind, "value") else str(raw_kind)
    raw_svc = getattr(resolved.profile, "service_identity", None)
    svc_val = raw_svc.value if hasattr(raw_svc, "value") else raw_svc
    profile_status = _status_value(getattr(resolved.profile, "status", ""))
    link_status = _status_value(getattr(resolved.identity_link, "status", ""))
    principal = FinanceCallerPrincipal(
        actor_id=UUID(str(resolved.profile.id)),
        identity_link_id=UUID(str(resolved.identity_link.id)),
        kind=kind_val,
        service_identity=svc_val,
        grant_id=grant_id,
        display_name=getattr(resolved.profile, "display_name", None),
        email=getattr(resolved.profile, "contact_email", None)
        or getattr(resolved.profile, "email", None),
    )
    return principal, profile_status, link_status


async def _enforce_finance_rate_limit(
    request: Request,
    result: AuthVerificationResult | None,
    rate_control: object | None,
) -> None:
    if request is None or result is None or rate_control is None:
        return
    if request.method.upper() not in {"GET", "HEAD", "OPTIONS"}:
        await enforce_admin_mutation_rate_limit(
            request=request, result=result, service=rate_control,
        )
    else:
        await enforce_authorization_read_rate_limit(
            request=request, result=result, service=rate_control,
        )


async def require_human_contributor(
    request: Request,
    result: AuthVerificationResult = Depends(get_auth_verification_result),
    rate_control: object = Depends(get_rate_control_service),
    resolved=Depends(get_authorization_actor),
    session: AsyncSession = Depends(get_db_session),
) -> FinanceCallerPrincipal:
    """Require an active human actor profile and active identity link, and enforce rate limits."""
    principal, profile_status, link_status = _principal_from_resolved(resolved)
    await session.rollback()
    await _enforce_finance_rate_limit(request, result, rate_control)
    if principal.kind != "human" or profile_status != "active" or link_status != "active":
        raise StructuredHTTPException(
            status_code=403,
            detail="Active human contributor account required.",
            error_code="permission_denied",
            error_message="Active human contributor account required.",
        )
    return principal


async def require_compensation_executor(
    resolved=Depends(get_authorization_actor),
    session: AsyncSession = Depends(get_db_session),
) -> FinanceCallerPrincipal:
    """Require the exact active Workstream compensation-fulfillment executor service identity."""
    principal, profile_status, link_status = _principal_from_resolved(resolved)
    await session.rollback()
    if (
        principal.kind != "service"
        or principal.service_identity != ServiceIdentity.COMPENSATION_FULFILLMENT_EXECUTOR.value
        or profile_status != "active"
        or link_status != "active"
    ):
        raise StructuredHTTPException(
            status_code=403,
            detail="Active compensation fulfillment executor identity required.",
            error_code="permission_denied",
            error_message="Active compensation fulfillment executor identity required.",
        )
    return principal


async def require_finance_human_identity(
    request: Request,
    result: AuthVerificationResult = Depends(get_auth_verification_result),
    rate_control: object = Depends(get_rate_control_service),
    resolved=Depends(get_authorization_actor),
    session: AsyncSession = Depends(get_db_session),
) -> FinanceCallerPrincipal:
    """Authenticate an active human caller and enforce rate limits before resource-scoped grant checks."""
    principal, profile_status, link_status = _principal_from_resolved(resolved)
    await session.rollback()
    await _enforce_finance_rate_limit(request, result, rate_control)
    if principal.kind != "human" or profile_status != "active" or link_status != "active":
        raise StructuredHTTPException(
            status_code=403,
            detail="Active finance authority human identity required.",
            error_code="permission_denied",
            error_message="Active finance authority human identity required.",
        )
    has_any = await has_any_active_finance_authority_grant(
        session,
        principal.actor_id,
        identity_link_id=principal.identity_link_id,
    )
    await session.rollback()
    if not has_any:
        raise StructuredHTTPException(
            status_code=403,
            detail="Finance authority grant required.",
            error_code="permission_denied",
            error_message="Finance authority grant required.",
        )
    return principal


async def authorize_finance_project_access(
    session: AsyncSession,
    actor: FinanceCallerPrincipal,
    project_id: UUID | None,
    *,
    conceal_as_not_found: tuple[str, str] | None = None,
) -> UUID:
    """Verify an active system or matching-project finance_authority grant for the presented identity link."""
    grant_id = await find_active_finance_authority_grant_id(
        session,
        actor.actor_id,
        project_id=project_id,
        identity_link_id=actor.identity_link_id,
    )
    if grant_id is None:
        if conceal_as_not_found is not None:
            error_code, error_message = conceal_as_not_found
            raise StructuredHTTPException(
                status_code=404,
                detail=error_message,
                error_code=error_code,
                error_message=error_message,
            )
        raise StructuredHTTPException(
            status_code=403,
            detail="Finance authority grant required.",
            error_code="permission_denied",
            error_message="Finance authority grant required.",
        )
    return grant_id


async def require_system_finance_authority_human(
    actor: FinanceCallerPrincipal = Depends(require_finance_human_identity),
    session: AsyncSession = Depends(get_db_session),
) -> FinanceCallerPrincipal:
    """Require an active human actor holding a system-scoped finance_authority grant."""
    grant_id = await authorize_finance_project_access(session, actor, project_id=None)
    await session.rollback()
    return FinanceCallerPrincipal(
        actor_id=actor.actor_id,
        identity_link_id=actor.identity_link_id,
        kind=actor.kind,
        service_identity=actor.service_identity,
        grant_id=grant_id,
        display_name=actor.display_name,
        email=actor.email,
    )


async def require_finance_authority_human(
    request: Request,
    actor: FinanceCallerPrincipal = Depends(require_finance_human_identity),
    session: AsyncSession = Depends(get_db_session),
) -> FinanceCallerPrincipal:
    """Require a system or path-matched project finance_authority grant (never trusts query params)."""
    raw_project_id = request.path_params.get("project_id")
    scoped_project_id: UUID | None = None
    if raw_project_id:
        try:
            scoped_project_id = UUID(str(raw_project_id))
        except ValueError:
            scoped_project_id = None
    grant_id = await authorize_finance_project_access(session, actor, project_id=scoped_project_id)
    await session.rollback()
    return FinanceCallerPrincipal(
        actor_id=actor.actor_id,
        identity_link_id=actor.identity_link_id,
        kind=actor.kind,
        service_identity=actor.service_identity,
        grant_id=grant_id,
        display_name=actor.display_name,
        email=actor.email,
    )
