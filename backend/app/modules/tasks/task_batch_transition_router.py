"""Atomic project-scoped batch publication."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request

from app.modules.tasks.api.task_input import TaskTransitionRequest
from app.api.deps.task_batch_transitions import get_task_batch_transition_commands
from app.core.api_controls import StructuredHTTPException, parse_idempotency_key
from app.modules.tasks.api.authorization import TaskAuthorityOperation
from app.modules.tasks.api.task_batch_transition import (
    TaskBatchTransitionPort, TaskBatchTransitionResponse,
)
from app.modules.tasks.api.task_import_membership import TaskImportBatchError
from app.core.api_validation import ApiViolation, MAX_VIOLATIONS
from app.modules.tasks.task_batch_transitions import TaskBatchPublicationError
from app.modules.tasks.http_errors import task_http_error
from app.modules.tasks.service import TaskServiceError

router = APIRouter(tags=["tasks"])
_KEY_PARAMETER = {"name": "Idempotency-Key", "in": "header", "required": True,
                  "schema": {"type": "string", "format": "uuid"}}


def require_batch_transition_key(request: Request) -> UUID:
    """Require one exact caller retry UUID before resolving a mutating actor."""
    values = request.headers.getlist("Idempotency-Key")
    return parse_idempotency_key(values[0] if len(values) == 1 else "")


def _error(exc: TaskImportBatchError | TaskServiceError) -> StructuredHTTPException:
    if isinstance(exc, TaskBatchPublicationError):
        violations = [
            ApiViolation(path=("batch", "tasks", index, field), code=failure.code,
                         message="Only unassigned draft tasks can be published." if field == "status"
                         else "Edit this field on the draft before publishing.")
            for index, failure in exc.failures for field in (getattr(failure, "fields", ()) or ("status",))
        ]
        return StructuredHTTPException(status_code=exc.status_code, detail=exc.code, error_code=exc.code,
            error_message=exc.message, violations=tuple(violations[:MAX_VIOLATIONS]),
            violations_truncated=len(violations) > MAX_VIOLATIONS)
    if isinstance(exc, TaskServiceError):
        return task_http_error(exc)
    code = exc.code
    return StructuredHTTPException(
        status_code=exc.status_code, detail=code, error_code=code,
        error_message=exc.message, retryable=getattr(exc, "retryable", False),
    )


@router.post(
    "/projects/{project_id}/task-import-batches/{batch_id}/publish",
    response_model=TaskBatchTransitionResponse,
    openapi_extra={"x-workstream-action-id": TaskAuthorityOperation.PUBLISH.value,
                   "parameters": [_KEY_PARAMETER]},
)
async def publish_task_batch(
    project_id: UUID, batch_id: UUID,
    key: Annotated[UUID, Depends(require_batch_transition_key)],
    commands: Annotated[TaskBatchTransitionPort, Depends(get_task_batch_transition_commands)],
    payload: TaskTransitionRequest | None = None,
) -> TaskBatchTransitionResponse:
    """Validate and publish every draft in this batch in a single transaction."""
    try:
        return await commands.publish(project_id, batch_id, payload.reason if payload else None, idempotency_key=key)
    except (TaskImportBatchError, TaskServiceError) as exc:
        raise _error(exc) from exc
