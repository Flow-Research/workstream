"""FastAPI routes for project and guide lifecycle operations."""

from __future__ import annotations

import logging
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Request, status
from app.core.api_controls import StructuredHTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.artifacts import (
    get_guide_artifact_ingest_command, get_guide_artifact_prepared_authorization,
    get_artifact_internal_authority, GuideArtifactPreparedAuthorization, ArtifactInternalAuthority,
)
from app.modules.projects.document_upload import ProjectGuideDocumentUploadTargets
from app.api.deps.authorization import (
    enforce_human_authorization_read,
    get_authorization_service,
)
from app.core.api_controls import ApiErrorResponse, require_idempotency_key
from app.db.session import get_db_session
from app.interfaces.artifacts import ArtifactLimitExceededError, ArtifactInputMismatchError, ArtifactStoreError
from app.interfaces.artifact_operations import (
    GuideArtifactIngestCommand,
)
from app.modules.artifacts.authorization import get_artifact_authorization_context
from app.modules.artifacts.schemas import ArtifactAuthorityDeniedError
from app.modules.artifacts.service import ArtifactAdmissionRelationshipError, ArtifactAdmissionConflictError
from app.modules.projects.schemas import (
    ActiveGuideReadResponse,
    EffectiveProjectSubmissionArtifactPolicyResponse,
    GuideArtifactIngestResponse,
    GuideSufficiencyReportResponse,
    PreSubmitCheckerPolicySummaryResponse,
    ContributorProjectResponse,
    ProjectResponse,
    ProjectSetupRunResponse,
    SubmissionArtifactPolicyResponse,
)
from app.modules.projects.service import ProjectService, ProjectServiceError
from app.modules.projects.guide_mutation_router import (
    guide_authorization_actor,
)
from app.modules.actors.service import ResolvedActor
from app.modules.projects.authorization_reads import (
    authorize_project_active_guide_read,
    authorize_project_diagnostic_read,
    authorize_project_policy_read,
)
from app.modules.projects.api.guide_documents import DOCUMENT_EXTENSIONS
from app.modules.projects.repository import ProjectRepository
from app.modules.projects.guide_compilation.diagnostics import compilation_setup_response
from app.modules.authorization.catalogue import ActionId
from app.modules.authorization.kernel import AuthorizationService
from app.modules.authorization.api import authorization_resource_selector_id
from app.modules.authorization.runtime import (
    MatchedAuthorityKind,
    ProjectReadResourceContext,
)

LOGGER = logging.getLogger(__name__)
router = APIRouter(prefix="/projects", tags=["projects"])


def project_http_error(exc: ProjectServiceError) -> StructuredHTTPException:
    """Convert a service-layer project error into a structured HTTP error."""
    detail = str(exc)
    return StructuredHTTPException(
        status_code=exc.status_code,
        detail=detail,
        error_code="invalid_request" if exc.status_code in (400, 422) else "project_error",
        error_message=detail or "Project request failed.",
    )












