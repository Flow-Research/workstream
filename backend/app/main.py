"""FastAPI application factory for Workstream."""

from __future__ import annotations

from html import escape
import logging
from contextlib import asynccontextmanager
from collections.abc import AsyncIterator
from typing import Any

from fastapi import FastAPI, Request
from fastapi.openapi.docs import get_swagger_ui_oauth2_redirect_html
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.api.router import api_router
from app.adapters.artifacts import (
    cleanup_stale_artifact_scratch,
    create_artifact_store_bootstrap,
    verify_artifact_provider_startup,
)
from app.adapters.observability import create_observability_export_adapter
from app.core.api_controls import (
    ApiErrorResponse,
    RequestContextMiddleware,
    StructuredHTTPException,
    error_response,
    install_api_control_openapi,
)
from app.core.api_validation import MAX_VIOLATIONS, validation_violations
from app.core.auth import build_auth_verifier, cache_auth_verifier, prepare_auth_verifier
from app.core.config import (
    PRODUCTION_LIKE_ENVIRONMENTS,
    Settings,
    decode_pagination_cursor_hmac_secret,
    get_settings,
)
from app.core.observability import ObservabilityMiddleware, ObservabilityRuntime
from app.db.schema import verify_schema_readiness
from app.db.session import get_session_factory
from app.interfaces.artifacts import ArtifactStoreBootstrap, ArtifactStoreNamespaceClaim


class _SecurityHeadersMiddleware:
    """Attach baseline HTTP security response headers to every API response."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path = scope.get("path", "")

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                raw_headers = list(message.get("headers", ()))
                present = {k.lower() for k, _ in raw_headers}
                defaults: list[tuple[bytes, bytes]] = [
                    (b"x-content-type-options", b"nosniff"),
                    (b"x-frame-options", b"DENY"),
                    (b"referrer-policy", b"no-referrer"),
                ]
                if path.startswith("/api/v1/"):
                    defaults.append((b"cache-control", b"no-store"))
                for name, value in defaults:
                    if name not in present:
                        raw_headers.append((name, value))
                message = {**message, "headers": raw_headers}
            await send(message)

        await self.app(scope, receive, send_with_headers)

ERROR_RESPONSE_HEADERS = {
    "X-Request-ID": {
        "required": True,
        "schema": {"type": "string", "format": "uuid"},
    },
    "X-Correlation-ID": {
        "required": True,
        "schema": {"type": "string", "format": "uuid"},
    },
}
DEFAULT_ERROR_RESPONSES = {
    status_code: {
        "model": ApiErrorResponse,
        "description": description,
        "headers": dict(ERROR_RESPONSE_HEADERS),
    }
    for status_code, description in {
        400: "Invalid request.",
        500: "Internal server error.",
    }.items()
}


def _registered_route_paths(routes: list[object]) -> frozenset[str]:
    """Collect immutable owner route templates without matching request paths."""
    paths: set[str] = set()
    visited: set[int] = set()

    def collect(candidates: list[object]) -> None:
        for route in candidates:
            path = getattr(route, "path", None)
            if isinstance(path, str):
                paths.add(path)
            original_router = getattr(route, "original_router", None)
            if original_router is None or id(original_router) in visited:
                continue
            visited.add(id(original_router))
            collect(list(original_router.routes))

    collect(routes)
    return frozenset(paths)


@asynccontextmanager
async def _application_lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Reject invalid production authentication configuration before serving."""
    settings: Settings = app.state.settings
    runtime: ObservabilityRuntime = app.state.observability_runtime
    runtime.start()
    try:
        if settings.pagination_cursor_hmac_secret is None:
            raise RuntimeError("pagination cursor HMAC secret is required")
        decode_pagination_cursor_hmac_secret(settings.pagination_cursor_hmac_secret)
        if (
            settings.environment in PRODUCTION_LIKE_ENVIRONMENTS
            and not app.state.auth_configuration_valid
        ):
            build_auth_verifier(settings)
        if settings.database_url:
            async with get_session_factory()() as session:
                connection = await session.connection()
                await verify_schema_readiness(connection)
        if settings.artifact_store_backend != "disabled":
            bootstrap = create_artifact_store_bootstrap(settings)
            try:
                claim = await _validate_artifact_storage_namespace_at_startup(
                    settings,
                    bootstrap,
                )
                await verify_artifact_provider_startup(settings)
                bootstrap.initialize_after_namespace_claim(claim)
                await cleanup_stale_artifact_scratch(settings)
            finally:
                bootstrap.close()
        if settings.finance_paystack_secret_key_file is not None:
            logging.getLogger(__name__).info(
                "finance.paystack.configured",
                extra={
                    "paystack_domain": settings.finance_paystack_expected_domain,
                    "paystack_integration_id": settings.finance_paystack_integration_id,
                    "webhook_auth_mode": settings.finance_paystack_webhook_auth_mode,
                },
            )
        yield
    finally:
        runtime.shutdown()


