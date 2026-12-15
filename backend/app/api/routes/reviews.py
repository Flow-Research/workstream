"""Public human review lifecycle and narrow operational routes."""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.reviews import (
    human_review_service,
    open_review_packet_member_stream,
    read_joint_lifecycle_status,
    review_chain_reader,
    review_decision_service,
    review_packet_stream_errors,
    transition_joint_lifecycle,
)
from app.api.deps.api_controls import (
    enforce_admin_mutation_rate_limit,
    enforce_authorization_read_rate_limit,
)
from app.api.deps.auth import bearer_scheme, get_application_auth_verifier, unauthorized
from app.api.deps.authorization import resolve_authorization_actor
from app.api.deps.rate_controls import get_rate_control_service
from app.core.api_controls import (
    ApiErrorResponse,
    StructuredHTTPException,
    request_ids,
    require_idempotency_key,
)
from app.core.config import get_settings
from app.core.identifiers import new_record_id
from app.db.session import get_session_factory
from app.interfaces.auth import AuthVerificationError, AuthVerificationUnavailableError, AuthVerifier
from app.modules.reviews.api.public import (
    AdminReviewQueuePage,
    CurrentReviewWork,
    DeclinePreferenceRequest,
    LeaseReleaseReceipt,
    PreferenceReceipt,
    ReviewChainPage,
    ReviewClaimRequest,
    ReviewContext,
    ReviewDecisionReceipt,
    ReviewDecisionRequestBody,
    ReviewDomainError,
    ReviewLeaseReceipt,
    ReviewLifecycleStatusResponse,
    ReviewLifecycleTransitionRequest,
    ReviewLifecycleTransitionResponse,
    ReviewReleaseRequest,
)

ReviewPacketRangeInvalid, ReviewPacketBytesUnavailable = review_packet_stream_errors()

router = APIRouter(tags=["reviews"])
_ERRORS = {status: {"model": ApiErrorResponse} for status in (401, 403, 404, 409, 422, 503)}


async def _authenticate_human(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
    verifier: Annotated[AuthVerifier, Depends(get_application_auth_verifier)],
    rate_control: Annotated[object, Depends(get_rate_control_service)],
):
    if credentials is None or not credentials.credentials:
        raise unauthorized("Missing bearer token", error_code="missing_token")
    try:
        verified = await verifier.verify(credentials.credentials)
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
    async with get_session_factory()() as session:
        resolved = await resolve_authorization_actor(request, verified, session, rate_control)
    if (
        resolved.profile.actor_kind != "human"
        or resolved.profile.status != "active"
        or resolved.identity_link.status != "active"
    ):
        raise StructuredHTTPException(
            status_code=403,
            detail="forbidden",
            error_code="forbidden",
            error_message="Active human actor identity is required.",
        )
    if request.method.upper() not in {"GET", "HEAD", "OPTIONS"}:
        await enforce_admin_mutation_rate_limit(
            request=request, result=verified, service=rate_control,
        )
    else:
        await enforce_authorization_read_rate_limit(
            request=request, result=verified, service=rate_control,
        )
    return resolved


async def _require_project_reviewer_grant(
    session: AsyncSession,
    *,
    project_id: UUID,
    actor_profile_id: UUID,
    conceal_as_not_found: bool = False,
) -> UUID:
    grant_id = await session.scalar(
        text(
            "SELECT id FROM public.project_role_grants "
            "WHERE project_id = :pid AND actor_profile_id = :aid "
            "AND role = 'reviewer' AND status = 'active' LIMIT 1"
        ),
        {"pid": str(project_id), "aid": str(actor_profile_id)},
    )
    if grant_id is None:
        if conceal_as_not_found:
            raise ReviewDomainError("review_not_found", "Review resource not found.", status_code=404)
        raise StructuredHTTPException(
            status_code=403,
            detail="forbidden",
            error_code="forbidden",
            error_message="Active exact-project reviewer grant is required.",
        )
    return UUID(str(grant_id))


