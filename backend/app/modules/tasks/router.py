"""FastAPI routes for task queue and assignment lifecycle operations."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from datetime import datetime
from uuid import UUID
from app.modules.tasks.api.task_input import TaskTransitionRequest
from app.api.deps.authorization import (
    get_task_commands, get_task_import_batch_commands,
    enforce_human_authorization_read,
)
from app.modules.tasks.queue_router import router as queue_router
from app.modules.tasks.task_batch_transition_router import router as batch_transition_router
from app.modules.tasks.authorized_commands import AuthorizedTaskCommands
from app.modules.tasks.api import TaskAuthorityOperation, ContributorTaskDetail, ManagementTaskDetail
from typing import Annotated
from fastapi import APIRouter, Depends, Header, Query, Request, Response
from fastapi.responses import JSONResponse
from fastapi.responses import StreamingResponse
from app.modules.tasks.api.task_input import TaskDraftChanges
from app.modules.tasks.api.guide_documents import TaskGuideUnavailable, VerifiedTaskGuideRead

from app.core.api_controls import StructuredHTTPException, error_response, parse_idempotency_key
from app.modules.tasks.schemas import (
    ContributorTaskWorkContext, ManagementTaskWorkContext,
    ContributorTaskSubmissionRequirements, ManagementTaskSubmissionRequirements,
    TaskCreate,
    ManagementTaskLockedContext, OperationalTaskLockedContext, AuditTaskLockedContext,
    TaskResponse,
    TaskRevisionRepairRequest,
    TaskClaimResponse,
)
from app.modules.tasks.api.revision import ContributorRevisionContext
from app.modules.tasks.http_errors import task_http_error
from app.modules.tasks.service import TaskServiceError, TaskNotFound, TaskLockedContextInvalid
from app.modules.tasks.task_import_batches import TaskImportBatchCommands
from app.modules.tasks.api.task_import_membership import TaskImportBatchError
from app.modules.tasks.api.task_import import TASK_IMPORT_MAXIMUM_BYTES, TaskImportBatchAction
from app.api.task_import import task_import_violations
from app.core.api_validation import ApiViolation, MAX_VIOLATIONS
from app.modules.tasks.schemas import TaskImportBatchResponse, TaskImportBatchStatus
from app.interfaces.artifacts import ArtifactStoreError
from pydantic import ValidationError
from app.modules.tasks.api.audit_evidence import AuditTaskEvidenceRequest, AuditTaskEvidencePage, TaskEvidenceCursor

from app.api.deps.history import HistoryReadOperation, get_history_reads
from app.modules.tasks.api.submission_history import (
    ContributorSubmissionHistoryPage,
    ManagementSubmissionHistoryPage,
    ContributorSubmissionHistory,
    ManagementSubmissionHistory,
)

from app.api.deps.api_controls import enforce_authenticated_api_rate_limit

router = APIRouter(
    tags=["tasks"],
    dependencies=[Depends(enforce_authenticated_api_rate_limit)],
)
# Static queue routes precede the project-scoped task UUID route.
router.include_router(queue_router)
router.include_router(batch_transition_router)

TASK_IDEMPOTENCY_PARAMETER = {
    "name": "Idempotency-Key", "in": "header", "required": True,
    "schema": {"type": "string", "format": "uuid"},
}


_EDIT_VERSION_RESPONSE = {"headers": {"ETag": {
    "description": "Version of the returned task. Send this value in If-Match when editing the draft.",
    "schema": {"type": "string"},
}}}


def require_task_command_key(request: Request) -> UUID:
    """Validate a single retry key before mutating actor resolution."""
    values = request.headers.getlist("Idempotency-Key")
    return parse_idempotency_key(values[0] if len(values) == 1 else "")


def task_import_error(exc: Exception) -> StructuredHTTPException:
    """Expose indexed corrections without parser input or storage coordinates."""
    violations: tuple[ApiViolation, ...] = ()
    truncated = False
    if isinstance(exc, TaskImportBatchError):
        code, status_code = exc.code, exc.status_code
        message = exc.message
        violations = tuple(ApiViolation(
            path=("body", "tasks", index, "external_task_id"),
            code="external_task_id_conflict",
            message="Choose an external identifier not already used in this project.",
        ) for index in exc.row_indexes[:MAX_VIOLATIONS])
        truncated = len(exc.row_indexes) > MAX_VIOLATIONS
    elif isinstance(exc, (ValidationError, ValueError)):
        code, status_code = "task_import_json_invalid", 422
        message = "Correct the task JSON using the documented fields and indexed errors."
        violations, truncated = task_import_violations(exc)
    else:
        code, status_code = "task_import_source_unavailable", 503
        message = "Task import storage is temporarily unavailable. Retry the same request with its original key."
    return StructuredHTTPException(
        status_code=status_code, detail=code, error_code=code, error_message=message,
        violations=violations, violations_truncated=truncated, retryable=status_code == 503,
    )


@router.post("/projects/{project_id}/task-import-batches", response_model=TaskImportBatchResponse, status_code=201,
             responses={413: {"description": "The JSON exceeds the 8 MiB upload limit."},
                        415: {"description": "Send the task list with Content-Type application/json."}},
             openapi_extra={"x-workstream-action-id": TaskImportBatchAction.IMPORT.value,
                            "parameters": [TASK_IDEMPOTENCY_PARAMETER],
                            "requestBody": {"required": True, "content": {"application/json": {"schema": {
                                "type": "object", "additionalProperties": False, "required": ["tasks"],
                                "properties": {"tasks": {"type": "array", "minItems": 1, "maxItems": 500,
                                    "items": {"$ref": "#/components/schemas/TaskCreate"}}},
                                "example": {"tasks": [{"title": "Verify the sample", "description": "Compare the supplied sample with the guide."}]},
                            }}}}})
async def import_task_batch(
    request: Request, project_id: UUID,
    key: Annotated[UUID, Depends(require_task_command_key)],
    commands: Annotated[TaskImportBatchCommands, Depends(get_task_import_batch_commands)],
) -> TaskImportBatchResponse:
    """Import every JSON row into DRAFT or recover the original immutable result."""
    if request.headers.get("content-type", "").partition(";")[0].strip().lower() != "application/json":
        raise StructuredHTTPException(status_code=415, detail="Expected application/json",
            error_code="task_import_media_type_invalid", error_message="Send the task list as an application/json request.")
    try:
        raw = bytearray()
        async for chunk in request.stream():
            if len(raw) + len(chunk) > TASK_IMPORT_MAXIMUM_BYTES:
                raise TaskImportBatchError("task_import_source_limit_exceeded", 413)
            raw.extend(chunk)
        return await commands.import_upload(project_id, bytes(raw), idempotency_key=key)
    except (TaskImportBatchError, ArtifactStoreError, ValidationError, ValueError) as exc:
        raise task_import_error(exc) from exc


@router.get("/projects/{project_id}/task-import-batches/{batch_id}", response_model=TaskImportBatchStatus,
            dependencies=[Depends(enforce_human_authorization_read)],
            openapi_extra={"x-workstream-action-id": TaskImportBatchAction.READ.value})
async def read_task_batch(
    request: Request, project_id: UUID, batch_id: UUID,
    commands: Annotated[TaskImportBatchCommands, Depends(get_task_import_batch_commands)],
) -> TaskImportBatchStatus:
    """Read native membership and current states under fresh covered-manager authority."""
    from app.core.api_controls import request_ids
    try:
        return await commands.status(project_id, batch_id, request_id=UUID(request_ids(request)[0]))
    except TaskImportBatchError as exc:
        raise task_import_error(exc) from exc


TASK_LOCKED_CONTEXT_DOMAIN_ERROR_RESPONSE_SCHEMA = {
    "$ref": "#/components/schemas/ApiErrorResponse"
}

TASK_LOCKED_CONTEXT_RESPONSES = {
    422: {
        "description": "Locked task context is missing or inconsistent.",
        "content": {
            "application/json": {"schema": TASK_LOCKED_CONTEXT_DOMAIN_ERROR_RESPONSE_SCHEMA}
        },
    }
}


def task_domain_error_response(request: Request, exc: TaskServiceError) -> JSONResponse:
    """Convert a coded domain error into the public API error body."""
    code = getattr(exc, "code")
    details = getattr(exc, "details", None) or {}
    message = {
        "task_locked_context_invalid": "Task locked context is invalid",
    }[code]
    return error_response(
        request,
        status_code=exc.status_code,
        code=code,
        message=message,
        details=details,
        retryable=getattr(exc, "retryable", False),
    )


@router.post(
    "/projects/{project_id}/tasks",
    openapi_extra={"x-workstream-action-id": TaskAuthorityOperation.CREATE.value,
                   "parameters": [TASK_IDEMPOTENCY_PARAMETER]},
    response_model=TaskResponse,
    status_code=201,
)
async def create_task(
    project_id: UUID,
    payload: TaskCreate,
    idempotency_key: Annotated[UUID, Depends(require_task_command_key)],
    commands: Annotated[AuthorizedTaskCommands, Depends(get_task_commands)],
) -> TaskResponse:
    """Create a draft under exact project-manager authority."""
    try:
        return await commands.create_task(project_id, payload, idempotency_key=idempotency_key)
    except TaskServiceError as exc:
        raise task_http_error(exc) from exc


def task_read_error(request: Request, exc: TaskServiceError):
    """Use the same concealment for absent, foreign and denied read resources."""
    if isinstance(exc, TaskNotFound):
        raise StructuredHTTPException(
            status_code=404, detail="Project authorization resource not found",
            error_code="project_authorization_resource_not_found",
            error_message="Project authorization resource not found",
        ) from exc
    if isinstance(exc, TaskLockedContextInvalid):
        return task_domain_error_response(request, exc)
    raise task_http_error(exc) from exc


@router.get(
    "/tasks/{task_id}", response_model=ContributorTaskDetail,
    dependencies=[Depends(enforce_human_authorization_read)],
    openapi_extra={"x-workstream-action-id": TaskAuthorityOperation.READ.value},
)
async def get_task(
    request: Request, task_id: UUID,
    commands: Annotated[AuthorizedTaskCommands, Depends(get_task_commands)],
):
    """Read exact contributor work instructions under live project authority."""
    try:
        return await commands.contributor_detail(task_id)
    except TaskServiceError as exc:
        return task_read_error(request, exc)


@router.get(
    "/projects/{project_id}/tasks/{task_id}", response_model=ManagementTaskDetail,
    responses={200: _EDIT_VERSION_RESPONSE},
    dependencies=[Depends(enforce_human_authorization_read)],
    openapi_extra={"x-workstream-action-id": TaskAuthorityOperation.MANAGEMENT_READ.value},
)
async def get_management_task(
    request: Request, response: Response, project_id: UUID, task_id: UUID,
    commands: Annotated[AuthorizedTaskCommands, Depends(get_task_commands)],
):
    """Read management instructions without requiring policy locks on drafts."""
    try:
        detail = await commands.management_detail(project_id, task_id)
        response.headers["ETag"] = commands.edit_etag(task_id, detail.updated_at)
        return detail
    except TaskServiceError as exc:
        return task_read_error(request, exc)


@router.patch(
    "/projects/{project_id}/tasks/{task_id}", response_model=TaskResponse,
    responses={200: _EDIT_VERSION_RESPONSE, 412: {"description": "Read the task again to obtain its current ETag."}},
    openapi_extra={"x-workstream-action-id": TaskAuthorityOperation.EDIT_DRAFT.value,
                   "parameters": [TASK_IDEMPOTENCY_PARAMETER]},
)
async def edit_draft_task(
    project_id: UUID, task_id: UUID, changes: TaskDraftChanges, request: Request, response: Response,
    if_match: Annotated[str, Header(alias="If-Match", min_length=1, max_length=128, description="Exact ETag from the manager task read.")],
    key: Annotated[UUID, Depends(require_task_command_key)],
    commands: Annotated[AuthorizedTaskCommands, Depends(get_task_commands)],
) -> TaskResponse:
    """Update the supplied instructions of an unlocked draft under current manager authority."""
    if len(request.headers.getlist("If-Match")) != 1:
        raise StructuredHTTPException(status_code=422, detail="Invalid If-Match", error_code="invalid_if_match",
                                      error_message="Send one If-Match header containing the ETag from the task read.")
    try:
        result = await commands.edit_draft(project_id, task_id, changes, if_match=if_match, idempotency_key=key)
        response.headers["ETag"] = commands.edit_etag(task_id, result.updated_at)
        return result
    except TaskServiceError as exc:
        raise task_http_error(exc) from exc


@router.get(
    "/tasks/{task_id}/submission-requirements", response_model=ContributorTaskSubmissionRequirements,
    response_model_exclude_none=True, responses=TASK_LOCKED_CONTEXT_RESPONSES,
    dependencies=[Depends(enforce_human_authorization_read)],
    openapi_extra={"x-workstream-action-id": TaskAuthorityOperation.REQUIREMENTS.value},
)
async def get_task_submission_requirements(
    request: Request, task_id: UUID,
    commands: Annotated[AuthorizedTaskCommands, Depends(get_task_commands)],
):
    """Read contributor requirements from the task's exact historical policy."""
    try:
        return await commands.contributor_requirements(task_id)
    except TaskServiceError as exc:
        return task_read_error(request, exc)


