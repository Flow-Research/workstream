"""Compose exact AUTH decisions with TASK's existing bounded queue projections."""

from datetime import UTC
from functools import partial
from typing import Annotated
from uuid import UUID

from pydantic import AwareDatetime

from fastapi import APIRouter, Depends, Query
from app.core.api_controls import StructuredHTTPException, invalid_page_cursor
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.tasks.repository import TaskRepository
from app.adapters.tasks import contributor_task_repository
from app.api.deps.authorization import (
    enforce_human_authorization_read, get_task_queue_authorization,
)
from app.db.session import get_db_session
from app.modules.authorization.api.task_queues import (
    READY_QUEUE_ACTION, MANAGEMENT_QUEUE_ACTION, OPERATIONAL_QUEUE_ACTION,
    TaskQueueReadAuthorizationPort, TaskQueueReadRequest, TaskQueuePosition,
    TaskQueueCursorInvalid, TaskQueueReadUnavailable,
)
from app.modules.tasks.api import TaskQueueCursor, TaskQueueFilters, TaskQueueRequest, TaskStatus
from app.modules.tasks.schemas import (
    ContributorTaskQueueResponse, ManagementTaskQueueResponse, OperationalTaskQueueResponse,
)

router = APIRouter(tags=["tasks"], dependencies=[Depends(enforce_human_authorization_read)])
Authority = Annotated[TaskQueueReadAuthorizationPort, Depends(get_task_queue_authorization)]
Session = Annotated[AsyncSession, Depends(get_db_session)]
PageLimit = Annotated[int, Query(ge=1, le=100, description="Maximum number of tasks to return (1-100).")]
PageCursor = Annotated[str | None, Query(min_length=1, max_length=512, description="Opaque pagination cursor from the previous page's next_cursor.")]


async def _page(project_id, limit, cursor, authority, session, action, read, response_type, filters=()):
    """Commit only after live authority, bounded projection and JSON validation."""
    query = TaskQueueReadRequest(action, project_id, limit, cursor, filters)
    try:
        position = await authority.authorize_and_decode(query)
    except TaskQueueCursorInvalid as exc:
        raise invalid_page_cursor("task_queue_cursor_invalid") from exc
    except TaskQueueReadUnavailable as exc:
        raise StructuredHTTPException(
            status_code=503,
            detail="task_queue_unavailable",
            error_code="task_queue_unavailable",
            error_message="Task queue is temporarily unavailable.",
            retryable=True,
        ) from exc
    after = None if position is None else TaskQueueCursor(project_id, position.created_at, position.task_id)
    page = await read(TaskQueueRequest(project_id, limit, after))
    next_cursor = None if page.next_cursor is None else authority.encode(
        query, TaskQueuePosition(page.next_cursor.created_at, page.next_cursor.task_id),
    )
    response = response_type(project_id=page.project_id, items=page.items, next_cursor=next_cursor)
    response.model_dump(mode="json")
    await session.commit()
    return response


@router.get(
    "/projects/{project_id}/tasks/ready", response_model=ContributorTaskQueueResponse,
    openapi_extra={"x-workstream-action-id": READY_QUEUE_ACTION},
)
async def ready_tasks(
    project_id: UUID, authority: Authority, session: Session,
    limit: PageLimit = 50, cursor: PageCursor = None,
) -> ContributorTaskQueueResponse:
    """List ready work for an active exact-project Submitter or Reviewer."""
    return await _page(
        project_id, limit, cursor, authority, session, READY_QUEUE_ACTION,
        contributor_task_repository(session).read_ready_tasks, ContributorTaskQueueResponse,
    )


@router.get(
    "/projects/{project_id}/tasks", response_model=ManagementTaskQueueResponse,
    openapi_extra={"x-workstream-action-id": MANAGEMENT_QUEUE_ACTION},
)
async def management_tasks(
    project_id: UUID, authority: Authority, session: Session,
    limit: PageLimit = 50, cursor: PageCursor = None,
    status: TaskStatus | None = None, assignee_actor_id: UUID | None = None,
    import_batch_id: UUID | None = None, updated_since: AwareDatetime | None = None,
) -> ManagementTaskQueueResponse:
    """List project planning fields for a covering Project Manager, optionally filtered."""
    filters = TaskQueueFilters(status, assignee_actor_id, import_batch_id, updated_since)
    return await _page(
        project_id, limit, cursor, authority, session, MANAGEMENT_QUEUE_ACTION,
        partial(TaskRepository(session).read_management_tasks, filters=filters), ManagementTaskQueueResponse,
        filters=tuple((name, value) for name, value in (
            ("assignee_actor_id", None if assignee_actor_id is None else str(assignee_actor_id)),
            ("import_batch_id", None if import_batch_id is None else str(import_batch_id)),
            ("status", status),
            ("updated_since", None if updated_since is None
             else updated_since.astimezone(UTC).isoformat(timespec="microseconds")),
        ) if value is not None),
    )


@router.get(
    "/operations/projects/{project_id}/tasks", response_model=OperationalTaskQueueResponse,
    openapi_extra={"x-workstream-action-id": OPERATIONAL_QUEUE_ACTION},
)
async def operational_tasks(
    project_id: UUID, authority: Authority, session: Session,
    limit: PageLimit = 50, cursor: PageCursor = None,
) -> OperationalTaskQueueResponse:
    """List only project task status facts for a system Operator."""
    return await _page(
        project_id, limit, cursor, authority, session, OPERATIONAL_QUEUE_ACTION,
        TaskRepository(session).read_operational_tasks, OperationalTaskQueueResponse,
    )
