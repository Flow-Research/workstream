"""Health-check and bounded readiness routes for the Workstream API."""

from __future__ import annotations

import asyncio
import time

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app.core.api_controls import ApiErrorResponse, error_response
from app.core.config import PRODUCTION_LIKE_ENVIRONMENTS
from app.db.schema import verify_schema_readiness
from app.db.session import get_session_factory
from app.schemas.health import HealthResponse, ReadinessResponse

READINESS_TIMEOUT_SECONDS = 3.0
READINESS_CACHE_TTL_SECONDS = 2.0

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
    now = time.monotonic()
    use_cache = settings.environment != "test"
    cached_at = getattr(request.app.state, "_ready_ok_monotonic", None)
    cached_key = getattr(request.app.state, "_ready_ok_cache_key", None)
    cache_key = (settings.database_url, id(verify_schema_readiness))
    if (
        use_cache
        and cached_at is not None
        and cached_key == cache_key
        and (now - cached_at) < READINESS_CACHE_TTL_SECONDS
    ):
        return ReadinessResponse(status="ready")
    ready_lock: asyncio.Lock | None = getattr(request.app.state, "_ready_lock", None)
    if ready_lock is None:
        ready_lock = asyncio.Lock()
        request.app.state._ready_lock = ready_lock
    try:
        async with asyncio.timeout(READINESS_TIMEOUT_SECONDS):
            async with ready_lock:
                now = time.monotonic()
                cached_at = getattr(request.app.state, "_ready_ok_monotonic", None)
                cached_key = getattr(request.app.state, "_ready_ok_cache_key", None)
                if (
                    use_cache
                    and cached_at is not None
                    and cached_key == cache_key
                    and (now - cached_at) < READINESS_CACHE_TTL_SECONDS
                ):
                    return ReadinessResponse(status="ready")
                async with get_session_factory()() as session:
                    connection = await session.connection()
                    await verify_schema_readiness(connection)
                if use_cache:
                    request.app.state._ready_ok_monotonic = time.monotonic()
                    request.app.state._ready_ok_cache_key = cache_key
    except Exception:
        request.app.state._ready_ok_monotonic = None
        return error_response(
            request,
            status_code=503,
            code="service_unavailable",
            message="Service is not ready.",
            retryable=True,
        )
    return ReadinessResponse(status="ready")