@router.get(
    "/{project_id}",
    response_model=ProjectResponse | ContributorProjectResponse,
    openapi_extra={"x-workstream-action-id": ActionId.PROJECT_READ.value},
    dependencies=[Depends(enforce_human_authorization_read)],
)
async def get_project(
    project_id: str,
    authorization: Annotated[AuthorizationService, Depends(get_authorization_service)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> ProjectResponse | ContributorProjectResponse:
    """Return one project by id."""
    try:
        service = ProjectService(session)
        project = await service.find_project(project_id)
        project_uuid = (
            UUID(project.id)
            if project is not None
            else authorization_resource_selector_id("project", project_id)
        )
        decision = await authorization.require(
            ActionId.PROJECT_READ,
            ProjectReadResourceContext(
                resource_type="project",
                resource_id=project_uuid,
                scope_project_id=project_uuid,
                project_exists=project is not None,
                project_status=project.status if project is not None else None,
            ),
        )
        if project is None:
            raise RuntimeError("missing project authorization unexpectedly allowed")
        response = service.project_identity_response(
            project,
            contributor_only=(
                decision.matched_authority_kind is MatchedAuthorityKind.PROJECT_ROLE_GRANT
            ),
        )
        await session.commit()
        return response
    except ProjectServiceError as exc:
        raise project_http_error(exc) from exc


async def guide_upload_context(
    key: Annotated[UUID, Depends(require_idempotency_key)],
    request: Request,
    resolved: Annotated[ResolvedActor, Depends(guide_authorization_actor)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
):
    """Reuse the key-gated actor dependency before composing ingest context."""
    return key, await get_artifact_authorization_context(request, resolved, session)


def guide_document_upload_command(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    authority: Annotated[GuideArtifactPreparedAuthorization, Depends(get_guide_artifact_prepared_authorization)],
    internal_authority: Annotated[ArtifactInternalAuthority, Depends(get_artifact_internal_authority)],
) -> GuideArtifactIngestCommand:
    """Compose the PROJECTS-owned selector lookup with the existing ART command."""
    return get_guide_artifact_ingest_command(
        request, session, authority, internal_authority, ProjectGuideDocumentUploadTargets(session),
    )


@router.post(
    "/{project_id}/guides/{guide_id}/documents/{document_id}/content",
    response_model=GuideArtifactIngestResponse,
    status_code=status.HTTP_202_ACCEPTED,
    openapi_extra={
        "x-workstream-action-id": ActionId.ARTIFACT_GUIDE_SOURCE_INGEST.value,
        "requestBody": {"required": True, "content": {
            media_type: {"schema": {"type": "string", "format": "binary"}}
            for media_type in DOCUMENT_EXTENSIONS
        }},
    },
    responses={404: {"model": ApiErrorResponse, "description": "Document unavailable"},
               409: {"model": ApiErrorResponse, "description": "Upload conflicts with committed document"},
               413: {"model": ApiErrorResponse, "description": "Document exceeds configured byte limit"},
               422: {"model": ApiErrorResponse, "description": "Invalid upload metadata or bytes"},
               503: {"model": ApiErrorResponse, "description": "Artifact storage unavailable"}},
)
async def upload_guide_document(
    project_id: UUID,
    guide_id: UUID,
    document_id: UUID,
    request: Request,
    authorization: Annotated[tuple, Depends(guide_upload_context)],
    ingest: Annotated[GuideArtifactIngestCommand, Depends(guide_document_upload_command)],
    content_type: Annotated[str, Header(alias="Content-Type", min_length=1)],
    content_length: Annotated[int | None, Header(alias="Content-Length", ge=0)] = None,
) -> GuideArtifactIngestResponse:
    """Store one declared original without requesting guide compilation."""
    key, context = authorization
    try:
        result = await ingest.ingest(
            authorization_context=context, project_id=project_id, guide_id=guide_id,
            source_item_id=document_id, idempotency_key=key,
            content_type=content_type.partition(";")[0].strip().lower(),
            content_length=content_length,
            byte_source=request.stream(),
        )
    except (ArtifactAdmissionRelationshipError, ArtifactAuthorityDeniedError) as exc:
        raise StructuredHTTPException(
            status_code=404,
            detail="Guide document not found",
            error_code="guide_document_not_found",
            error_message="Guide document not found.",
        ) from exc
    except ArtifactAdmissionConflictError as exc:
        raise StructuredHTTPException(
            status_code=409,
            detail="Guide document upload conflicts",
            error_code="guide_document_conflict",
            error_message="Guide document upload conflicts with existing custody.",
        ) from exc
    except ArtifactLimitExceededError as exc:
        raise StructuredHTTPException(
            status_code=413,
            detail="Guide document exceeds byte limit",
            error_code="guide_document_too_large",
            error_message="Guide document exceeds the maximum permitted byte limit.",
        ) from exc
    except ArtifactInputMismatchError as exc:
        raise StructuredHTTPException(
            status_code=422,
            detail="Invalid guide document bytes",
            error_code="guide_document_invalid",
            error_message="Guide document bytes or Content-Type do not match the declared document.",
        ) from exc
    except ArtifactStoreError as exc:
        raise StructuredHTTPException(
            status_code=503,
            detail="Guide document storage unavailable",
            error_code="guide_document_storage_unavailable",
            error_message="Guide document storage is temporarily unavailable.",
            retryable=True,
        ) from exc
    return GuideArtifactIngestResponse(
        document_id=document_id, sha256=result.sha256, byte_count=result.byte_count,
        status=result.status, replayed=result.replayed,
    )


@router.get(
    "/{project_id}/guides/{guide_id}/setup-runs/latest",
    response_model=ProjectSetupRunResponse,
    openapi_extra={"x-workstream-action-id": ActionId.PROJECT_SETUP_RUN_READ.value},
    dependencies=[Depends(enforce_human_authorization_read)],
)
async def get_latest_project_setup_run(
    project_id: str,
    guide_id: str,
    authorization: Annotated[AuthorizationService, Depends(get_authorization_service)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> ProjectSetupRunResponse:
    """Return the latest project-guide setup run and its bounded compilation lineage."""
    run = await authorize_project_diagnostic_read(
        authorization=authorization,
        repository=ProjectRepository(session),
        action_id=ActionId.PROJECT_SETUP_RUN_READ,
        project_id=project_id,
        guide_id=guide_id,
    )
    response = await compilation_setup_response(session, run)
    await session.commit()
    return response


@router.get(
    "/{project_id}/guides/{guide_id}/sufficiency-reports",
    response_model=list[GuideSufficiencyReportResponse],
    openapi_extra={"x-workstream-action-id": ActionId.PROJECT_GUIDE_SUFFICIENCY_REPORT_LIST.value},
    dependencies=[Depends(enforce_human_authorization_read)],
)
async def list_guide_sufficiency_reports(
    project_id: str,
    guide_id: str,
    authorization: Annotated[AuthorizationService, Depends(get_authorization_service)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> list[GuideSufficiencyReportResponse]:
    """List guide sufficiency reports for one project guide."""
    reports = await authorize_project_diagnostic_read(
        authorization=authorization,
        repository=ProjectRepository(session),
        action_id=ActionId.PROJECT_GUIDE_SUFFICIENCY_REPORT_LIST,
        project_id=project_id,
        guide_id=guide_id,
    )
    response = [GuideSufficiencyReportResponse.model_validate(report) for report in reports]
    await session.commit()
    return response


@router.get(
    "/{project_id}/guides/{guide_id}/sufficiency-reports/{report_id}",
    response_model=GuideSufficiencyReportResponse,
    openapi_extra={"x-workstream-action-id": ActionId.PROJECT_GUIDE_SUFFICIENCY_REPORT_READ.value},
    dependencies=[Depends(enforce_human_authorization_read)],
)
async def get_guide_sufficiency_report(
    project_id: str,
    guide_id: str,
    report_id: str,
    authorization: Annotated[AuthorizationService, Depends(get_authorization_service)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> GuideSufficiencyReportResponse:
    """Return one guide sufficiency report for one project guide."""
    report = await authorize_project_diagnostic_read(
        authorization=authorization,
        repository=ProjectRepository(session),
        action_id=ActionId.PROJECT_GUIDE_SUFFICIENCY_REPORT_READ,
        project_id=project_id,
        guide_id=guide_id,
        target_id=report_id,
    )
    response = GuideSufficiencyReportResponse.model_validate(report)
    await session.commit()
    return response




@router.get(
    "/{project_id}/guides/{guide_id}/submission-artifact-policies",
    response_model=list[SubmissionArtifactPolicyResponse],
    openapi_extra={
        "x-workstream-action-id": ActionId.PROJECT_SUBMISSION_ARTIFACT_POLICY_LIST.value
    },
    dependencies=[Depends(enforce_human_authorization_read)],
)
async def list_submission_artifact_policies(
    project_id: str,
    guide_id: str,
    authorization: Annotated[AuthorizationService, Depends(get_authorization_service)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> list[SubmissionArtifactPolicyResponse]:
    """List submission artifact policies for one project guide."""
    policies = await authorize_project_diagnostic_read(
        authorization=authorization,
        repository=ProjectRepository(session),
        action_id=ActionId.PROJECT_SUBMISSION_ARTIFACT_POLICY_LIST,
        project_id=project_id,
        guide_id=guide_id,
    )
    response = [SubmissionArtifactPolicyResponse.model_validate(policy) for policy in policies]
    await session.commit()
    return response


@router.get(
    "/{project_id}/guides/{guide_id}/submission-artifact-policies/{policy_id}",
    response_model=SubmissionArtifactPolicyResponse,
    openapi_extra={
        "x-workstream-action-id": ActionId.PROJECT_SUBMISSION_ARTIFACT_POLICY_READ.value
    },
    dependencies=[Depends(enforce_human_authorization_read)],
)
async def get_submission_artifact_policy(
    project_id: str,
    guide_id: str,
    policy_id: str,
    authorization: Annotated[AuthorizationService, Depends(get_authorization_service)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> SubmissionArtifactPolicyResponse:
    """Return one submission artifact policy for one project guide."""
    policy = await authorize_project_diagnostic_read(
        authorization=authorization,
        repository=ProjectRepository(session),
        action_id=ActionId.PROJECT_SUBMISSION_ARTIFACT_POLICY_READ,
        project_id=project_id,
        guide_id=guide_id,
        target_id=policy_id,
    )
    response = SubmissionArtifactPolicyResponse.model_validate(policy)
    await session.commit()
    return response








@router.get(
    "/{project_id}/guides/{guide_id}/effective-submission-artifact-policy",
    response_model=EffectiveProjectSubmissionArtifactPolicyResponse,
    openapi_extra={
        "x-workstream-action-id": (ActionId.PROJECT_EFFECTIVE_SUBMISSION_ARTIFACT_POLICY_READ.value)
    },
    dependencies=[Depends(enforce_human_authorization_read)],
)
async def get_current_effective_submission_artifact_policy(
    project_id: str,
    guide_id: str,
    authorization: Annotated[AuthorizationService, Depends(get_authorization_service)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> EffectiveProjectSubmissionArtifactPolicyResponse:
    """Return the current effective submission artifact policy for a guide."""
    policy = await authorize_project_policy_read(
        authorization=authorization,
        repository=ProjectRepository(session),
        action_id=ActionId.PROJECT_EFFECTIVE_SUBMISSION_ARTIFACT_POLICY_READ,
        project_id=project_id,
        guide_id=guide_id,
    )
    response = EffectiveProjectSubmissionArtifactPolicyResponse.model_validate(policy)
    await session.commit()
    return response


@router.get(
    "/{project_id}/guides/{guide_id}/pre-submit-checker-policy",
    response_model=PreSubmitCheckerPolicySummaryResponse,
    openapi_extra={"x-workstream-action-id": ActionId.PROJECT_PRE_SUBMIT_CHECKER_POLICY_READ.value},
    dependencies=[Depends(enforce_human_authorization_read)],
)
async def get_current_pre_submit_checker_policy(
    project_id: str,
    guide_id: str,
    authorization: Annotated[AuthorizationService, Depends(get_authorization_service)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> PreSubmitCheckerPolicySummaryResponse:
    """Return the current project pre-submit checker policy summary."""
    policy = await authorize_project_policy_read(
        authorization=authorization,
        repository=ProjectRepository(session),
        action_id=ActionId.PROJECT_PRE_SUBMIT_CHECKER_POLICY_READ,
        project_id=project_id,
        guide_id=guide_id,
    )
    response = PreSubmitCheckerPolicySummaryResponse.model_validate(policy)
    await session.commit()
    return response


@router.get(
    "/{project_id}/active-guide",
    response_model=ActiveGuideReadResponse,
    openapi_extra={"x-workstream-action-id": ActionId.PROJECT_ACTIVE_GUIDE_READ.value},
    dependencies=[Depends(enforce_human_authorization_read)],
)
async def get_active_guide(
    project_id: str,
    authorization: Annotated[AuthorizationService, Depends(get_authorization_service)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> ActiveGuideReadResponse:
    """Return the current active guide and policy context for a project."""
    project_service = ProjectService(session)
    bundle = await authorize_project_active_guide_read(
        authorization=authorization,
        repository=ProjectRepository(session),
        project_service=project_service,
        project_id=project_id,
    )
    response = await project_service.active_guide_read_response(
        bundle.guide,
        bundle.source_snapshot,
        bundle.source_items,
        bundle.sufficiency_report,
        bundle.submission_artifact_policy,
        bundle.effective_policy,
        bundle.pre_submit_checker_policy,
        bundle.post_submit_checker_policy,
        bundle.review_policy,
        bundle.revision_policy,
    )
    await session.commit()
    return response