async def _require_operator_or_manager_grant(
    session: AsyncSession,
    *,
    project_id: UUID,
    actor_profile_id: UUID,
    operator_only: bool = False,
    conceal_as_not_found: bool = False,
) -> UUID:
    roles = "('operator')" if operator_only else "('operator', 'project_manager')"
    grant_id = await session.scalar(
        text(
            f"SELECT id FROM public.admin_role_grants "
            f"WHERE target_actor_profile_id = :aid AND status = 'active' "
            f"AND role IN {roles} "
            f"AND (scope_type = 'system' OR (scope_type = 'project' AND scope_project_id = :pid)) "
            f"LIMIT 1"
        ),
        {"aid": str(actor_profile_id), "pid": str(project_id)},
    )
    if grant_id is None:
        if conceal_as_not_found:
            raise ReviewDomainError("review_not_found", "Review resource not found.", status_code=404)
        raise StructuredHTTPException(
            status_code=403,
            detail="forbidden",
            error_code="forbidden",
            error_message="Required administrative authority is missing.",
        )
    return UUID(str(grant_id))


async def _record_authority_event(
    session: AsyncSession,
    *,
    action_id: str,
    actor_profile_id: UUID,
    matched_grant_id: UUID,
    project_id: UUID,
    resource_type: str,
    resource_id: UUID,
    request_id: UUID,
    correlation_id: UUID,
) -> UUID:
    event_id = new_record_id()
    await session.execute(
        text(
            """
            INSERT INTO public.audit_events (
                id, event_domain, event_version, occurred_at,
                auth_source, is_dev_auth, actor_roles, claim_snapshot, event_payload,
                event_type, entity_type, entity_id,
                actor_ref_kind, actor_id, action_id, permission_id,
                project_id, resource_type, resource_id,
                target_ref_kind, target_ref_id, matched_grant_id,
                request_id, correlation_id, reason, after_facts
            ) VALUES (
                :id, 'authority', 1, clock_timestamp(),
                'local_authority', false, '[]'::json, '{}'::json, '{}'::json,
                'SensitiveAuthorizationAllowed', 'authorization_decision', :id,
                'actor_profile', :actor_id, :action_id, :action_id,
                :project_id, 'review', :resource_id_str,
                'project', :project_id_str, :grant_id,
                :request_id, :correlation_id, 'authorization_evaluation',
                jsonb_build_object('allowed', true)::json
            )
            """
        ),
        {
            "id": event_id,
            "resource_id_str": str(resource_id),
            "actor_id": str(actor_profile_id),
            "action_id": action_id,
            "project_id": str(project_id),
            "project_id_str": str(project_id),
            "grant_id": str(matched_grant_id),
            "request_id": request_id,
            "correlation_id": correlation_id,
        },
    )
    return event_id


def _raise_http(exc: ReviewDomainError) -> None:
    raise StructuredHTTPException(
        status_code=exc.status_code,
        detail=exc.code,
        error_code=exc.code,
        error_message=exc.message,
        retryable=exc.retryable,
    ) from exc


@router.get(
    "/reviews/current",
    response_model=CurrentReviewWork,
    responses=_ERRORS,
    openapi_extra={"x-workstream-action-id": "review.queue.read"},
)
async def get_current_review_work(
    project_id: Annotated[UUID, Query()],
    resolved=Depends(_authenticate_human),
):
    """Return active_lease, server-selected offer, or concealed none for one project."""
    async with get_session_factory()() as session:
        await _require_project_reviewer_grant(
            session, project_id=project_id, actor_profile_id=UUID(str(resolved.profile.id))
        )
        return await human_review_service(session).current_work(
            project_id=project_id,
            reviewer_profile_id=UUID(str(resolved.profile.id)),
        )


