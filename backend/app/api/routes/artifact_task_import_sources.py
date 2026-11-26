"""Project Manager reads of original bulk task uploads."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse

from app.adapters.artifacts import get_task_import_source_reads
from app.api.deps.authorization import enforce_human_authorization_read
from app.core.api_controls import StructuredHTTPException
from app.interfaces.artifacts import ArtifactStoreError
from app.modules.artifacts.api.task_import_source import (
    TaskImportSourceAction, TaskImportSourceReadPort, TaskImportSourceResponse,
    TaskImportSourceError,
)


router = APIRouter(prefix="/projects/{project_id}/task-import-sources", tags=["task-import-sources"])


def _http_error(exc: TaskImportSourceError | ArtifactStoreError) -> StructuredHTTPException:
    if isinstance(exc, TaskImportSourceError):
        status, code = exc.status_code, exc.code
    else:
        status, code = 503, "task_import_source_unavailable"
    message = {
        "task_import_source_not_found": "The task import source could not be found in this project.",
        "task_import_source_unverified": "The upload has not been verified. Check its status before downloading.",
        "task_import_source_custody_invalid": "The stored upload could not be verified. Contact your operator.",
    }.get(code, "The task import source is unavailable. Try reading it again later.")
    return StructuredHTTPException(
        status_code=status, detail=code, error_code=code, error_message=message, retryable=status == 503,
    )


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
        raise _http_error(exc) from exc


async def verified_import_source(
    project_id: UUID, source_id: UUID,
    commands: Annotated[TaskImportSourceReadPort, Depends(get_task_import_source_reads)],
):
    try:
        async with commands.open(project_id, source_id) as read:
            yield read
    except (TaskImportSourceError, ArtifactStoreError) as exc:
        raise _http_error(exc) from exc


@router.get("/{source_id}/content", dependencies=[Depends(enforce_human_authorization_read)],
            openapi_extra={"x-workstream-action-id": TaskImportSourceAction.READ.value},
            responses={200: {"content": {"application/json": {"schema": {"type": "object"}}}}})
async def read_task_import_source(read: Annotated[object, Depends(verified_import_source)]):
    """Deliver previously verified scratch bytes with private, non-cacheable headers."""
    return StreamingResponse(read.stream, media_type="application/json", headers={
        "Content-Length": str(read.source.byte_count), "Cache-Control": "private, no-store",
        "X-Content-Type-Options": "nosniff", "Content-Disposition": f'attachment; filename="{read.source.source_id}.json"',
    })
