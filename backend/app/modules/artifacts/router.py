"""Bounded Operator HTTP surfaces for provider-neutral artifact diagnosis."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Awaitable, Generic, Literal, NoReturn, TypeVar
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.api_controls import enforce_authenticated_api_rate_limit
from app.api.deps.auth import get_auth_verification_result
from app.core.api_controls import StructuredHTTPException, invalid_page_cursor
from app.db.session import get_db_session
from app.interfaces.artifact_operations import (
    ArtifactAuditResourceType,
    ArtifactBindingResourceType,
    ArtifactOperatorRecoveryPort,
    ArtifactRecoveryRequest,
)
from app.modules.artifacts.authorization import get_artifact_authorization_context
from app.adapters.auth import (
    artifact_operator_read_authorization,
    artifact_operator_retry_authorization,
)
from app.modules.artifacts.api.operator_authority import (
    ArtifactOperatorAuthority,
    ArtifactOperatorAuthorityDenied,
    ArtifactOperatorAuthorityUnavailable,
    ArtifactRecoveryAuthority,
)
from app.modules.artifacts.operator import (
    ArtifactOperatorCursorInvalid,
    ArtifactOperatorEvidenceError,
    ArtifactOperatorInputError,
    ArtifactOperatorNotFound,
    ArtifactOperatorService,
)
from app.modules.artifacts.metrics import artifact_admission_metrics
from app.modules.artifacts.schemas import (
    ArtifactAuthorityDeniedError,
    ArtifactRecoveryConflictError,
    ArtifactRecoveryIneligibleError,
    ArtifactRecoveryNotFoundError,
)
from app.modules.artifacts.service import ArtifactRecoveryService
from app.modules.authorization.runtime import AuthorizationContext, HumanAuthorizationContext
from app.schemas.auth import AuthVerificationResult

__all__ = ("router",)


async def _require_human_artifact_operator(
    result: Annotated[AuthVerificationResult, Depends(get_auth_verification_result)],
) -> None:
    """Conceal nonhuman subjects before actor resolution can disclose registry state."""
    if result.token.subject_kind != "human":
        raise StructuredHTTPException(
            status_code=404,
            detail="Artifact resource not found",
            error_code="artifact_resource_not_found",
            error_message="Artifact resource not found.",
        )


router = APIRouter(
    prefix="/operator/artifacts",
    tags=["operator-artifacts"],
    dependencies=[
        Depends(_require_human_artifact_operator),
        Depends(enforce_authenticated_api_rate_limit),
    ],
)


class StrictOperatorResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ArtifactBindingResponse(StrictOperatorResponse):
    id: UUID
    content_id: UUID
    project_id: UUID
    resource_type: ArtifactBindingResourceType
    resource_id: str
    logical_role: str
    scope_version: int
    supersedes_binding_id: UUID | None
    created_at: datetime


class ArtifactReplicaResponse(StrictOperatorResponse):
    id: UUID
    content_id: UUID
    verification_state: str
    availability_state: str
    integrity_state: str
    last_reconciled_at: datetime | None
    created_at: datetime
    updated_at: datetime


class ArtifactReceiptResponse(StrictOperatorResponse):
    id: UUID
    receipt_type: Literal["put", "put_observation", "verification"]
    replica_id: UUID
    outcome: str
    replayed: bool | None = None
    attempt_number: int | None = None
    execution_generation: int | None = None
    verification_job_id: UUID | None = None
    created_at: datetime


class ArtifactVerificationJobResponse(StrictOperatorResponse):
    id: UUID
    replica_id: UUID
    parent_verification_job_id: UUID | None
    status: str
    attempt_count: int
    maximum_attempts: int
    next_run_at: datetime | None
    cas_version: int
    terminal_result_code: str | None
    terminal_at: datetime | None
    receipt_id: UUID | None
    created_at: datetime
    updated_at: datetime


class ArtifactRecoveryAttemptResponse(StrictOperatorResponse):
    id: UUID
    project_id: UUID
    task_id: UUID | None
    submission_id: UUID | None
    source_verification_job_id: UUID
    source_verification_job_status: str
    retry_verification_job_id: UUID
    retry_verification_job_status: str
    parent_recovery_attempt_id: UUID | None
    status: str
    terminal_result_code: str | None
    initiation_audit_event_id: UUID
    terminal_audit_event_id: UUID | None
    cas_version: int
    created_at: datetime
    terminal_at: datetime | None
    updated_at: datetime


class ArtifactAuditEventResponse(StrictOperatorResponse):
    id: UUID
    entity_type: ArtifactAuditResourceType
    entity_id: UUID
    event_type: str
    from_status: str | None
    to_status: str | None
    reason: str | None
    occurred_at: datetime | None
    created_at: datetime
    request_id: UUID | None
    correlation_id: UUID | None


class ArtifactAdmissionUsageResponse(StrictOperatorResponse):
    scope_type: Literal["deployment", "project", "task"]
    scope_id: str
    counted_bytes: int
    limit_bytes: int
    remaining_bytes: int
    configured_limit_bytes: int | None
    unbound_ready_count: int
    unbound_ready_bytes: int
    stale_count: int
    stale_bytes: int
    cas_version: int
    updated_at: datetime


PageItem = TypeVar("PageItem", bound=StrictOperatorResponse)


class OperatorPageResponse(StrictOperatorResponse, Generic[PageItem]):
    items: list[PageItem]
    next_cursor: str | None = None


class ArtifactRecoveryCreateRequest(StrictOperatorResponse):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False)
    project_id: UUID
    task_id: UUID
    submission_id: UUID | None = None
    reason: str = Field(min_length=1, max_length=1000)
    client_idempotency_key: str = Field(min_length=1, max_length=200)
    expected_source_job_cas_version: int = Field(ge=0)


class ArtifactRecoveryCreateResponse(StrictOperatorResponse):
    recovery_attempt_id: UUID
    source_verification_job_id: UUID
    retry_verification_job_id: UUID
    replayed: bool




def get_artifact_operator_authority(
    session: Annotated[AsyncSession, Depends(get_db_session)],
    context: Annotated[AuthorizationContext, Depends(get_artifact_authorization_context)],
) -> ArtifactOperatorAuthority:
    """Compose the exact AUTH-owned system Operator read adapter."""
    return artifact_operator_read_authorization(session, context)


def get_artifact_recovery_authority(
    session: Annotated[AsyncSession, Depends(get_db_session)],
    context: Annotated[AuthorizationContext, Depends(get_artifact_authorization_context)],
) -> ArtifactRecoveryAuthority:
    """Compose independently guarded retry authority in ART's transaction."""
    return artifact_operator_retry_authorization(session, context)


