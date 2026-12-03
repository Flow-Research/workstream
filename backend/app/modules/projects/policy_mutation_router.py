"""FastAPI boundary for authorized guide-bound policy mutations."""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.auth import get_auth_verification_result
from app.api.deps.authorization import prepared_authorization_service, resolve_authorization_actor
from app.api.deps.rate_controls import get_rate_control_service
from app.core.api_controls import StructuredHTTPException, require_idempotency_key
from app.core.api_validation import ApiViolation
from app.db.session import get_db_session
from app.modules.actors.service import ResolvedActor
from app.modules.api_controls.service import RateControlService
from app.modules.authorization.catalogue import ActionId
from app.modules.authorization.prepared import PreparedAuthorizationService
from app.modules.projects.policy_mutation_service import (
    PolicyMutationConflict,
    ProjectPolicyMutationService,
    policy_selector_etag,
)
from app.modules.projects.schemas import (
    ReviewPolicyInput,
    ReviewPolicyResponse,
    RevisionPolicyInput,
    RevisionPolicyResponse,
)
from app.modules.projects.service import ProjectServiceError
from app.schemas.auth import AuthVerificationResult


from app.api.deps.api_controls import enforce_authenticated_api_rate_limit

router = APIRouter(
    prefix="/projects",
    tags=["projects"],
    dependencies=[Depends(enforce_authenticated_api_rate_limit)],
)


async def policy_authorization_actor(
    key: Annotated[UUID, Depends(require_idempotency_key)],
    request: Request,
    result: Annotated[AuthVerificationResult, Depends(get_auth_verification_result)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    rate_control: Annotated[RateControlService, Depends(get_rate_control_service)],
) -> ResolvedActor:
    """Resolve the authenticated actor only after key validation."""
    # Keep this dependency so key validation precedes actor and rate-control work.
    del key
    return await resolve_authorization_actor(request, result, session, rate_control)


async def get_policy_prepared_authorization_service(
    request: Request,
    resolved: Annotated[ResolvedActor, Depends(policy_authorization_actor)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
):
    """Yield one request-local prepared authorization service."""
    async with prepared_authorization_service(request, resolved, session) as service:
        yield service


async def policy_authorization(
    key: Annotated[UUID, Depends(require_idempotency_key)],
    resolved: Annotated[ResolvedActor, Depends(policy_authorization_actor)],
    prepared: Annotated[
        PreparedAuthorizationService,
        Depends(get_policy_prepared_authorization_service),
    ],
) -> tuple[UUID, ResolvedActor, PreparedAuthorizationService]:
    """Compose the policy mutation authorization dependencies."""
    return key, resolved, prepared


IF_MATCH_HEADER = Annotated[
    str,
    Header(
        alias="If-Match",
        min_length=1,
        max_length=128,
        description=(
            'Optimistic concurrency ETag from the current policy response, or '
            '"\\"no-current-policy\\"" when creating the first policy version.'
        ),
    ),
]


def _error(exc: ProjectServiceError) -> StructuredHTTPException:
    """Translate one policy mutation domain error to HTTP."""
    if isinstance(exc, PolicyMutationConflict):
        code = str(exc)
        if code == "policy_precondition_invalid":
            return StructuredHTTPException(
                status_code=422,
                detail=code,
                error_code=code,
                error_message='If-Match must be a valid policy ETag or "no-current-policy".',
                violations=(
                    ApiViolation(
                        path=("header", "If-Match"),
                        code="invalid_if_match",
                        message='Provide the current policy ETag or "no-current-policy" for the first version.',
                    ),
                ),
            )
        if code == "policy_precondition_failed":
            return StructuredHTTPException(
                status_code=412,
                detail=code,
                error_code=code,
                error_message="Policy version has changed; fetch the latest policy ETag and retry.",
            )
        return StructuredHTTPException(
            status_code=409,
            detail=code,
            error_code=code,
            error_message="Policy mutation conflicts with current state",
            retryable=code == "idempotency_pending",
        )
    detail = str(exc)
    return StructuredHTTPException(
        status_code=exc.status_code,
        detail=detail,
        error_code=(
            "resource_not_found"
            if exc.status_code == 404
            else "invalid_request"
            if exc.status_code in (400, 422)
            else "policy_mutation_error"
        ),
        error_message=detail or "Policy mutation failed.",
    )


async def _finish(session: AsyncSession, response: Response, outcome):
    """Commit a new mutation or roll back a replay-only transaction and emit ETag."""
    await (session.rollback() if outcome.replayed else session.commit())
    body = outcome.response
    if body.policy_hash:
        response.headers["ETag"] = policy_selector_etag(
            str(body.id), body.policy_generation, body.policy_hash
        )
    return body


@router.put(
    "/{project_id}/guides/{guide_id}/review-policy",
    response_model=ReviewPolicyResponse,
    openapi_extra={"x-workstream-action-id": ActionId.PROJECT_REVIEW_POLICY_UPDATE.value},
)
async def replace_review_policy(
    project_id: UUID,
    guide_id: UUID,
    payload: ReviewPolicyInput,
    if_match: IF_MATCH_HEADER,
    response: Response,
    authorization: Annotated[
        tuple[UUID, ResolvedActor, PreparedAuthorizationService],
        Depends(policy_authorization),
    ],
    session: Annotated[AsyncSession, Depends(get_db_session)],
):
    """Append and select one authorized review-policy version."""
    key, resolved, prepared = authorization
    try:
        outcome = await ProjectPolicyMutationService(session).replace_review_policy(
            resolved, prepared, key, if_match, project_id, guide_id, payload
        )
        return await _finish(session, response, outcome)
    except ProjectServiceError as exc:
        await session.rollback()
        raise _error(exc) from exc


@router.put(
    "/{project_id}/guides/{guide_id}/revision-policy",
    response_model=RevisionPolicyResponse,
    openapi_extra={"x-workstream-action-id": ActionId.PROJECT_REVISION_POLICY_UPDATE.value},
)
async def replace_revision_policy(
    project_id: UUID,
    guide_id: UUID,
    payload: RevisionPolicyInput,
    if_match: IF_MATCH_HEADER,
    response: Response,
    authorization: Annotated[
        tuple[UUID, ResolvedActor, PreparedAuthorizationService],
        Depends(policy_authorization),
    ],
    session: Annotated[AsyncSession, Depends(get_db_session)],
):
    """Append and select one authorized revision-policy version."""
    key, resolved, prepared = authorization
    try:
        outcome = await ProjectPolicyMutationService(session).replace_revision_policy(
            resolved, prepared, key, if_match, project_id, guide_id, payload
        )
        return await _finish(session, response, outcome)
    except ProjectServiceError as exc:
        await session.rollback()
        raise _error(exc) from exc