@router.post(
    "/reviews/claim",
    response_model=ReviewLeaseReceipt,
    status_code=201,
    responses=_ERRORS,
    openapi_extra={"x-workstream-action-id": "review.claim"},
)
async def claim_review_work(
    request: Request,
    response: Response,
    body: ReviewClaimRequest,
    idempotency_key: Annotated[UUID, Depends(require_idempotency_key)],
    resolved=Depends(_authenticate_human),
):
    """Claim the exact server-selected review offer and freeze its immutable packet."""
    req_id, corr_id = (UUID(v) for v in request_ids(request))
    actor_id = UUID(str(resolved.profile.id))
    link_id = UUID(str(resolved.identity_link.id))
    try:
        async with get_session_factory()() as session, session.begin():
            grant_id = await _require_project_reviewer_grant(
                session, project_id=body.project_id, actor_profile_id=actor_id
            )
            auth_event_id = await _record_authority_event(
                session,
                action_id="review.claim",
                actor_profile_id=actor_id,
                matched_grant_id=grant_id,
                project_id=body.project_id,
                resource_type="review_queue_entry",
                resource_id=body.queue_entry_id,
                request_id=req_id,
                correlation_id=corr_id,
            )
            service = human_review_service(session)
            receipt, replayed = await service.claim(
                project_id=body.project_id,
                queue_entry_id=body.queue_entry_id,
                reviewer_profile_id=actor_id,
                identity_link_id=link_id,
                idempotency_key=idempotency_key,
                authorization_decision_event_id=auth_event_id,
            )
    except ReviewDomainError as exc:
        _raise_http(exc)
    response.status_code = 200 if replayed else 201
    return receipt


@router.post(
    "/reviews/leases/{lease_id}/release",
    response_model=LeaseReleaseReceipt,
    responses=_ERRORS,
    openapi_extra={"x-workstream-action-id": "review.release"},
)
async def release_review_lease(
    request: Request,
    lease_id: UUID,
    body: ReviewReleaseRequest,
    idempotency_key: Annotated[UUID, Depends(require_idempotency_key)],
    resolved=Depends(_authenticate_human),
):
    """Release an active review lease owned by the caller."""
    req_id, corr_id = (UUID(v) for v in request_ids(request))
    actor_id = UUID(str(resolved.profile.id))
    link_id = UUID(str(resolved.identity_link.id))
    try:
        async with get_session_factory()() as session, session.begin():
            project_id_str = await session.scalar(
                text("SELECT project_id FROM public.review_leases WHERE id = :id"),
                {"id": lease_id},
            )
            if project_id_str is None:
                raise ReviewDomainError("review_not_found", "Review lease not found.", status_code=404)
            project_id = UUID(str(project_id_str))
            grant_id = await _require_project_reviewer_grant(
                session, project_id=project_id, actor_profile_id=actor_id, conceal_as_not_found=True
            )
            auth_event_id = await _record_authority_event(
                session,
                action_id="review.release",
                actor_profile_id=actor_id,
                matched_grant_id=grant_id,
                project_id=project_id,
                resource_type="review_lease",
                resource_id=lease_id,
                request_id=req_id,
                correlation_id=corr_id,
            )
            receipt, _ = await human_review_service(session).release(
                lease_id=lease_id,
                reviewer_profile_id=actor_id,
                identity_link_id=link_id,
                reason=body.reason,
                idempotency_key=idempotency_key,
                authorization_decision_event_id=auth_event_id,
            )
    except ReviewDomainError as exc:
        _raise_http(exc)
    return receipt


@router.post(
    "/reviews/queues/{queue_entry_id}/decline-preference",
    response_model=PreferenceReceipt,
    responses=_ERRORS,
    openapi_extra={"x-workstream-action-id": "review.decline_preference"},
)
async def decline_review_preference(
    request: Request,
    queue_entry_id: UUID,
    _body: DeclinePreferenceRequest,
    idempotency_key: Annotated[UUID, Depends(require_idempotency_key)],
    resolved=Depends(_authenticate_human),
):
    """Decline an active reviewer preference without resetting queue age."""
    req_id, corr_id = (UUID(v) for v in request_ids(request))
    actor_id = UUID(str(resolved.profile.id))
    link_id = UUID(str(resolved.identity_link.id))
    try:
        async with get_session_factory()() as session, session.begin():
            project_id_str = await session.scalar(
                text("SELECT project_id FROM public.review_queue_entries WHERE id = :id"),
                {"id": queue_entry_id},
            )
            if project_id_str is None:
                raise ReviewDomainError(
                    "review_not_found", "Review queue entry not found.", status_code=404
                )
            project_id = UUID(str(project_id_str))
            grant_id = await _require_project_reviewer_grant(
                session, project_id=project_id, actor_profile_id=actor_id, conceal_as_not_found=True
            )
            auth_event_id = await _record_authority_event(
                session,
                action_id="review.decline_preference",
                actor_profile_id=actor_id,
                matched_grant_id=grant_id,
                project_id=project_id,
                resource_type="review_queue_entry",
                resource_id=queue_entry_id,
                request_id=req_id,
                correlation_id=corr_id,
            )
            receipt, _ = await human_review_service(session).decline_preference(
                queue_entry_id=queue_entry_id,
                reviewer_profile_id=actor_id,
                identity_link_id=link_id,
                idempotency_key=idempotency_key,
                authorization_decision_event_id=auth_event_id,
            )
    except ReviewDomainError as exc:
        _raise_http(exc)
    return receipt