@router.get(
    "/projects/{project_id}/tasks/{task_id}/submission-requirements", response_model=ManagementTaskSubmissionRequirements,
    response_model_exclude_none=True, responses=TASK_LOCKED_CONTEXT_RESPONSES,
    dependencies=[Depends(enforce_human_authorization_read)],
    openapi_extra={"x-workstream-action-id": TaskAuthorityOperation.MANAGEMENT_REQUIREMENTS.value},
)
async def get_management_task_submission_requirements(
    request: Request, project_id: UUID, task_id: UUID,
    commands: Annotated[AuthorizedTaskCommands, Depends(get_task_commands)],
):
    """Read exact management requirements under a covering Manager grant."""
    try:
        return await commands.management_requirements(project_id, task_id)
    except TaskServiceError as exc:
        return task_read_error(request, exc)


@router.get(
    "/projects/{project_id}/tasks/{task_id}/locked-context", response_model=ManagementTaskLockedContext,
    response_model_exclude_none=True, responses=TASK_LOCKED_CONTEXT_RESPONSES,
    dependencies=[Depends(enforce_human_authorization_read)],
    openapi_extra={"x-workstream-action-id": TaskAuthorityOperation.MANAGEMENT_LOCKED_CONTEXT.value},
)
async def get_management_task_locked_context(
    request: Request, project_id: UUID, task_id: UUID,
    commands: Annotated[AuthorizedTaskCommands, Depends(get_task_commands)],
):
    """Read original locked policy provenance under exact management authority."""
    try:
        return await commands.management_locked_context(project_id, task_id)
    except TaskServiceError as exc:
        return task_read_error(request, exc)