def get_artifact_recovery_port(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    authority: Annotated[ArtifactRecoveryAuthority, Depends(get_artifact_recovery_authority)],
) -> ArtifactOperatorRecoveryPort:
    """Compose the approved recovery port without a second factory path."""
    return ArtifactRecoveryService(session, request.app.state.settings, authority)


def _service(
    request: Request,
    session: AsyncSession,
    authority: ArtifactOperatorAuthority,
) -> ArtifactOperatorService:
    return ArtifactOperatorService(
        session, authority, request.app.state.settings, artifact_admission_metrics
    )


def _concealed(exc: Exception) -> StructuredHTTPException:
    del exc
    return StructuredHTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail="Artifact resource not found",
        error_code="artifact_resource_not_found",
        error_message="Artifact resource not found.",
    )


def _page(result) -> dict[str, object]:
    return {"items": list(result.items), "next_cursor": result.next_cursor}


async def _persist_exact_denial(
    session: AsyncSession,
    authority: ArtifactOperatorAuthority | ArtifactRecoveryAuthority,
    denial: ArtifactOperatorAuthorityDenied,
) -> NoReturn:
    """Restage only the issuing AUTH decision after the failed ART transaction."""
    await session.rollback()
    try:
        if not await authority.restage_denial():
            raise ArtifactOperatorAuthorityUnavailable("missing exact denial evidence")
        await session.commit()
    except Exception as exc:
        await session.rollback()
        raise StructuredHTTPException(
            status_code=503,
            detail="Artifact authority evidence unavailable",
            error_code="artifact_authority_unavailable",
            error_message="Artifact authority evidence is temporarily unavailable.",
            retryable=True,
        ) from exc
    raise _concealed(denial) from denial


async def _read(
    session: AsyncSession,
    authority: ArtifactOperatorAuthority,
    operation: Awaitable[object],
    response_model: type[BaseModel],
    *,
    paged: bool = False,
) -> BaseModel:
    """Validate the public shape before committing the exact AUTH decision."""
    try:
        result = await operation
        response = response_model.model_validate(_page(result) if paged else result)
        await session.commit()
        return response
    except ArtifactOperatorAuthorityDenied as exc:
        await _persist_exact_denial(session, authority, exc)
    except (ArtifactAuthorityDeniedError, ArtifactOperatorNotFound) as exc:
        await session.rollback()
        raise _concealed(exc) from exc
    except ArtifactOperatorCursorInvalid as exc:
        await session.rollback()
        raise invalid_page_cursor('invalid_request') from exc
    except ArtifactOperatorInputError as exc:
        await session.rollback()
        raise StructuredHTTPException(
            status_code=422,
            detail=str(exc),
            error_code="invalid_request",
            error_message=str(exc) or "Invalid artifact operator request.",
        ) from exc
    except (
        ArtifactOperatorEvidenceError,
        ArtifactOperatorAuthorityUnavailable,
        ValidationError,
        SQLAlchemyError,
    ) as exc:
        await session.rollback()
        raise StructuredHTTPException(
            status_code=503,
            detail="Artifact authority evidence unavailable",
            error_code="artifact_authority_unavailable",
            error_message="Artifact authority evidence is temporarily unavailable.",
            retryable=True,
        ) from exc