@router.get(
    "/reviews/leases/{lease_id}/context",
    response_model=ReviewContext,
    responses=_ERRORS,
    openapi_extra={"x-workstream-action-id": "review.context.read"},
)
async def get_review_lease_context(
    lease_id: UUID,
    resolved=Depends(_authenticate_human),
):
    """Return the immutable ReviewContext snapshot for an active unexpired lease."""
    actor_id = UUID(str(resolved.profile.id))
    try:
        async with get_session_factory()() as session:
            project_id_str = await session.scalar(
                text("SELECT project_id FROM public.review_leases WHERE id = :id"),
                {"id": lease_id},
            )
            if project_id_str is None:
                raise ReviewDomainError("review_not_found", "Review lease not found.", status_code=404)
            await _require_project_reviewer_grant(
                session,
                project_id=UUID(str(project_id_str)),
                actor_profile_id=actor_id,
                conceal_as_not_found=True,
            )
            return await human_review_service(session).get_context(
                lease_id=lease_id, reviewer_profile_id=actor_id
            )
    except ReviewDomainError as exc:
        _raise_http(exc)


async def _stream_packet_response(
    request: Request,
    *,
    lease_id: UUID,
    actor_id: UUID,
    ingest_id: UUID | None,
    range_header: str | None,
) -> StreamingResponse:
    async with get_session_factory()() as session:
        project_id_str = await session.scalar(
            text("SELECT project_id FROM public.review_leases WHERE id = :id"),
            {"id": lease_id},
        )
        if project_id_str is None:
            raise ReviewDomainError("review_not_found", "Review lease not found.", status_code=404)
        await _require_project_reviewer_grant(
            session,
            project_id=UUID(str(project_id_str)),
            actor_profile_id=actor_id,
            conceal_as_not_found=True,
        )
        target = await human_review_service(session).verify_active_lease_for_packet(
            lease_id=lease_id, reviewer_profile_id=actor_id, ingest_id=ingest_id
        )
        stream = await open_review_packet_member_stream(
            session,
            get_settings(),
            project_id=target.project_id,
            binding_id=target.binding_id,
            expected_logical_role=target.logical_role,
            range_header=range_header,
        )
    safe_name = target.filename.replace('"', "").replace("\r", "").replace("\n", "")
    headers = {
        "Accept-Ranges": "bytes",
        "Content-Length": str(stream.content_length),
        "Content-Disposition": f'attachment; filename="{safe_name}"',
        "Cache-Control": "private, no-store",
        "X-Content-Type-Options": "nosniff",
        "X-Workstream-Review-Packet-Id": str(target.packet_manifest_id),
    }
    if stream.is_partial:
        headers["Content-Range"] = stream.content_range
    return StreamingResponse(
        stream.chunks,
        status_code=206 if stream.is_partial else 200,
        media_type=stream.media_type,
        headers=headers,
    )