@router.get(
    "/operations/projects/{project_id}/tasks/{task_id}/locked-context", response_model=OperationalTaskLockedContext,
    response_model_exclude_none=True, responses=TASK_LOCKED_CONTEXT_RESPONSES,
    dependencies=[Depends(enforce_human_authorization_read)],
    openapi_extra={"x-workstream-action-id": TaskAuthorityOperation.OPERATIONAL_LOCKED_CONTEXT.value},
)
async def get_operational_task_locked_context(
    request: Request, project_id: UUID, task_id: UUID,
    commands: Annotated[AuthorizedTaskCommands, Depends(get_task_commands)],
):
    """Read original locked policy provenance under exact operational authority."""
    try:
        return await commands.operational_locked_context(project_id, task_id)
    except TaskServiceError as exc:
        return task_read_error(request, exc)


@router.get(
    "/audit/projects/{project_id}/tasks/{task_id}/locked-context", response_model=AuditTaskLockedContext,
    response_model_exclude_none=True, responses=TASK_LOCKED_CONTEXT_RESPONSES,
    dependencies=[Depends(enforce_human_authorization_read)],
    openapi_extra={"x-workstream-action-id": TaskAuthorityOperation.AUDIT_LOCKED_CONTEXT.value},
)
async def get_audit_task_locked_context(
    request: Request, project_id: UUID, task_id: UUID,
    commands: Annotated[AuthorizedTaskCommands, Depends(get_task_commands)],
):
    """Read original locked policy provenance under exact audit authority."""
    try:
        return await commands.audit_locked_context(project_id, task_id)
    except TaskServiceError as exc:
        return task_read_error(request, exc)


