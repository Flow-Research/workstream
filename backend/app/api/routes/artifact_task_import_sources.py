"""Project Manager reads of original bulk task uploads."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse

from app.adapters.artifacts import get_task_import_source_reads
from app.api.deps.authorization import enforce_human_authorization_read
from app.api.task_import import task_import_source_error
from app.interfaces.artifacts import ArtifactStoreError
from app.modules.artifacts.api.task_import_source import (
    TaskImportSourceAction, TaskImportSourceReadPort, TaskImportSourceResponse,
    TaskImportSourceError,
)


router = APIRouter(prefix="/projects/{project_id}/task-import-sources", tags=["task-import-sources"])


@router.get("/{source_id}", response_model=TaskImportSourceResponse,
            dependencies=[Depends(enforce_human_authorization_read)],
            openapi_extra={"x-workstream-action-id": TaskImportSourceAction.READ.value})
async def get_task_import_source(
    project_id: UUID, source_id: UUID,
    commands: Annotated[TaskImportSourceReadPort, Depends(get_task_import_source_reads)],
) -> TaskImportSourceResponse:
    """Read original commitments and storage status with concealed selector denials."""
    try:
        return await commands.status(project_id, source_id)
    except TaskImportSourceError as exc:
        raise task_import_source_error(exc) from exc


async def verified_import_source(
    project_id: UUID, source_id: UUID,
    commands: Annotated[TaskImportSourceReadPort, Depends(get_task_import_source_reads)],
):
    try:
        async with commands.open(project_id, source_id) as read:
            yield read
    except TaskImportSourceError as exc:
        raise task_import_source_error(exc) from exc
    except ArtifactStoreError as exc:
        raise task_import_source_error(TaskImportSourceError("task_import_source_bytes_unavailable", 503)) from exc


@router.get("/{source_id}/content", dependencies=[Depends(enforce_human_authorization_read)],
            openapi_extra={"x-workstream-action-id": TaskImportSourceAction.READ.value},
            responses={200: {"content": {"application/json": {"schema": {"type": "object"}}}}})
async def read_task_import_source(read: Annotated[object, Depends(verified_import_source)]):
    """Deliver previously verified scratch bytes with private, non-cacheable headers."""
    return StreamingResponse(read.stream, media_type="application/json", headers={
        "Content-Length": str(read.source.byte_count), "Cache-Control": "private, no-store",
        "X-Content-Type-Options": "nosniff", "Content-Disposition": f'attachment; filename="{read.source.source_id}.json"',
    })