async def _validate_artifact_storage_namespace_at_startup(
    settings: Settings,
    bootstrap: ArtifactStoreBootstrap,
) -> ArtifactStoreNamespaceClaim:
    """Call the artifact owner's exact startup namespace fence."""
    try:
        from app.modules.artifacts.service import (
            validate_artifact_storage_namespace_at_startup,
        )
    except ImportError as exc:
        raise RuntimeError("artifact namespace startup validation is unavailable") from exc

    return await validate_artifact_storage_namespace_at_startup(
        bootstrap,
        settings,
        get_session_factory(),
    )


async def request_validation_exception_handler(
    request: Request,
    exc: RequestValidationError,
) -> JSONResponse:
    """Explain invalid declared input without reflecting values or exception text."""
    errors = exc.errors()
    return error_response(
        request,
        status_code=422,
        code="invalid_request",
        message="Correct the indicated request fields and try again.",
        violations=validation_violations(errors, request=request),
        violations_truncated=len(errors) > MAX_VIOLATIONS,
    )


def _generic_http_error(status_code: int) -> tuple[str, str, bool]:
    """Return the canonical fallback classification for an HTTP status."""
    return {
        400: ("invalid_request", "Invalid request", False),
        401: ("invalid_token", "Invalid bearer token", False),
        403: ("permission_not_granted", "Permission not granted", False),
        404: ("resource_not_found", "Resource not found", False),
        405: ("method_not_allowed", "Method not allowed", False),
        409: ("conflict", "Request conflict", False),
        412: ("precondition_failed", "Precondition failed", False),
        413: ("payload_too_large", "Request payload exceeds the permitted limit", False),
        415: ("unsupported_media_type", "Unsupported media type", False),
        422: ("invalid_request", "Invalid request", False),
        429: ("rate_limit_exceeded", "Rate limit exceeded", True),
        503: ("service_unavailable", "Service unavailable", True),
    }.get(status_code, ("http_error", "Request failed", False))