@router.post(
    "/projects/{project_id}/tasks/{task_id}/publish",
    openapi_extra={"x-workstream-action-id": TaskAuthorityOperation.PUBLISH.value,
                   "parameters": [TASK_IDEMPOTENCY_PARAMETER]},
    response_model=TaskResponse,
)
async def publish_task(
    project_id: UUID, task_id: UUID,
    idempotency_key: Annotated[UUID, Depends(require_task_command_key)],
    commands: Annotated[AuthorizedTaskCommands, Depends(get_task_commands)],
    payload: TaskTransitionRequest | None = None,
) -> TaskResponse:
    """Check the draft, lock its approved policies and make it available to claim."""
    try:
        return await commands.publish(project_id, task_id, payload.reason if payload else None, idempotency_key=idempotency_key)
    except TaskServiceError as exc:
        raise task_http_error(exc) from exc


@router.post(
    "/projects/{project_id}/tasks/{task_id}/revision-context/repair",
    openapi_extra={"x-workstream-action-id": TaskAuthorityOperation.REVISION_REPAIR.value,
                   "parameters": [TASK_IDEMPOTENCY_PARAMETER]},
    response_model=ContributorRevisionContext,
)
async def repair_task_revision_context(
    project_id: UUID,
    task_id: UUID,
    payload: TaskRevisionRepairRequest,
    idempotency_key: Annotated[UUID, Depends(require_task_command_key)],
    commands: Annotated[AuthorizedTaskCommands, Depends(get_task_commands)],
) -> ContributorRevisionContext:
    """Repair the current frozen revision context under fresh PM authority."""
    try:
        return await commands.repair_revision_context(
            project_id, task_id, payload, idempotency_key=idempotency_key,
        )
    except TaskServiceError as exc:
        raise task_http_error(exc) from exc


