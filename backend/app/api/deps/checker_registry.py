"""Authenticated public composition for immutable checker registry operations."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Annotated, Any, TypeVar
from uuid import UUID

from fastapi import Depends, Request
from pydantic import TypeAdapter
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.auth import checker_registry_authorization
from app.adapters.checkers import (
    configured_runner_inventory,
    external_checker_registry_service,
    probe_runner_image_digests,
)
from app.api.deps.authorization import _authorization_context, get_authorization_actor
from app.core.api_controls import StructuredHTTPException, parse_idempotency_key, request_ids
from app.core.hashing import canonical_json_hash
from app.db.session import get_db_session
from app.modules.checkers.api import (
    ExternalCheckerImageNotCached,
    ExternalCheckerRegistrationAuthorityFacts,
    ExternalCheckerRegistryAuthorizationDenied,
    ExternalCheckerRegistryConflict,
    ExternalCheckerRegistryEntry,
    ExternalCheckerRegistryNotFound,
    ExternalCheckerRegistryPort,
    ExternalCheckerRegistryUnavailable,
    ExternalCheckerRunnerImagesResponse,
    ExternalCheckerRunnerImageSummary,
)
from workstream_external_services import ExternalServiceUnavailableError


REGISTRY_IDEMPOTENCY_PARAMETER = {
    "name": "Idempotency-Key",
    "in": "header",
    "required": True,
    "schema": {"type": "string", "format": "uuid"},
}


def require_registry_key(request: Request) -> UUID:
    """Reject missing, duplicate or noncanonical registration keys."""
    values = request.headers.getlist("Idempotency-Key")
    return parse_idempotency_key(values[0] if len(values) == 1 else "")


@dataclass(frozen=True)
class CheckerRegistryOperation:
    """One authenticated actor and caller-root CHECKERS registry operation."""

    session: AsyncSession
    service: ExternalCheckerRegistryPort
    actor_profile_id: UUID
    cached_image_digests: frozenset[str] | None = None
    runner_unavailable: bool = False


def registry_http_error(status_code: int) -> StructuredHTTPException:
    """Map private registry failures to one stable bounded error envelope."""
    code, message = {
        403: ("checker_registry_authority_denied", "Checker registry authority denied"),
        404: ("external_checker_registry_entry_not_found", "Checker registry entry not found"),
        409: ("external_checker_registry_conflict", "Checker registry operation conflicts"),
        422: (
            "external_checker_image_not_cached",
            "Checker image digest is not cached on any healthy runner; inspect runner-images first",
        ),
        503: ("external_checker_registry_unavailable", "Checker registry unavailable"),
    }[status_code]
    return StructuredHTTPException(
        status_code=status_code,
        detail=code,
        error_code=code,
        error_message=message,
        retryable=status_code == 503,
    )


@asynccontextmanager
async def _registry_operation(
    *,
    request: Request,
    resolved: Any,
    session: AsyncSession,
    operation_id: UUID | None,
    context: Any | None = None,
    cached_image_digests: frozenset[str] | None = None,
    runner_unavailable: bool = False,
) -> AsyncIterator[CheckerRegistryOperation]:
    if context is None:
        request_id, correlation_id = (UUID(value) for value in request_ids(request))
        context = _authorization_context(
            resolved,
            request_id,
            operation_id if operation_id is not None else correlation_id,
        )
    await session.rollback()
    try:
        async with session.begin():
            authority = checker_registry_authorization(session, context)
            try:
                yield CheckerRegistryOperation(
                    session=session,
                    service=external_checker_registry_service(session, authority),
                    actor_profile_id=context.actor_profile_id,
                    cached_image_digests=cached_image_digests,
                    runner_unavailable=runner_unavailable,
                )
            except ExternalCheckerRegistryAuthorizationDenied as exc:
                await session.commit()
                raise registry_http_error(404 if request.method == "GET" else 403) from exc
    except ExternalCheckerImageNotCached as exc:
        raise registry_http_error(422) from exc
    except ExternalCheckerRegistryNotFound as exc:
        raise registry_http_error(404) from exc
    except ExternalCheckerRegistryConflict as exc:
        raise registry_http_error(409) from exc
    except (ExternalCheckerRegistryUnavailable, SQLAlchemyError) as exc:
        raise registry_http_error(503) from exc
    finally:
        if session.in_transaction():
            await session.rollback()


async def get_registry_registration(
    request: Request,
    operation_id: Annotated[UUID, Depends(require_registry_key)],
    resolved: Annotated[Any, Depends(get_authorization_actor)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> AsyncIterator[CheckerRegistryOperation]:
    """Bind a registration key to AUTH correlation and one root transaction."""
    # Capture immutable AUTH context before rollback expires ORM actor attributes.
    request_id, _ = (UUID(value) for value in request_ids(request))
    context = _authorization_context(resolved, request_id, operation_id)
    await session.rollback()
    cached_image_digests, runner_unavailable = await probe_runner_image_digests(
        request.app.state.settings
    )
    async with _registry_operation(
        request=request,
        resolved=resolved,
        session=session,
        operation_id=operation_id,
        context=context,
        cached_image_digests=cached_image_digests,
        runner_unavailable=runner_unavailable,
    ) as operation:
        yield operation


async def read_authorized_runner_images(
    request: Request,
    resolved: Annotated[Any, Depends(get_authorization_actor)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> ExternalCheckerRunnerImagesResponse:
    """Authorize system Operator read, close DB transaction, then probe live runners."""
    request_id, correlation_id = (UUID(value) for value in request_ids(request))
    context = _authorization_context(resolved, request_id, correlation_id)
    digest = canonical_json_hash({"operation": "external_checker_runner_images"})
    await session.rollback()
    try:
        async with session.begin():
            authority = checker_registry_authorization(session, context)
            try:
                await authority.prepare_read(context.actor_profile_id)
                await authority.authorize_read(
                    ExternalCheckerRegistrationAuthorityFacts(
                        actor_profile_id=context.actor_profile_id,
                        operation_id=correlation_id,
                        registry_entry_id=correlation_id,
                        request_digest=digest,
                        entry_digest=digest,
                    )
                )
            except ExternalCheckerRegistryAuthorizationDenied as exc:
                await session.commit()
                raise registry_http_error(404) from exc
            await session.commit()
    except (ExternalCheckerRegistryUnavailable, SQLAlchemyError) as exc:
        raise registry_http_error(503) from exc
    finally:
        if session.in_transaction():
            await session.rollback()

    inventory = configured_runner_inventory(request.app.state.settings)
    if inventory is None:
        return ExternalCheckerRunnerImagesResponse(configured=False)
    try:
        snapshot = await inventory.runner_inventory()
    except ExternalServiceUnavailableError as exc:
        raise registry_http_error(503) from exc
    return ExternalCheckerRunnerImagesResponse(
        configured=True,
        runtime=snapshot.runtime,
        isolation_mode=snapshot.isolation_mode,
        operating_system=snapshot.operating_system,
        architecture=snapshot.architecture,
        healthy_runners=snapshot.healthy_runners,
        images=tuple(
            ExternalCheckerRunnerImageSummary(
                platform_manifest_digest=image.platform_manifest_digest,
                config_image_id=image.config_image_id,
            )
            for image in snapshot.images
        ),
    )


async def get_registry_read(
    request: Request,
    resolved: Annotated[Any, Depends(get_authorization_actor)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> AsyncIterator[CheckerRegistryOperation]:
    """Compose one exact read under the ordinary request correlation."""
    async with _registry_operation(
        request=request,
        resolved=resolved,
        session=session,
        operation_id=None,
    ) as operation:
        yield operation


RegistryResponse = TypeVar("RegistryResponse", bound=ExternalCheckerRegistryEntry)


async def commit_registry_response(
    operation: CheckerRegistryOperation,
    response: RegistryResponse,
) -> RegistryResponse:
    """Validate a detached response before committing registry and AUTH evidence."""
    adapter = TypeAdapter(type(response))
    detached = adapter.validate_json(adapter.dump_json(response, warnings="error"))
    await operation.session.commit()
    return detached