async def http_exception_handler(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    """Return the canonical error; arbitrary HTTP exception detail stays private."""
    if isinstance(exc, StructuredHTTPException):
        code, message, retryable = exc.error_code, exc.error_message, exc.retryable
    else:
        code, message, retryable = _generic_http_error(exc.status_code)
    return error_response(
        request,
        status_code=exc.status_code,
        code=code,
        message=message,
        retryable=retryable,
        details=exc.error_details if isinstance(exc, StructuredHTTPException) else None,
        violations=exc.violations if isinstance(exc, StructuredHTTPException) else (),
        violations_truncated=exc.violations_truncated
        if isinstance(exc, StructuredHTTPException)
        else False,
        headers=exc.headers,
    )


def _default_security_headers(path: str) -> dict[str, str]:
    """Return baseline HTTP security headers for API responses."""
    headers = {
        "X-Content-Type-Options": "nosniff",
        "X-Frame-Options": "DENY",
        "Referrer-Policy": "no-referrer",
    }
    if path.startswith("/api/v1/"):
        headers["Cache-Control"] = "no-store"
    return headers


async def unhandled_exception_handler(request: Request, _exc: Exception) -> JSONResponse:
    """Return a constant private response for an unhandled application error."""
    return error_response(
        request,
        status_code=500,
        code="internal_error",
        message="Internal server error",
        headers=_default_security_headers(request.url.path),
    )


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create and configure the Workstream FastAPI application.

    Args:
        settings: Optional settings override for tests or embedded use.

    Returns:
        Configured FastAPI application.
    """
    settings = settings or get_settings()
    app = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        debug=settings.debug,
        docs_url=None,
        lifespan=_application_lifespan,
        responses=DEFAULT_ERROR_RESPONSES,
    )
    @app.get("/docs", include_in_schema=False, response_class=HTMLResponse)
    async def swagger_docs() -> HTMLResponse:
        """Serve bearer and browser OAuth documentation with integrity-checked assets."""
        oauth = browser_oauth_enabled
        oauth_init = "ui.initOAuth({clientId: \"workstream-swagger\", usePkceWithAuthorizationCodeGrant: true, scopes: \"openid workstream:access workstream-api-audience\"});" if oauth else ""
        # Fixed release and SRI: a changed CDN response must not execute with tokens.
        return HTMLResponse("""<!DOCTYPE html>
<html><head><title>""" + escape(app.title) + """ - Swagger UI</title>
<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/swagger-ui-dist@5.32.0/swagger-ui.css"
 integrity="sha384-3nuX7df3EaAoiqLBeyS1Ola0Gpg9ryJKVtarubwfnA1cOH8AWHUdbPSIvEqPZ9VH" crossorigin="anonymous">
</head><body><div id="swagger-ui"></div>
<script src="https://cdn.jsdelivr.net/npm/swagger-ui-dist@5.32.0/swagger-ui-bundle.js"
 integrity="sha384-7xcoc6ZKDFF7Ek627QTC3Bg/K+5Y36NJ8MWAE43D2m6+3Sh9XO3tdsfHhrS8gNIQ" crossorigin="anonymous"></script>
<script>const ui = SwaggerUIBundle({url: '/openapi.json', dom_id: '#swagger-ui',
 deepLinking: true, showExtensions: true, showCommonExtensions: true,
 presets: [SwaggerUIBundle.presets.apis, SwaggerUIBundle.SwaggerUIStandalonePreset],
 layout: 'BaseLayout', persistAuthorization: false, oauth2RedirectUrl: window.location.origin + '/docs/oauth2-redirect'});""" + oauth_init + """</script></body></html>""", headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})

    @app.get("/docs/oauth2-redirect", include_in_schema=False, response_class=HTMLResponse)
    async def swagger_oauth_callback() -> HTMLResponse:
        response = get_swagger_ui_oauth2_redirect_html()
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response

    app.state.settings = settings
    app.state.auth_verifier, app.state.auth_configuration_valid = prepare_auth_verifier(settings)
    cache_auth_verifier(settings, app.state.auth_verifier)
    app.add_exception_handler(
        RequestValidationError,
        request_validation_exception_handler,
    )
    app.add_exception_handler(StarletteHTTPException, http_exception_handler)
    app.add_exception_handler(Exception, unhandled_exception_handler)
    app.include_router(api_router)
    install_api_control_openapi(app)
    browser_oauth_enabled = bool(
        settings.auth_provider == "flow"
        and app.state.auth_configuration_valid
        and settings.token_issuer
        and not settings.flow_auth_local_hmac_secret
    )
    if browser_oauth_enabled:
        assert settings.token_issuer is not None
        oauth_issuer = settings.token_issuer.rstrip("/")
        original_openapi = app.openapi

        def browser_oauth_openapi() -> dict[str, Any]:
            schema = original_openapi()
            schemes = schema.setdefault("components", {}).setdefault("securitySchemes", {})
            schemes["FlowIdentity"] = {
                "type": "oauth2",
                "flows": {"authorizationCode": {
                    "authorizationUrl": oauth_issuer + "/protocol/openid-connect/auth",
                    "tokenUrl": oauth_issuer + "/protocol/openid-connect/token",
                    "scopes": {"openid": "Sign in", "workstream:access": "Access Workstream under your assigned permissions", "workstream-api-audience": "Workstream API credential"},
                }},
            }
            for path_item in schema.get("paths", {}).values():
                for operation in path_item.values():
                    if not isinstance(operation, dict):
                        continue
                    security = operation.get("security", [])
                    if {"HTTPBearer": []} in security and not any("FlowIdentity" in item for item in security):
                        security.append({"FlowIdentity": ["openid", "workstream:access", "workstream-api-audience"]})
            return schema

        app.openapi = browser_oauth_openapi
    route_templates = _registered_route_paths(list(app.routes))
    runtime = ObservabilityRuntime(
        settings,
        service_name="workstream-api",
        route_templates=route_templates,
        export_adapter=create_observability_export_adapter(settings, service_name="workstream-api"),
    )
    app.state.observability_runtime = runtime
    app.add_middleware(RequestContextMiddleware)
    app.add_middleware(ObservabilityMiddleware, runtime=runtime)
    app.add_middleware(_SecurityHeadersMiddleware)
    return app


app = create_app()