TASK_EVIDENCE_CURSOR_LIMIT = 512


def task_evidence_request(
    project_id: UUID, task_id: UUID,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    cursor: Annotated[str | None, Query(description="JSON next_cursor position from the previous page")] = None,
) -> AuditTaskEvidenceRequest:
    """Bound untrusted cursor characters and scope before any TASK operation."""
    try:
        after = None
        if cursor is not None:
            if len(cursor) > TASK_EVIDENCE_CURSOR_LIMIT:
                raise ValueError("cursor too large")
            # Preserve pairs so duplicate keys cannot silently overwrite scope.
            pairs = json.loads(cursor, object_pairs_hook=list)
            if (not isinstance(pairs, list) or len(pairs) != 4
                    or any(not isinstance(pair, tuple) or len(pair) != 2
                           or not all(isinstance(value, str) for value in pair) for pair in pairs)
                    or {pair[0] for pair in pairs} != {"project_id", "task_id", "created_at", "event_id"}):
                raise ValueError("cursor shape invalid")
            values = dict(pairs)
            after = TaskEvidenceCursor(UUID(values["project_id"]), UUID(values["task_id"]),
                                       datetime.fromisoformat(values["created_at"]), UUID(values["event_id"]))
        return AuditTaskEvidenceRequest(project_id, task_id, limit, after)
    except (ValueError, TypeError, RecursionError):
        message = "Use the cursor returned by this task's previous evidence page without changing it."
        raise StructuredHTTPException(
            status_code=422, detail="task_evidence_cursor_invalid",
            error_code="task_evidence_cursor_invalid", error_message=message,
            violations=(ApiViolation(path=("query", "cursor"), code="invalid_cursor", message=message),),
        ) from None


@router.get(
    "/audit/projects/{project_id}/tasks/{task_id}/evidence", response_model=AuditTaskEvidencePage,
    dependencies=[Depends(enforce_human_authorization_read)],
    openapi_extra={"x-workstream-action-id": TaskAuthorityOperation.AUDIT_EVIDENCE.value},
)
async def get_task_evidence(
    request: Request,
    query: Annotated[AuditTaskEvidenceRequest, Depends(task_evidence_request)],
    commands: Annotated[AuthorizedTaskCommands, Depends(get_task_commands)],
) -> AuditTaskEvidencePage:
    """Inspect fixed lifecycle evidence under current covered Audit Authority."""
    try:
        return await commands.audit_evidence(query)
    except TaskServiceError as exc:
        return task_read_error(request, exc)