@router.get(
    "/reviews/leases/{lease_id}/packet/submission",
    responses=_ERRORS,
    openapi_extra={"x-workstream-action-id": "review.context.read"},
)
async def download_review_packet_submission(
    request: Request,
    lease_id: UUID,
    range_header: Annotated[str | None, Header(alias="Range")] = None,
    resolved=Depends(_authenticate_human),
):
    """Stream exact submission ZIP bytes for an active unexpired review lease."""
    try:
        return await _stream_packet_response(
            request,
            lease_id=lease_id,
            actor_id=UUID(str(resolved.profile.id)),
            ingest_id=None,
            range_header=range_header,
        )
    except ReviewPacketRangeInvalid as exc:
        return JSONResponse(
            status_code=416,
            content={"error": {"code": "range_not_satisfiable", "message": str(exc)}},
            headers={
                "Cache-Control": "private, no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )
    except ReviewPacketBytesUnavailable as exc:
        raise StructuredHTTPException(
            status_code=503,
            detail="review_artifact_unavailable",
            error_code="review_artifact_unavailable",
            error_message=str(exc),
            retryable=True,
        ) from exc
    except ReviewDomainError as exc:
        _raise_http(exc)


@router.get(
    "/reviews/leases/{lease_id}/packet/guide-items/{ingest_id}",
    responses=_ERRORS,
    openapi_extra={"x-workstream-action-id": "review.context.read"},
)
async def download_review_packet_guide_item(
    request: Request,
    lease_id: UUID,
    ingest_id: UUID,
    range_header: Annotated[str | None, Header(alias="Range")] = None,
    resolved=Depends(_authenticate_human),
):
    """Stream exact original guide document bytes for an active unexpired review lease."""
    try:
        return await _stream_packet_response(
            request,
            lease_id=lease_id,
            actor_id=UUID(str(resolved.profile.id)),
            ingest_id=ingest_id,
            range_header=range_header,
        )
    except ReviewPacketRangeInvalid as exc:
        return JSONResponse(
            status_code=416,
            content={"error": {"code": "range_not_satisfiable", "message": str(exc)}},
            headers={
                "Cache-Control": "private, no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )
    except ReviewPacketBytesUnavailable as exc:
        raise StructuredHTTPException(
            status_code=503,
            detail="review_artifact_unavailable",
            error_code="review_artifact_unavailable",
            error_message=str(exc),
            retryable=True,
        ) from exc
    except ReviewDomainError as exc:
        _raise_http(exc)


@router.post(
    "/reviews/leases/{lease_id}/decision",
    response_model=ReviewDecisionReceipt,
    status_code=201,
    responses=_ERRORS,
    openapi_extra={"x-workstream-action-id": "review.decision"},
)
async def submit_review_decision(
    request: Request,
    response: Response,
    lease_id: UUID,
    body: ReviewDecisionRequestBody,
    idempotency_key: Annotated[UUID, Depends(require_idempotency_key)],
    resolved=Depends(_authenticate_human),
):
    """Commit one immutable human Review decision and all mandatory consequences atomically."""
    req_id, corr_id = (UUID(v) for v in request_ids(request))
    actor_id = UUID(str(resolved.profile.id))
    try:
        async with get_session_factory()() as session, session.begin():
            project_id_str = await session.scalar(
                text("SELECT project_id FROM public.review_leases WHERE id = :id"),
                {"id": lease_id},
            )
            if project_id_str is None:
                raise ReviewDomainError("review_not_found", "Review lease not found.", status_code=404)
            project_id = UUID(str(project_id_str))
            grant_id = await _require_project_reviewer_grant(
                session, project_id=project_id, actor_profile_id=actor_id, conceal_as_not_found=True
            )
            auth_event_id = await _record_authority_event(
                session,
                action_id="review.decision",
                actor_profile_id=actor_id,
                matched_grant_id=grant_id,
                project_id=project_id,
                resource_type="review_lease",
                resource_id=lease_id,
                request_id=req_id,
                correlation_id=corr_id,
            )
            lifecycle_gen = await session.scalar(
                text(
                    "SELECT generation FROM public.joint_lifecycle_release_control "
                    "WHERE singleton IS TRUE LIMIT 1"
                )
            )
            settings = request.app.state.settings
            decision_service = review_decision_service(
                session,
                feedback_email_enabled=bool(
                    getattr(settings, "submission_feedback_email_enabled", False)
                ),
            )
            receipt, replayed = await decision_service.decide(
                lease_id=lease_id,
                reviewer_profile_id=actor_id,
                idempotency_key=idempotency_key,
                payload=body,
                authorization_decision_event_id=auth_event_id,
                expected_lifecycle_generation=int(lifecycle_gen or 0),
            )
    except ReviewDomainError as exc:
        _raise_http(exc)
    response.status_code = 200 if replayed else 201
    return receipt


@router.get(
    "/tasks/{task_id}/review-chain",
    response_model=ReviewChainPage,
    responses=_ERRORS,
    openapi_extra={"x-workstream-action-id": "review.chain.read"},
)
async def get_task_review_chain(
    task_id: UUID,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    cursor: Annotated[str | None, Query(max_length=512)] = None,
    resolved=Depends(_authenticate_human),
):
    """Return bounded metadata-only Review history for an authorized caller."""
    actor_id = UUID(str(resolved.profile.id))
    try:
        async with get_session_factory()() as session:
            project_id_str = await session.scalar(
                text("SELECT project_id FROM public.workstream_tasks WHERE id = :id"),
                {"id": str(task_id)},
            )
            if project_id_str is None:
                raise ReviewDomainError("review_not_found", "Task not found.", status_code=404)
            project_id = UUID(str(project_id_str))

            # Determine authorized access basis (operator/manager, active/prior reviewer, or assigned submitter).
            is_admin = await session.scalar(
                text(
                    "SELECT 1 FROM public.admin_role_grants "
                    "WHERE target_actor_profile_id = :aid AND status = 'active' "
                    "AND role IN ('operator', 'project_manager') "
                    "AND (scope_type = 'system' OR (scope_type = 'project' AND scope_project_id = :pid)) "
                    "LIMIT 1"
                ),
                {"aid": str(actor_id), "pid": str(project_id)},
            )
            assignment_filter: set[UUID] | None = None
            if is_admin is None:
                has_reviewer = await session.scalar(
                    text(
                        "SELECT 1 FROM public.project_role_grants "
                        "WHERE project_id = :pid AND actor_profile_id = :aid "
                        "AND role = 'reviewer' AND status = 'active' LIMIT 1"
                    ),
                    {"pid": str(project_id), "aid": str(actor_id)},
                )
                has_reviewer_participation = None
                if has_reviewer is not None:
                    # Active lease or prior authored review on this task.
                    has_reviewer_participation = await session.scalar(
                        text(
                            "SELECT 1 FROM public.review_leases "
                            "WHERE task_id = :tid AND reviewer_id = :aid AND status = 'active' "
                            "UNION ALL "
                            "SELECT 1 FROM public.reviews "
                            "WHERE task_id = :tid AND reviewer_id = :aid LIMIT 1"
                        ),
                        {"tid": str(task_id), "aid": str(actor_id)},
                    )
                if has_reviewer_participation is None:
                    owned = (
                        await session.execute(
                            text(
                                "SELECT id FROM public.task_assignments "
                                "WHERE task_id = :tid AND contributor_id = :aid"
                            ),
                            {"tid": str(task_id), "aid": str(actor_id)},
                        )
                    ).scalars().all()
                    if not owned:
                        raise ReviewDomainError(
                            "review_not_found", "Task not found.", status_code=404
                        )
                    assignment_filter = {UUID(str(a)) for a in owned}

            svc = review_chain_reader(session)
            return await svc.get_review_chain(
                task_id=task_id,
                project_id=project_id,
                caller_profile_id=actor_id,
                limit=limit,
                cursor=cursor,
                assignment_filter=assignment_filter,
            )
    except ReviewDomainError as exc:
        _raise_http(exc)


@router.get(
    "/admin/projects/{project_id}/reviews/queue",
    response_model=AdminReviewQueuePage,
    responses=_ERRORS,
    openapi_extra={"x-workstream-action-id": "review.queue.inspect"},
)
async def inspect_admin_review_queue(
    project_id: UUID,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    resolved=Depends(_authenticate_human),
):
    """Bounded project-scoped review queue inspection for covered management/Operators."""
    actor_id = UUID(str(resolved.profile.id))
    async with get_session_factory()() as session:
        await _require_operator_or_manager_grant(
            session, project_id=project_id, actor_profile_id=actor_id
        )
        return await human_review_service(session).list_admin_queue(
            project_id=project_id, limit=limit
        )


@router.post(
    "/admin/reviews/leases/{lease_id}/force-release",
    response_model=LeaseReleaseReceipt,
    responses=_ERRORS,
    openapi_extra={"x-workstream-action-id": "review.lease.force_release"},
)
async def force_release_review_lease(
    request: Request,
    lease_id: UUID,
    body: ReviewReleaseRequest,
    idempotency_key: Annotated[UUID, Depends(require_idempotency_key)],
    resolved=Depends(_authenticate_human),
):
    """Operator force-release of an active review lease."""
    req_id, corr_id = (UUID(v) for v in request_ids(request))
    actor_id = UUID(str(resolved.profile.id))
    link_id = UUID(str(resolved.identity_link.id))
    try:
        async with get_session_factory()() as session, session.begin():
            project_id_str = await session.scalar(
                text("SELECT project_id FROM public.review_leases WHERE id = :id"),
                {"id": lease_id},
            )
            if project_id_str is None:
                raise ReviewDomainError("review_not_found", "Review lease not found.", status_code=404)
            project_id = UUID(str(project_id_str))
            grant_id = await _require_operator_or_manager_grant(
                session,
                project_id=project_id,
                actor_profile_id=actor_id,
                operator_only=True,
                conceal_as_not_found=True,
            )
            auth_event_id = await _record_authority_event(
                session,
                action_id="review.lease.force_release",
                actor_profile_id=actor_id,
                matched_grant_id=grant_id,
                project_id=project_id,
                resource_type="review_lease",
                resource_id=lease_id,
                request_id=req_id,
                correlation_id=corr_id,
            )
            receipt, _ = await human_review_service(session).release(
                lease_id=lease_id,
                reviewer_profile_id=actor_id,
                identity_link_id=link_id,
                reason=body.reason,
                idempotency_key=idempotency_key,
                authorization_decision_event_id=auth_event_id,
                force=True,
            )
    except ReviewDomainError as exc:
        _raise_http(exc)
    return receipt


async def _require_system_operator_grant(
    session: AsyncSession,
    *,
    actor_profile_id: UUID,
) -> UUID:
    grant_id = await session.scalar(
        text(
            "SELECT id FROM public.admin_role_grants "
            "WHERE target_actor_profile_id = :aid AND status = 'active' "
            "AND role = 'operator' AND scope_type = 'system' "
            "LIMIT 1"
        ),
        {"aid": str(actor_profile_id)},
    )
    if grant_id is None:
        raise StructuredHTTPException(
            status_code=403,
            detail="forbidden",
            error_code="forbidden",
            error_message="Active system-scoped Operator authority is required.",
        )
    return UUID(str(grant_id))


@router.get(
    "/operations/review-lifecycle",
    response_model=ReviewLifecycleStatusResponse,
    responses=_ERRORS,
    openapi_extra={"x-workstream-action-id": "review.lifecycle.activation.manage"},
)
async def get_review_lifecycle_status(
    resolved=Depends(_authenticate_human),
):
    """Read current joint review lifecycle release-control phase and generation."""
    actor_id = UUID(str(resolved.profile.id))
    try:
        async with get_session_factory()() as session:
            await _require_system_operator_grant(session, actor_profile_id=actor_id)
            return await read_joint_lifecycle_status(session)
    except ReviewDomainError as exc:
        _raise_http(exc)


@router.post(
    "/operations/review-lifecycle/transition",
    response_model=ReviewLifecycleTransitionResponse,
    status_code=201,
    responses=_ERRORS,
    openapi_extra={"x-workstream-action-id": "review.lifecycle.activation.manage"},
)
async def transition_review_lifecycle(
    request: Request,
    response: Response,
    body: ReviewLifecycleTransitionRequest,
    idempotency_key: Annotated[UUID, Depends(require_idempotency_key)],
    resolved=Depends(_authenticate_human),
):
    """Transition the joint review lifecycle controller under system Operator AUTH."""
    req_id, _ = (UUID(v) for v in request_ids(request))
    actor_id = UUID(str(resolved.profile.id))
    link_id = UUID(str(resolved.identity_link.id))
    try:
        async with get_session_factory()() as session, session.begin():
            receipt, replayed = await transition_joint_lifecycle(
                session,
                actor_profile_id=actor_id,
                identity_link_id=link_id,
                request_id=req_id,
                operation_id=idempotency_key,
                expected_generation=body.expected_generation,
                current_phase=body.current_phase,
                target_phase=body.target_phase,
                reason=body.reason,
            )
    except ReviewDomainError as exc:
        _raise_http(exc)
    response.status_code = 200 if replayed else 201
    return receipt
