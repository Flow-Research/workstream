"""FastAPI boundary for authorized project creation."""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.authorization import (
    get_authorization_actor,
    get_prepared_authorization_service,
)
from app.core.api_controls import StructuredHTTPException, require_idempotency_key
from app.db.errors import integrity_constraint_name
from app.db.session import get_db_session
from app.modules.actors.service import ResolvedActor
from app.modules.authorization.catalogue import ActionId
from app.modules.authorization.prepared import PreparedAuthorizationService
from app.modules.projects.create_service import (
    ProjectCreateIdempotencyConflict,
    ProjectCreateService,
)
from app.modules.projects.schemas import ProjectCreate, ProjectResponse
from app.modules.projects.service import ProjectServiceError

from app.api.deps.api_controls import enforce_authenticated_api_rate_limit

router = APIRouter(
    prefix="/projects",
    tags=["projects"],
    dependencies=[Depends(enforce_authenticated_api_rate_limit)],
)


def _guard_project_create_idempotency(request: Request) -> UUID:
    """Reject missing or invalid Idempotency-Key before mutating actor provisioning runs."""
    from app.core.api_controls import parse_idempotency_key

    values = request.headers.getlist("Idempotency-Key")
    return parse_idempotency_key(values[0] if len(values) == 1 else "")


async def get_project_create_authorization(
    idempotency_key: Annotated[UUID, Depends(require_idempotency_key)],
    resolved: Annotated[ResolvedActor, Depends(get_authorization_actor)],
    prepared: Annotated[
        PreparedAuthorizationService, Depends(get_prepared_authorization_service)
    ],
) -> tuple[UUID, ResolvedActor, PreparedAuthorizationService]:
    """Order idempotency validation before the mutating actor dependency graph."""
    return idempotency_key, resolved, prepared


def project_create_http_error(
    exc: ProjectServiceError,
) -> StructuredHTTPException:
    """Translate one bounded project-create service failure."""
    if isinstance(exc, ProjectCreateIdempotencyConflict):
        code = str(exc)
        return StructuredHTTPException(
            status_code=exc.status_code,
            detail=code,
            error_code=code,
            error_message=(
                "Idempotency key does not match"
                if code == "idempotency_mismatch"
                else "Project creation is already in progress"
            ),
            retryable=code == "idempotency_pending",
        )
    detail = str(exc)
    if exc.status_code == 409:
        return StructuredHTTPException(
            status_code=409,
            detail=detail,
            error_code="project_slug_conflict",
            error_message="Project slug already exists.",
        )
    return StructuredHTTPException(
        status_code=exc.status_code,
        detail=detail,
        error_code="invalid_request" if exc.status_code in (400, 422) else "project_create_error",
        error_message=detail or "Project creation failed.",
    )


@router.post(
    "",
    response_model=ProjectResponse,
    status_code=201,
    dependencies=[Depends(_guard_project_create_idempotency)],
    openapi_extra={"x-workstream-action-id": ActionId.PROJECT_CREATE.value},
)
async def create_project(
    payload: ProjectCreate,
    authorization: Annotated[
        tuple[UUID, ResolvedActor, PreparedAuthorizationService],
        Depends(get_project_create_authorization),
    ],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> ProjectResponse:
    """Create one authorized draft project shell or recover its exact replay."""
    idempotency_key, resolved, prepared = authorization
    try:
        outcome = await ProjectCreateService(session).create(
            resolved, prepared, idempotency_key, payload
        )
        if outcome.replayed:
            await session.rollback()
        else:
            await session.commit()
        return outcome.response
    except ProjectServiceError as exc:
        raise project_create_http_error(exc) from exc
    except IntegrityError as exc:
        await session.rollback()
        constraint_name = integrity_constraint_name(exc)
        if constraint_name not in {
            "projects_slug_key",
            "ix_projects_slug",
            "uq_projects_slug",
        }:
            raise
        raise StructuredHTTPException(
            status_code=409,
            detail="Project slug already exists",
            error_code="project_slug_conflict",
            error_message="Project slug already exists",
        ) from exc