@router.post(
    "/tasks/{task_id}/claim", response_model=TaskClaimResponse,
    openapi_extra={"x-workstream-action-id": TaskAuthorityOperation.CLAIM.value,
                   "parameters": [TASK_IDEMPOTENCY_PARAMETER]},
)
async def claim_task(
    task_id: UUID,
    idempotency_key: Annotated[UUID, Depends(require_task_command_key)],
    commands: Annotated[AuthorizedTaskCommands, Depends(get_task_commands)],
    payload: TaskTransitionRequest | None = None,
) -> TaskClaimResponse:
    """Claim ready work and atomically enter in_progress with started_at=assigned_at."""
    try:
        result = await commands.claim(task_id, payload.reason if payload else None, idempotency_key=idempotency_key)
        return TaskClaimResponse.model_validate(result)
    except TaskServiceError as exc:
        raise task_http_error(exc) from exc


@router.post(
    "/tasks/{task_id}/skip", response_model=TaskClaimResponse,
    openapi_extra={"x-workstream-action-id": TaskAuthorityOperation.SKIP.value,
                   "parameters": [TASK_IDEMPOTENCY_PARAMETER]},
)
async def skip_task(
    task_id: UUID,
    idempotency_key: Annotated[UUID, Depends(require_task_command_key)],
    commands: Annotated[AuthorizedTaskCommands, Depends(get_task_commands)],
    payload: TaskTransitionRequest | None = None,
) -> TaskClaimResponse:
    """Voluntarily skip an active unsubmitted task assignment and return the task to ready."""
    try:
        result = await commands.skip(task_id, payload.reason if payload else None, idempotency_key=idempotency_key)
        return TaskClaimResponse.model_validate(result)
    except TaskServiceError as exc:
        raise task_http_error(exc) from exc


@router.get(
    "/tasks/{task_id}/work-context", response_model=ContributorTaskWorkContext,
    openapi_extra={"x-workstream-action-id": TaskAuthorityOperation.WORK_CONTEXT.value},
    responses=TASK_LOCKED_CONTEXT_RESPONSES,
)
async def get_task_work_context(
    request: Request,
    task_id: UUID,
    commands: Annotated[AuthorizedTaskCommands, Depends(get_task_commands)],
) -> ContributorTaskWorkContext | JSONResponse:
    """Read the contributor’s task instructions, locked guide documents and applicable revision context."""
    try:
        return await commands.contributor_work_context(task_id)
    except TaskGuideUnavailable as exc:
        raise guide_integrity_error() from exc
    except TaskServiceError as exc:
        if isinstance(exc, TaskLockedContextInvalid):
            return task_domain_error_response(request, exc)
        raise task_http_error(exc) from exc


def guide_integrity_error() -> StructuredHTTPException:
    """Return a bounded error without original bytes or provider coordinates."""
    return StructuredHTTPException(
        status_code=503, detail="Guide document integrity unavailable",
        error_code="guide_document_integrity_unavailable",
        error_message="Guide document integrity unavailable", retryable=False,
    )


async def verified_task_guide(
    task_id: UUID, document_id: UUID,
    commands: Annotated[AuthorizedTaskCommands, Depends(get_task_commands)],
) -> AsyncIterator[VerifiedTaskGuideRead]:
    try:
        async with commands.contributor_guide_document(task_id, document_id) as read:
            yield read
    except TaskGuideUnavailable as exc:
        raise guide_integrity_error() from exc
    except TaskServiceError as exc:
        raise task_http_error(exc) from exc