@router.get("/bindings", response_model=OperatorPageResponse[ArtifactBindingResponse])
async def list_artifact_bindings(
    request: Request,
    resource_type: ArtifactBindingResourceType,
    resource_id: UUID,
    context: Annotated[AuthorizationContext, Depends(get_artifact_authorization_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    authority: Annotated[ArtifactOperatorAuthority, Depends(get_artifact_operator_authority)],
    cursor: Annotated[str | None, Query(min_length=1, max_length=512, description="Opaque pagination cursor from the previous page's next_cursor.")] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> dict[str, object]:
    """List artifact bindings visible to the operator using the supplied filters."""
    return await _read(
        session,
        authority,
        _service(request, session, authority).list_bindings(
            authorization_context=context,
            resource_type=resource_type,
            resource_id=resource_id,
            cursor=cursor,
            limit=limit,
        ),
        OperatorPageResponse[ArtifactBindingResponse],
        paged=True,
    )


@router.get(
    "/contents/{content_id}/replicas",
    response_model=OperatorPageResponse[ArtifactReplicaResponse],
)
async def list_artifact_replicas(
    content_id: UUID,
    request: Request,
    context: Annotated[AuthorizationContext, Depends(get_artifact_authorization_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    authority: Annotated[ArtifactOperatorAuthority, Depends(get_artifact_operator_authority)],
    cursor: Annotated[str | None, Query(min_length=1, max_length=512, description="Opaque pagination cursor from the previous page's next_cursor.")] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> dict[str, object]:
    """Inspect the stored replicas for one artifact content ID."""
    return await _read(
        session,
        authority,
        _service(request, session, authority).list_replicas(
            authorization_context=context, content_id=content_id, cursor=cursor, limit=limit
        ),
        OperatorPageResponse[ArtifactReplicaResponse],
        paged=True,
    )


@router.get(
    "/replicas/{replica_id}/receipts",
    response_model=OperatorPageResponse[ArtifactReceiptResponse],
    response_model_exclude_none=True,
)
async def list_artifact_receipts(
    replica_id: UUID,
    request: Request,
    context: Annotated[AuthorizationContext, Depends(get_artifact_authorization_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    authority: Annotated[ArtifactOperatorAuthority, Depends(get_artifact_operator_authority)],
    cursor: Annotated[str | None, Query(min_length=1, max_length=512, description="Opaque pagination cursor from the previous page's next_cursor.")] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> dict[str, object]:
    """Read the receipts retained for one storage replica."""
    return await _read(
        session,
        authority,
        _service(request, session, authority).list_receipts(
            authorization_context=context, replica_id=replica_id, cursor=cursor, limit=limit
        ),
        OperatorPageResponse[ArtifactReceiptResponse],
        paged=True,
    )


@router.get(
    "/verification-jobs/{verification_job_id}",
    response_model=ArtifactVerificationJobResponse,
)
async def get_artifact_verification_job(
    verification_job_id: UUID,
    request: Request,
    context: Annotated[AuthorizationContext, Depends(get_artifact_authorization_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    authority: Annotated[ArtifactOperatorAuthority, Depends(get_artifact_operator_authority)],
) -> dict[str, object]:
    """Inspect a verification job’s current state before deciding whether it needs recovery."""
    return await _read(
        session,
        authority,
        _service(request, session, authority).get_verification_job(
            authorization_context=context, verification_job_id=verification_job_id
        ),
        ArtifactVerificationJobResponse,
    )


@router.post(
    "/verification-jobs/{verification_job_id}/retry",
    response_model=ArtifactRecoveryCreateResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def retry_artifact_verification(
    verification_job_id: UUID,
    payload: ArtifactRecoveryCreateRequest,
    context: Annotated[AuthorizationContext, Depends(get_artifact_authorization_context)],
    recovery: Annotated[ArtifactOperatorRecoveryPort, Depends(get_artifact_recovery_port)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    authority: Annotated[ArtifactRecoveryAuthority, Depends(get_artifact_recovery_authority)],
) -> ArtifactRecoveryCreateResponse:
    """Request a retry of an eligible artifact verification job and receive its recovery receipt."""
    if type(context) is not HumanAuthorizationContext:
        raise _concealed(TypeError("artifact retry requires a human Operator"))
    try:
        result = await recovery.retry_verification(
            ArtifactRecoveryRequest(
                authorization_context=context,
                project_id=payload.project_id,
                task_id=payload.task_id,
                submission_id=payload.submission_id,
                source_verification_job_id=verification_job_id,
                reason=payload.reason,
                client_idempotency_key=payload.client_idempotency_key,
                expected_source_job_cas_version=payload.expected_source_job_cas_version,
            )
        )
        return ArtifactRecoveryCreateResponse(
            recovery_attempt_id=result.recovery_attempt_id,
            source_verification_job_id=result.source_verification_job_id,
            retry_verification_job_id=result.retry_verification_job_id,
            replayed=result.replayed,
        )
    except ArtifactOperatorAuthorityDenied as exc:
        await _persist_exact_denial(session, authority, exc)
    except (ArtifactOperatorAuthorityUnavailable, SQLAlchemyError) as exc:
        await session.rollback()
        raise StructuredHTTPException(
            status_code=503,
            detail="Artifact authority evidence unavailable",
            error_code="artifact_authority_unavailable",
            error_message="Artifact authority evidence is temporarily unavailable.",
            retryable=True,
        ) from exc
    except ArtifactAuthorityDeniedError as exc:
        raise _concealed(exc) from exc
    except ArtifactRecoveryNotFoundError as exc:
        raise _concealed(exc) from exc
    except ArtifactRecoveryConflictError as exc:
        raise StructuredHTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
            error_code="artifact_recovery_conflict",
            error_message=str(exc) or "Artifact recovery conflicts with current state.",
        ) from exc
    except ArtifactRecoveryIneligibleError as exc:
        raise StructuredHTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
            error_code="artifact_recovery_ineligible",
            error_message=str(exc) or "Artifact is not eligible for recovery.",
        ) from exc
    except ValueError as exc:
        raise StructuredHTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Invalid recovery request",
            error_code="invalid_request",
            error_message="Invalid artifact recovery request.",
        ) from exc


@router.get(
    "/recovery-attempts/{recovery_attempt_id}",
    response_model=ArtifactRecoveryAttemptResponse,
)
async def get_artifact_recovery_attempt(
    recovery_attempt_id: UUID,
    request: Request,
    context: Annotated[AuthorizationContext, Depends(get_artifact_authorization_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    authority: Annotated[ArtifactOperatorAuthority, Depends(get_artifact_operator_authority)],
) -> dict[str, object]:
    """Look up the recorded outcome of one artifact recovery attempt."""
    return await _read(
        session,
        authority,
        _service(request, session, authority).get_recovery_attempt(
            authorization_context=context, recovery_attempt_id=recovery_attempt_id
        ),
        ArtifactRecoveryAttemptResponse,
    )


@router.get("/audit-events", response_model=OperatorPageResponse[ArtifactAuditEventResponse])
async def list_artifact_audit_events(
    request: Request,
    resource_type: ArtifactAuditResourceType,
    resource_id: UUID,
    context: Annotated[AuthorizationContext, Depends(get_artifact_authorization_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    authority: Annotated[ArtifactOperatorAuthority, Depends(get_artifact_operator_authority)],
    cursor: Annotated[str | None, Query(min_length=1, max_length=512, description="Opaque pagination cursor from the previous page's next_cursor.")] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> dict[str, object]:
    """Page through retained artifact audit events for an operator investigation."""
    return await _read(
        session,
        authority,
        _service(request, session, authority).list_audit_events(
            authorization_context=context,
            resource_type=resource_type,
            resource_id=resource_id,
            cursor=cursor,
            limit=limit,
        ),
        OperatorPageResponse[ArtifactAuditEventResponse],
        paged=True,
    )


@router.get(
    "/admission-usage",
    response_model=OperatorPageResponse[ArtifactAdmissionUsageResponse],
)
async def get_artifact_admission_usage(
    request: Request,
    project_id: UUID,
    context: Annotated[AuthorizationContext, Depends(get_artifact_authorization_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    authority: Annotated[ArtifactOperatorAuthority, Depends(get_artifact_operator_authority)],
    task_id: UUID | None = None,
    cursor: Annotated[str | None, Query(min_length=1, max_length=512, description="Opaque pagination cursor from the previous page's next_cursor.")] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> dict[str, object]:
    """Inspect admission usage for a project, optionally narrowed to one task."""
    return await _read(
        session,
        authority,
        _service(request, session, authority).admission_usage(
            authorization_context=context,
            project_id=project_id,
            task_id=task_id,
            cursor=cursor,
            limit=limit,
        ),
        OperatorPageResponse[ArtifactAdmissionUsageResponse],
        paged=True,
    )
