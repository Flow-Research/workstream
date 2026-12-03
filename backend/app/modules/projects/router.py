"""FastAPI routes for project and guide lifecycle operations."""

from __future__ import annotations

import hashlib
import logging
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Request, Response, status
from fastapi.security import HTTPAuthorizationCredentials
from app.core.api_controls import StructuredHTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.artifacts import (
    get_guide_artifact_ingest_command, get_guide_artifact_prepared_authorization,
    get_artifact_internal_authority, GuideArtifactPreparedAuthorization, ArtifactInternalAuthority,
)
from app.adapters.auth import (
    guide_document_upload_authorization_service,
    upload_credential_auth_context,
)
from app.api.deps.api_controls import enforce_admin_mutation_rate_limit
from app.api.deps.auth import (
    bearer_scheme,
    get_application_auth_verifier,
    unauthorized,
)
from app.api.deps.rate_controls import get_rate_control_service
from app.modules.projects.document_upload import ProjectGuideDocumentUploadTargets
from app.api.deps.authorization import (
    enforce_human_authorization_read,
    get_authorization_service,
    resolve_authorization_actor,
)
from app.core.api_controls import ApiErrorResponse, request_ids, require_idempotency_key
from app.interfaces.auth import AuthVerificationError, AuthVerificationUnavailableError, AuthVerifier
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
    GuideDocumentUploadAuthorizationRequest,
    GuideDocumentUploadAuthorizationResponse,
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
from app.modules.authorization.api.errors import AuthorizationUnavailable
from app.modules.authorization.api.guide_document_upload_authorization import (
    GUIDE_UPLOAD_TOKEN_SCHEME,
    GuideUploadAuthorizationAlreadyConsumed,
    GuideUploadAuthorizationAuthorityDenied,
    GuideUploadAuthorizationBindingConflict,
    GuideUploadAuthorizationBudgetExhausted,
    GuideUploadAuthorizationUnauthorized,
    LockedGuideUploadAuthorization,
    ParsedGuideUploadToken,
    parse_guide_upload_token,
)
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


def _parse_guide_upload_authorization_header(request: Request) -> tuple[str, ParsedGuideUploadToken | str]:
    """Select either Flow Bearer or single-use GuideDocumentUpload without ambiguity."""
    header = request.headers.get("authorization")
    if not header:
        raise unauthorized("Missing authorization header", error_code="missing_token")
    scheme, _, credential = header.strip().partition(" ")
    token = credential.strip()
    if not token:
        raise unauthorized("Malformed authorization header", error_code="invalid_token")
    if scheme.lower() == GUIDE_UPLOAD_TOKEN_SCHEME.lower():
        parsed = parse_guide_upload_token(token)
        if parsed is None:
            raise unauthorized("Invalid guide document upload token", error_code="invalid_token")
        return "guide_upload", parsed
    if scheme.lower() == "bearer":
        return "bearer", token
    raise unauthorized("Unsupported authorization scheme", error_code="invalid_token")