@router.get(
    "/tasks/{task_id}/guide/documents/{document_id}/content",
    response_class=StreamingResponse,
    openapi_extra={"x-workstream-action-id": TaskAuthorityOperation.GUIDE_READ.value},
    responses={200: {"description": "Exact verified locked original", "content": {
        "application/pdf": {"schema": {"type": "string", "format": "binary"}},
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document": {"schema": {"type": "string", "format": "binary"}},
        "application/vnd.openxmlformats-officedocument.presentationml.presentation": {"schema": {"type": "string", "format": "binary"}},
        "text/markdown": {"schema": {"type": "string", "format": "binary"}},
    }}},
)
async def get_task_guide_document(read: Annotated[VerifiedTaskGuideRead, Depends(verified_task_guide)]) -> StreamingResponse:
    """Serve only the authorized, completely verified locked original."""
    return StreamingResponse(read.stream, media_type=read.document.media_type, headers={
        "Content-Length": str(read.document.byte_count),
        "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff",
        "Content-Disposition": f'attachment; filename="{read.document.document_id}"',
    })


@router.get(
    "/projects/{project_id}/tasks/{task_id}/work-context", response_model=ManagementTaskWorkContext,
    openapi_extra={"x-workstream-action-id": TaskAuthorityOperation.MANAGEMENT_WORK_CONTEXT.value},
    responses=TASK_LOCKED_CONTEXT_RESPONSES,
)
async def get_management_task_work_context(
    request: Request,
    project_id: UUID,
    task_id: UUID,
    commands: Annotated[AuthorizedTaskCommands, Depends(get_task_commands)],
) -> ManagementTaskWorkContext | JSONResponse:
    """Read the manager’s view of the task instructions and the project guide and policies locked for it."""
    try:
        return await commands.management_work_context(project_id, task_id)
    except TaskServiceError as exc:
        if isinstance(exc, TaskLockedContextInvalid):
            return task_domain_error_response(request, exc)
        raise task_http_error(exc) from exc


@router.get("/tasks/{task_id}/submissions", response_model=ContributorSubmissionHistoryPage,
    dependencies=[Depends(enforce_human_authorization_read)],
    openapi_extra={"x-workstream-action-id": "task.submission.list"},
)
async def read_contributor_submissions(
    task_id: UUID,
    history: Annotated[HistoryReadOperation, Depends(get_history_reads)],
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    cursor: Annotated[str | None, Query(max_length=1024)] = None,
) -> ContributorSubmissionHistoryPage:
    """Read retained submissions under fresh contributor authority."""
    return await history.read(
        "submissions", task_id, limit=limit, cursor=cursor,
    )


@router.get("/projects/{project_id}/tasks/{task_id}/submissions", response_model=ManagementSubmissionHistoryPage,
    dependencies=[Depends(enforce_human_authorization_read)],
    openapi_extra={"x-workstream-action-id": "project.task.submission.list"},
)
async def read_management_submissions(
    task_id: UUID,
    project_id: UUID,
    history: Annotated[HistoryReadOperation, Depends(get_history_reads)],
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    cursor: Annotated[str | None, Query(max_length=1024)] = None,
) -> ManagementSubmissionHistoryPage:
    """Read retained submissions under fresh management authority."""
    return await history.read(
        "submissions", task_id, project_id=project_id, limit=limit, cursor=cursor,
    )


@router.get("/submissions/{submission_id}", response_model=ContributorSubmissionHistory,
    dependencies=[Depends(enforce_human_authorization_read)],
    openapi_extra={"x-workstream-action-id": "submission.read"},
)
async def read_contributor_submission(
    submission_id: UUID,
    history: Annotated[HistoryReadOperation, Depends(get_history_reads)],
) -> ContributorSubmissionHistory:
    """Read retained submission under fresh contributor authority."""
    return await history.read(
        "submission", submission_id,
    )


@router.get("/projects/{project_id}/submissions/{submission_id}", response_model=ManagementSubmissionHistory,
    dependencies=[Depends(enforce_human_authorization_read)],
    openapi_extra={"x-workstream-action-id": "project.submission.read"},
)
async def read_management_submission(
    submission_id: UUID,
    project_id: UUID,
    history: Annotated[HistoryReadOperation, Depends(get_history_reads)],
) -> ManagementSubmissionHistory:
    """Read retained submission under fresh management authority."""
    return await history.read(
        "submission", submission_id, project_id=project_id,
    )
