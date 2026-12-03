"""Health-check and bounded readiness routes for the Workstream API."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app.core.api_controls import ApiErrorResponse, error_response
from app.core.config import PRODUCTION_LIKE_ENVIRONMENTS
from app.db.schema import verify_schema_readiness
from app.db.session import get_session_factory
from app.schemas.health import HealthResponse, ReadinessResponse

READINESS_TIMEOUT_SECONDS = 3.0

router = APIRouter(tags=["health"])


@router.get("/health", response_model=HealthResponse)
async def health() -> HealthResponse:
    """Confirm this API process can respond; does not probe dependencies.

    Returns:
        Health response with an ``ok`` status.
    """
    return HealthResponse(status="ok")


@router.get(
    "/ready",
    response_model=ReadinessResponse,
    responses={
        503: {
            "model": ApiErrorResponse,
            "description": "Service unavailable.",
        }
    },
)
async def ready(request: Request) -> ReadinessResponse | JSONResponse:
    """Return bounded public readiness status without leaking internal details."""
    settings = request.app.state.settings
    if not settings.database_url:
        return error_response(
            request,
            status_code=503,
            code="service_unavailable",
            message="Service is not ready.",
            retryable=True,
        )
    if (
        settings.environment in PRODUCTION_LIKE_ENVIRONMENTS
        and not getattr(request.app.state, "auth_configuration_valid", False)
    ):
        return error_response(
            request,
            status_code=503,
            code="service_unavailable",
            message="Service is not ready.",
            retryable=True,
        )
    try:
        async with asyncio.timeout(READINESS_TIMEOUT_SECONDS):
            async with get_session_factory()() as session:
                connection = await session.connection()
                await verify_schema_readiness(connection)
    except Exception:
        return error_response(
            request,
            status_code=503,
            code="service_unavailable",
            message="Service is not ready.",
            retryable=True,
        )
    return ReadinessResponse(status="ready")
