"""Request context and stable API error primitives."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import logging
from typing import Annotated, Any
from uuid import UUID, uuid4

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from app.core.api_validation import ApiViolation, MAX_VIOLATIONS
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.diagnostic_logging import (
    bind_diagnostic_context,
    canonical_uuid_text,
    reset_diagnostic_context,
)

REQUEST_ID_HEADER = b"x-request-id"
CORRELATION_ID_HEADER = b"x-correlation-id"
REQUEST_ID_STATE_KEY = "request_id"
CORRELATION_ID_STATE_KEY = "correlation_id"
LOGGER = logging.getLogger(__name__)


class ApiError(BaseModel):
    """Canonical machine-readable API error."""

    model_config = ConfigDict(extra="forbid")

    code: str
    message: str
    details: dict[str, Any]
    correlation_id: str
    retryable: bool
    violations: tuple[ApiViolation, ...] = Field(max_length=MAX_VIOLATIONS)
    violations_truncated: bool


class ApiErrorResponse(BaseModel):
    """One canonical error envelope."""

    model_config = ConfigDict(extra="forbid")

    error: ApiError


class StructuredHTTPException(HTTPException):
    """HTTP exception carrying an explicit canonical error classification."""

    def __init__(
        self,
        *,
        status_code: int,
        detail: Any,
        error_code: str,
        error_message: str,
        error_details: dict[str, Any] | None = None,
        retryable: bool = False,
        violations: tuple[ApiViolation, ...] = (),
        violations_truncated: bool = False,
        headers: Mapping[str, str] | None = None,
    ) -> None:
        super().__init__(status_code=status_code, detail=detail, headers=headers)
        self.error_code = error_code
        self.error_message = error_message
        self.error_details = error_details
        self.retryable = retryable
        self.violations = violations
        self.violations_truncated = violations_truncated


def invalid_page_cursor(error_code: str) -> StructuredHTTPException:
    """Offer one safe correction for an unreadable or inapplicable continuation."""
    message = "Omit cursor to start again. For the next page, use the returned cursor with the same request options."
    return StructuredHTTPException(
        status_code=422, detail=error_code, error_code=error_code, error_message=message,
        violations=(ApiViolation(path=("query", "cursor"), code="invalid_cursor", message=message),),
    )


def request_ids(request: Request) -> tuple[str, str]:
    """Return the request-scoped canonical request and correlation IDs."""
    state = request.scope.setdefault("state", {})
    request_id = state.get(REQUEST_ID_STATE_KEY)
    correlation_id = state.get(CORRELATION_ID_STATE_KEY)
    if not isinstance(request_id, str) or not isinstance(correlation_id, str):
        fallback = str(uuid4())
        state[REQUEST_ID_STATE_KEY] = fallback
        state[CORRELATION_ID_STATE_KEY] = fallback
        return fallback, fallback
    return request_id, correlation_id


def error_payload(
    request: Request,
    *,
    code: str,
    message: str,
    details: dict[str, Any] | None = None,
    retryable: bool = False,
    violations: tuple[ApiViolation, ...] = (),
    violations_truncated: bool = False,
) -> dict[str, Any]:
    """Serialize one bounded canonical error body."""
    _, correlation_id = request_ids(request)
    return {
        "error": ApiError(
            code=code,
            message=message,
            details=details or {},
            correlation_id=correlation_id,
            retryable=retryable,
            violations=violations,
            violations_truncated=violations_truncated,
        ).model_dump(mode="json")
    }


def error_response(
    request: Request,
    *,
    status_code: int,
    code: str,
    message: str,
    details: dict[str, Any] | None = None,
    retryable: bool = False,
    violations: tuple[ApiViolation, ...] = (),
    violations_truncated: bool = False,
    headers: Mapping[str, str] | None = None,
) -> JSONResponse:
    """Return a structured JSON error with canonical response IDs."""
    request_id, correlation_id = request_ids(request)
    response_headers = dict(headers or {})
    response_headers["X-Request-ID"] = request_id
    response_headers["X-Correlation-ID"] = correlation_id
    return JSONResponse(
        status_code=status_code,
        content=error_payload(
            request,
            code=code,
            message=message,
            details=details,
            retryable=retryable,
            violations=violations,
            violations_truncated=violations_truncated,
        ),
        headers=response_headers,
    )


def _header_value(scope: Scope, name: bytes) -> bytes | None:
    values = [value for key, value in scope.get("headers", ()) if key.lower() == name]
    if len(values) > 1:
        raise ValueError("duplicate request context header")
    if not values:
        return None
    if b"," in values[0]:
        raise ValueError("combined request context header")
    return values[0]


def _canonical_uuid(value: bytes) -> str:
    try:
        text = value.decode("ascii")
    except UnicodeDecodeError as exc:
        raise ValueError("invalid request context header") from exc
    if canonical_uuid_text(text) is None:
        raise ValueError("invalid request context header")
    return text


def _resolve_request_ids(scope: Scope) -> tuple[str, str]:
    raw_request_id = _header_value(scope, REQUEST_ID_HEADER)
    raw_correlation_id = _header_value(scope, CORRELATION_ID_HEADER)
    request_id = str(uuid4()) if raw_request_id is None else _canonical_uuid(raw_request_id)
    correlation_id = (
        request_id if raw_correlation_id is None else _canonical_uuid(raw_correlation_id)
    )
    return request_id, correlation_id


def _response_headers(
    headers: Sequence[tuple[bytes, bytes]], request_id: str, correlation_id: str
) -> list[tuple[bytes, bytes]]:
    retained = [
        (name, value)
        for name, value in headers
        if name.lower() not in {REQUEST_ID_HEADER, CORRELATION_ID_HEADER}
    ]
    retained.extend(
        [
            (REQUEST_ID_HEADER, request_id.encode("ascii")),
            (CORRELATION_ID_HEADER, correlation_id.encode("ascii")),
        ]
    )
    return retained


class RequestContextMiddleware:
    """Validate request context and append canonical IDs without buffering."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        state = scope.setdefault("state", {})
        try:
            request_id, correlation_id = _resolve_request_ids(scope)
        except ValueError:
            request_id = correlation_id = str(uuid4())
            state[REQUEST_ID_STATE_KEY] = request_id
            state[CORRELATION_ID_STATE_KEY] = correlation_id
            tokens = bind_diagnostic_context(request_id, correlation_id, "workstream-api")
            try:
                response = error_response(
                    Request(scope, receive),
                    status_code=400,
                    code="invalid_request",
                    message="Send at most one canonical UUID in each request/correlation header.",
                    violations=(
                        ApiViolation(
                            path=("header",),
                            code="invalid_request_identifier",
                            message="Use one canonical UUID per X-Request-ID or X-Correlation-ID header, or omit these optional headers.",
                        ),
                    ),
                )
                await response(scope, receive, send)
            finally:
                reset_diagnostic_context(tokens)
            return

        state[REQUEST_ID_STATE_KEY] = request_id
        state[CORRELATION_ID_STATE_KEY] = correlation_id
        tokens = bind_diagnostic_context(request_id, correlation_id, "workstream-api")
        response_started = False

        async def send_with_context(message: Message) -> None:
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
                message["headers"] = _response_headers(
                    message.get("headers", ()), request_id, correlation_id
                )
            await send(message)

        try:
            try:
                await self.app(scope, receive, send_with_context)
            except Exception:
                if response_started:
                    LOGGER.error(
                        "request_failed_after_response_start",
                        extra={"correlation_id": correlation_id},
                    )
                    return
                LOGGER.error(
                    "request_failed_before_response_start",
                    extra={"correlation_id": correlation_id},
                )
                response = error_response(
                    Request(scope, receive),
                    status_code=500,
                    code="internal_error",
                    message="Internal server error",
                )
                await response(scope, receive, send)
        finally:
            reset_diagnostic_context(tokens)