async def _guide_upload_dispatch(
    project_id: UUID,
    guide_id: UUID,
    document_id: UUID,
    key: Annotated[UUID, Depends(require_idempotency_key)],
    request: Request,
    _bearer_openapi: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
    verifier: Annotated[AuthVerifier, Depends(get_application_auth_verifier)],
    rate_control: Annotated[object, Depends(get_rate_control_service)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    content_type: Annotated[str, Header(alias="Content-Type", min_length=1)],
    content_length: Annotated[int | None, Header(alias="Content-Length", ge=0)] = None,
) -> tuple[UUID, object, LockedGuideUploadAuthorization | None]:
    """Authenticate guide document upload via Bearer or single-use GuideDocumentUpload token."""
    mode, credential = _parse_guide_upload_authorization_header(request)
    if mode == "guide_upload":
        if request.headers.get("transfer-encoding") or content_length is None:
            raise StructuredHTTPException(
                status_code=422,
                detail="GuideDocumentUpload requests require an exact Content-Length header without Transfer-Encoding.",
                error_code="invalid_request",
                error_message="GuideDocumentUpload requests require an exact Content-Length header without Transfer-Encoding.",
            )
        normalized_media_type = content_type.partition(";")[0].strip().lower()
        assert isinstance(credential, ParsedGuideUploadToken)
        try:
            if not session.in_transaction():
                await session.begin()
            locked = await guide_document_upload_authorization_service(session).lock_and_verify_unused(
                parsed=credential,
                project_id=project_id,
                guide_id=guide_id,
                document_id=document_id,
                idempotency_key=key,
                media_type=normalized_media_type,
                declared_byte_count=content_length,
            )
            await session.rollback()
        except GuideUploadAuthorizationUnauthorized as exc:
            await session.rollback()
            raise unauthorized(
                "Invalid, expired, consumed, or mismatched guide upload authorization",
                error_code="invalid_token",
            ) from exc
        request_id, correlation_id = (UUID(value) for value in request_ids(request))
        context = upload_credential_auth_context(
            actor_profile_id=locked.actor_profile_id,
            identity_link_id=locked.identity_link_id,
            request_id=request_id,
            correlation_id=correlation_id,
        )
        return key, context, locked
    assert isinstance(credential, str)
    try:
        verified = await verifier.verify(credential)
    except AuthVerificationUnavailableError as exc:
        raise StructuredHTTPException(
            status_code=503,
            detail="Identity verification unavailable",
            error_code="auth_unavailable",
            error_message="Identity verification unavailable",
            retryable=True,
        ) from exc
    except AuthVerificationError as exc:
        raise unauthorized("Invalid bearer token", error_code="invalid_token") from exc
    resolved = await resolve_authorization_actor(request, verified, session, rate_control)
    return key, await get_artifact_authorization_context(request, resolved, session), None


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
    "/{project_id}/guides/{guide_id}/documents/{document_id}/upload-authorizations",
    response_model=GuideDocumentUploadAuthorizationResponse,
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(enforce_admin_mutation_rate_limit)],
    openapi_extra={"x-workstream-action-id": ActionId.ARTIFACT_GUIDE_SOURCE_INGEST.value},
    responses={
        401: {"model": ApiErrorResponse, "description": "Flow authentication required"},
        404: {"model": ApiErrorResponse, "description": "Document or guide ingest authority unavailable"},
        409: {"model": ApiErrorResponse, "description": "Upload authorization conflict or already consumed"},
        413: {"model": ApiErrorResponse, "description": "Declared document size exceeds configured byte limit"},
        422: {"model": ApiErrorResponse, "description": "Invalid upload authorization metadata or Idempotency-Key"},
        429: {"model": ApiErrorResponse, "description": "Document upload authorization budget exhausted"},
        503: {"model": ApiErrorResponse, "description": "Authorization or storage infrastructure unavailable"},
    },
)
async def authorize_guide_document_upload(
    project_id: UUID,
    guide_id: UUID,
    document_id: UUID,
    payload: GuideDocumentUploadAuthorizationRequest,
    request: Request,
    response: Response,
    authorization: Annotated[tuple, Depends(guide_upload_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> GuideDocumentUploadAuthorizationResponse:
    """Issue or rotate a single-use upload credential for direct streamed guide document upload."""
    key, context = authorization
    settings = request.app.state.settings
    try:
        if not session.in_transaction():
            await session.begin()
        target = await ProjectGuideDocumentUploadTargets(session).resolve(
            project_id, guide_id, document_id, for_update=False
        )
        if target is None:
            await session.rollback()
            raise StructuredHTTPException(
                status_code=404,
                detail="Guide document not found",
                error_code="guide_document_not_found",
                error_message="Guide document not found.",
            )
        def _validate_target() -> None:
            if payload.media_type != target.media_type:
                raise StructuredHTTPException(
                    status_code=422,
                    detail="Guide document media_type does not match declared document",
                    error_code="guide_document_invalid",
                    error_message="Guide document media_type does not match the declared document.",
                )
            max_doc = min(settings.artifact_maximum_bytes, settings.project_agent_max_document_bytes)
            limit = min(max_doc, settings.project_agent_max_total_document_bytes - target.other_document_bytes)
            if limit <= 0 or payload.byte_count > limit:
                raise StructuredHTTPException(
                    status_code=413,
                    detail="Guide document exceeds byte limit",
                    error_code="guide_document_too_large",
                    error_message="Guide document exceeds the maximum permitted byte limit.",
                )

        issued = await guide_document_upload_authorization_service(session, context).issue_or_rotate(
            project_id=project_id,
            guide_id=guide_id,
            snapshot_id=target.snapshot_id,
            document_id=document_id,
            idempotency_key=key,
            media_type=payload.media_type,
            byte_count=payload.byte_count,
            sha256=payload.sha256,
            validate_target=_validate_target,
        )
        await session.commit()
    except StructuredHTTPException:
        await session.rollback()
        raise
    except GuideUploadAuthorizationAuthorityDenied as exc:
        await session.rollback()
        raise StructuredHTTPException(
            status_code=404,
            detail="Guide document not found",
            error_code="guide_document_not_found",
            error_message="Guide document not found.",
        ) from exc
    except GuideUploadAuthorizationAlreadyConsumed as exc:
        await session.rollback()
        raise StructuredHTTPException(
            status_code=409,
            detail="Guide document upload authorization already consumed",
            error_code="guide_document_upload_already_consumed",
            error_message="This Idempotency-Key has already completed a guide document upload.",
        ) from exc
    except GuideUploadAuthorizationBindingConflict as exc:
        await session.rollback()
        raise StructuredHTTPException(
            status_code=409,
            detail="Guide document upload authorization conflicts with existing binding",
            error_code="guide_document_conflict",
            error_message="Idempotency-Key is already bound to different guide document upload inputs.",
        ) from exc
    except GuideUploadAuthorizationBudgetExhausted as exc:
        await session.rollback()
        raise StructuredHTTPException(
            status_code=429,
            detail="Guide document upload authorization budget exhausted",
            error_code="guide_document_upload_budget_exhausted",
            error_message="Too many upload authorizations issued for this guide document.",
        ) from exc
    except AuthorizationUnavailable as exc:
        await session.rollback()
        raise StructuredHTTPException(
            status_code=503,
            detail="Authorization unavailable",
            error_code="auth_unavailable",
            error_message="Authorization infrastructure is temporarily unavailable.",
            retryable=True,
        ) from exc
    response.headers["Cache-Control"] = "no-store"
    return GuideDocumentUploadAuthorizationResponse(
        authorization_id=issued.authorization_id,
        generation=issued.generation,
        project_id=issued.project_id,
        guide_id=issued.guide_id,
        document_id=issued.document_id,
        idempotency_key=issued.idempotency_key,
        media_type=issued.media_type,
        byte_count=issued.byte_count,
        sha256=issued.sha256,
        expires_at=issued.expires_at,
        token_type="GuideDocumentUpload",
        upload_token=issued.upload_token,
        upload_path=issued.upload_path,
    )


async def _verified_guide_upload_stream(
    byte_source,
    *,
    expected_byte_count: int,
    expected_sha256: str,
):
    """Stream raw bytes while enforcing exact authorized byte_count and sha256."""
    hasher = hashlib.sha256()
    total = 0
    async for chunk in byte_source:
        total += len(chunk)
        if total > expected_byte_count:
            raise ArtifactLimitExceededError("streamed guide document exceeds authorized byte count")
        hasher.update(chunk)
        yield chunk
    if total != expected_byte_count or f"sha256:{hasher.hexdigest()}" != expected_sha256:
        raise ArtifactInputMismatchError("streamed guide document does not match authorized metadata")


def _guard_guide_upload_idempotency(request: Request) -> UUID:
    """Reject missing or invalid Idempotency-Key before auth dependencies run."""
    from app.core.api_controls import parse_idempotency_key

    values = request.headers.getlist("Idempotency-Key")
    return parse_idempotency_key(values[0] if len(values) == 1 else "")


@router.post(
    "/{project_id}/guides/{guide_id}/documents/{document_id}/content",
    response_model=GuideArtifactIngestResponse,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(_guard_guide_upload_idempotency)],
    openapi_extra={
        "x-workstream-action-id": ActionId.ARTIFACT_GUIDE_SOURCE_INGEST.value,
        "requestBody": {"required": True, "content": {
            media_type: {"schema": {"type": "string", "format": "binary"}}
            for media_type in DOCUMENT_EXTENSIONS
        }},
    },
    responses={401: {"model": ApiErrorResponse, "description": "Bearer or single-use GuideDocumentUpload credential invalid"},
               404: {"model": ApiErrorResponse, "description": "Document unavailable"},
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
    authorization: Annotated[tuple, Depends(_guide_upload_dispatch)],
    ingest: Annotated[GuideArtifactIngestCommand, Depends(guide_document_upload_command)],
    content_type: Annotated[str, Header(alias="Content-Type", min_length=1)],
    content_length: Annotated[int | None, Header(alias="Content-Length", ge=0)] = None,
    session: Annotated[AsyncSession | None, Depends(get_db_session)] = None,
) -> GuideArtifactIngestResponse:
    """Store one declared original without requesting guide compilation."""
    key, context, locked_credential = (*authorization, None)[:3]
    byte_source = (
        _verified_guide_upload_stream(
            request.stream(),
            expected_byte_count=locked_credential.byte_count,
            expected_sha256=locked_credential.sha256,
        )
        if locked_credential is not None
        else request.stream()
    )
    try:
        result = await ingest.ingest(
            authorization_context=context, project_id=project_id, guide_id=guide_id,
            source_item_id=document_id, idempotency_key=key,
            content_type=content_type.partition(";")[0].strip().lower(),
            content_length=content_length,
            byte_source=byte_source,
        )
        if locked_credential is not None and session is not None:
            if not session.in_transaction():
                await session.begin()
            await guide_document_upload_authorization_service(session).mark_consumed(
                locked_credential.authorization_id
            )
            await session.commit()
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
    except GuideUploadAuthorizationUnauthorized as exc:
        raise unauthorized(
            "Guide document upload authorization is no longer valid",
            error_code="invalid_token",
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
