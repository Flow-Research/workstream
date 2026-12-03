"""FastAPI rate-control dependencies for protected API operations."""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, Request

from app.api.deps.auth import get_auth_verification_result
from app.api.deps.rate_controls import enforce_rate_control, get_rate_control_service
from app.modules.api_controls.service import (
    ADMIN_MUTATION_SCOPE,
    AUTHORIZATION_READ_SCOPE,
    FIRST_ACCESS_SCOPE,
    SUBMISSION_UPLOAD_AUTHORIZATION_SCOPE,
    RateControlService,
)
from app.schemas.auth import AuthVerificationResult


async def enforce_first_access_rate_limit(
    request: Request,
    result: Annotated[AuthVerificationResult, Depends(get_auth_verification_result)],
    service: Annotated[RateControlService, Depends(get_rate_control_service)],
) -> None:
    """Consume the future first-access mutation allowance."""
    settings = request.app.state.settings
    await enforce_rate_control(
        request=request,
        result=result,
        service=service,
        control_scope=FIRST_ACCESS_SCOPE,
        limit=settings.api_first_access_rate_limit,
        window_seconds=settings.api_first_access_rate_window_seconds,
    )


async def enforce_admin_mutation_rate_limit(
    request: Request,
    result: Annotated[AuthVerificationResult, Depends(get_auth_verification_result)],
    service: Annotated[RateControlService, Depends(get_rate_control_service)],
) -> None:
    """Consume one protected administrative-mutation allowance."""
    settings = request.app.state.settings
    await enforce_rate_control(
        request=request,
        result=result,
        service=service,
        control_scope=ADMIN_MUTATION_SCOPE,
        limit=settings.api_admin_mutation_rate_limit,
        window_seconds=settings.api_admin_mutation_rate_window_seconds,
    )


async def enforce_authorization_read_rate_limit(
    request: Request,
    result: Annotated[AuthVerificationResult, Depends(get_auth_verification_result)],
    service: Annotated[RateControlService, Depends(get_rate_control_service)],
) -> None:
    """Consume one sensitive authorization-read allowance."""
    settings = request.app.state.settings
    await enforce_rate_control(
        request=request,
        result=result,
        service=service,
        control_scope=AUTHORIZATION_READ_SCOPE,
        limit=settings.api_authorization_read_rate_limit,
        window_seconds=settings.api_authorization_read_rate_window_seconds,
    )


async def enforce_submission_upload_authorization_rate_limit(
    request: Request,
    result: Annotated[AuthVerificationResult, Depends(get_auth_verification_result)],
    service: Annotated[RateControlService, Depends(get_rate_control_service)],
) -> None:
    """Consume one subject-scoped submission upload authorization allowance."""
    settings = request.app.state.settings
    await enforce_rate_control(
        request=request,
        result=result,
        service=service,
        control_scope=SUBMISSION_UPLOAD_AUTHORIZATION_SCOPE,
        limit=settings.api_submission_upload_authorization_rate_limit,
        window_seconds=settings.api_submission_upload_authorization_rate_window_seconds,
    )


async def enforce_read_only_api_rate_limit(
    request: Request,
    result: Annotated[AuthVerificationResult, Depends(get_auth_verification_result)],
    service: Annotated[RateControlService, Depends(get_rate_control_service)],
) -> None:
    """Apply canonical read rate limits to GET/HEAD/OPTIONS requests on mixed routers."""
    if request.method.upper() in {"GET", "HEAD", "OPTIONS"}:
        await enforce_authorization_read_rate_limit(
            request=request,
            result=result,
            service=service,
        )


async def enforce_authenticated_api_rate_limit(
    request: Request,
    result: Annotated[AuthVerificationResult, Depends(get_auth_verification_result)],
    service: Annotated[RateControlService, Depends(get_rate_control_service)],
) -> None:
    """Apply canonical read or mutation rate limits to any Flow-authenticated route."""
    if request.method.upper() in {"GET", "HEAD", "OPTIONS"}:
        await enforce_authorization_read_rate_limit(
            request=request,
            result=result,
            service=service,
        )
    else:
        await enforce_admin_mutation_rate_limit(
            request=request,
            result=result,
            service=service,
        )