def install_api_control_openapi(app: FastAPI) -> None:
    """Document request context headers across the existing route inventory."""
    original_openapi = app.openapi

    def openapi() -> dict[str, Any]:
        if app.openapi_schema is not None:
            return app.openapi_schema
        schema = original_openapi()
        schemas = schema.setdefault("components", {}).setdefault("schemas", {})
        schemas.pop("HTTPValidationError", None)
        schemas.pop("ValidationError", None)
        request_parameters = tuple(
            {
                "name": header,
                "in": "header",
                "required": False,
                "schema": {
                    "type": "string",
                    "format": "uuid",
                    "minLength": 36,
                    "maxLength": 36,
                },
            }
            for header in ("X-Request-ID", "X-Correlation-ID")
        )
        response_headers = {
            "X-Request-ID": {
                "required": True,
                "schema": {"type": "string", "format": "uuid"},
            },
            "X-Correlation-ID": {
                "required": True,
                "schema": {"type": "string", "format": "uuid"},
            },
        }
        methods = {"get", "put", "post", "delete", "options", "head", "patch", "trace"}
        for path, path_item in schema.get("paths", {}).items():
            for method, operation in path_item.items():
                if method not in methods:
                    continue
                parameters = operation.setdefault("parameters", [])
                present = {
                    (parameter.get("in"), parameter.get("name", "").lower())
                    for parameter in parameters
                    if isinstance(parameter, dict)
                }
                for parameter in request_parameters:
                    identity = (parameter["in"], parameter["name"].lower())
                    if identity not in present:
                        parameters.append(parameter)
                responses = operation.get("responses", {})
                if path not in {
                    "/health",
                    "/api/v1/health",
                    "/ready",
                    "/api/v1/ready",
                    "/api/v1/finance/webhooks/paystack",
                }:
                    applicable_errors = {
                        "401": "Authentication failed.",
                        "403": "Permission denied.",
                        "429": "Request rate limit reached.",
                        "503": "Identity verification unavailable.",
                    }
                    if "{" in path:
                        applicable_errors["404"] = "Resource not found."
                    if "{" in path and method in {"post", "put", "patch", "delete"}:
                        applicable_errors["409"] = "Request conflict."
                    for status, description in applicable_errors.items():
                        headers = dict(response_headers)
                        if status == "401":
                            headers["WWW-Authenticate"] = {"schema": {"type": "string"}}
                        responses.setdefault(
                            status,
                            {
                                "description": description,
                                "headers": headers,
                                "content": {
                                    "application/json": {
                                        "schema": {"$ref": "#/components/schemas/ApiErrorResponse"}
                                    }
                                },
                            },
                        )
                for status, response in responses.items():
                    if str(status).isdigit() and int(status) >= 400:
                        content = response.setdefault("content", {})
                        json_response = content.setdefault("application/json", {})
                        current = json_response.get("schema")
                        if current is None or current == {
                            "$ref": "#/components/schemas/HTTPValidationError"
                        }:
                            json_response["schema"] = {
                                "$ref": "#/components/schemas/ApiErrorResponse"
                            }
                    headers = response.setdefault("headers", {})
                    if status == "429":
                        headers.setdefault("Retry-After", {
                            "description": "When supplied, wait this many seconds before retrying.",
                            "schema": {"type": "integer", "minimum": 1},
                        })
                    for name, header_schema in response_headers.items():
                        headers.setdefault(name, header_schema)
        app.openapi_schema = schema
        return schema

    app.openapi = openapi


def parse_idempotency_key(idempotency_key: str) -> UUID:
    """Parse the shared UUID replay header before identity or SQL work."""
    try:
        return UUID(idempotency_key)
    except ValueError as exc:
        raise StructuredHTTPException(
            status_code=422,
            detail="Idempotency-Key must be a UUID",
            error_code="validation_error",
            error_message="Send exactly one Idempotency-Key header containing a UUID.",
            violations=(
                ApiViolation(
                    path=("header", "Idempotency-Key"),
                    code="invalid_idempotency_key",
                    message="Send exactly one UUID key. Keep the same key when retrying the same command.",
                ),
            ),
        ) from exc


def require_idempotency_key(
    request: Request, idempotency_key: Annotated[str, Header(alias="Idempotency-Key", json_schema_extra={"format": "uuid"})],
) -> UUID:
    """Expose one UUID header and reject repeated values before selecting a replay identity."""
    values = request.headers.getlist("Idempotency-Key")
    return parse_idempotency_key(idempotency_key if len(values) == 1 else "")
