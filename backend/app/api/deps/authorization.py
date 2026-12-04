"""FastAPI composition root for request-scoped local authorization."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
import logging
from typing import Annotated
from uuid import UUID

from fastapi import Depends, Request, status
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.auth import (
    actor_registry_http_error,
    actor_registry_unavailable_error,
    get_auth_verification_result,
)
from app.api.deps.rate_controls import enforce_rate_control, get_rate_control_service
from app.api.deps.api_controls import enforce_authorization_read_rate_limit
from app.core.api_controls import StructuredHTTPException, request_ids
from app.db.session import get_db_session
from app.modules.actors.api import ServiceIdentity
from app.modules.actors.service import (
    ActorRegistryError,
    ActorService,
    ResolvedActor,
    UnsupportedSubjectKind,
)
from app.modules.api_controls.service import (
    ADMIN_MUTATION_SCOPE,
    AUTHORIZATION_READ_SCOPE,
    FIRST_ACCESS_SCOPE,
    RateControlService,
)
from app.modules.authorization.kernel import AuthorizationService
from app.modules.authorization.api import ActorIdentityFacts, ActorKind as PublicActorKind
from app.modules.authorization.prepared import PreparedAuthorizationService
from app.modules.authorization.repository import AdminAuthorizationRepository
from app.modules.authorization.runtime import (
    ActorKind,
    ActorAuthorizationContextResourceContext,
    ActorSelfResourceContext,
    ActorStatus,
    AuthorizationContext,
    AuthorizationDenied,
    AuthorizationEvidenceUnavailable,
    HumanAuthorizationContext,
    IdentityLinkStatus,
    ProjectReadResourceContext,
    ProjectDiagnosticReadResourceContext,
    ServiceAuthorizationContext,
)
from app.modules.authorization.catalogue import (
    ActionId, CONTRIBUTOR_READ_ACTIONS, PROJECT_MANAGEMENT_READ_ACTIONS, TASK_CONCEALED_READ_ACTIONS,
    HISTORY_READ_ACTIONS,
)
from app.schemas.auth import AuthVerificationResult

logger = logging.getLogger(__name__)


def _authorization_context(
    resolved: ResolvedActor,
    request_id: UUID,
    correlation_id: UUID,
) -> AuthorizationContext:
    """Project canonical actor rows into the strict request context."""
    common = dict(
        actor_profile_id=UUID(resolved.profile.id),
        actor_status=ActorStatus(resolved.profile.status),
        identity_link_id=UUID(resolved.identity_link.id),
        identity_link_status=IdentityLinkStatus(resolved.identity_link.status),
        request_id=request_id,
        correlation_id=correlation_id,
    )
    if resolved.profile.actor_kind == ActorKind.SERVICE:
        return ServiceAuthorizationContext(
            actor_kind=ActorKind.SERVICE,
            service_identity=ServiceIdentity(resolved.profile.service_identity),
            **common,
        )
    return HumanAuthorizationContext(actor_kind=ActorKind.HUMAN, **common)


async def get_authorization_actor(
    request: Request,
    result: Annotated[AuthVerificationResult, Depends(get_auth_verification_result)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    rate_control: Annotated[RateControlService, Depends(get_rate_control_service)],
) -> ResolvedActor:
    """Resolve an exact human or fixed-service target before kernel lifecycle denial."""
    return await resolve_authorization_actor(request, result, session, rate_control)


async def get_task_import_batch_commands(
    request: Request,
    resolved: Annotated[ResolvedActor, Depends(get_authorization_actor)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> AsyncIterator[object]:
    """Compose one root and restage denials only through their actual issuing owner."""
    from app.adapters.artifacts import task_import_source_commands
    from app.adapters.audit import task_transition_audit
    from app.adapters.auth import task_authorization
    from app.adapters.tasks import task_import_batch_commands
    from app.modules.artifacts.api.task_import_source import TaskImportSourceAuthorityDenied, TaskImportSourceError
    from app.modules.tasks.api import TaskAuthorityDenied
    from app.modules.tasks.api.task_import import TaskImportBatchAuthorityDenied

    request_id, correlation_id = (UUID(value) for value in request_ids(request))
    context = _authorization_context(resolved, request_id, correlation_id)
    await session.rollback()
    authority = task_authorization(session, context)
    source = task_import_source_commands(session, settings=request.app.state.settings, context=context)
    try:
        yield task_import_batch_commands(
            session, settings=request.app.state.settings, authorization=authority,
            audit=task_transition_audit(session), actor_profile_id=context.actor_profile_id,
            identity_link_id=context.identity_link_id, source=source,
        )
    except (TaskAuthorityDenied, TaskImportBatchAuthorityDenied, TaskImportSourceAuthorityDenied) as exc:
        await session.rollback()
        try:
            if isinstance(exc, TaskImportSourceAuthorityDenied):
                await source.restage_denial(exc)
            else:
                await authority.restage_denial(exc)
            await session.commit()
        except (AuthorizationEvidenceUnavailable, SQLAlchemyError) as evidence_error:
            await session.rollback()
            raise StructuredHTTPException(
                status_code=503, detail="Task import authority unavailable", error_code="task_import_authority_unavailable",
                error_message="Task import authority unavailable", retryable=True,
            ) from evidence_error
        concealed = request.method == "GET"
        raise StructuredHTTPException(
            status_code=404 if concealed else 403,
            detail="Task import batch not found" if concealed else "Task import authority denied",
            error_code="task_import_batch_not_found" if concealed else "permission_not_granted",
            error_message="Task import batch not found" if concealed else "Task import authority denied",
        ) from exc
    except TaskImportSourceError as exc:
        from app.api.task_import import task_import_source_error
        raise task_import_source_error(exc) from exc
    except (AuthorizationEvidenceUnavailable, SQLAlchemyError) as exc:
        await session.rollback()
        raise StructuredHTTPException(
            status_code=503, detail="Task import authority unavailable", error_code="task_import_authority_unavailable",
            error_message="Task import authority unavailable", retryable=True,
        ) from exc
    finally:
        if session.in_transaction():
            await session.rollback()


async def get_task_commands(
    request: Request,
    resolved: Annotated[ResolvedActor, Depends(get_authorization_actor)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> AsyncIterator[object]:
    from app.adapters.audit import task_transition_audit
    from app.adapters.auth import task_authorization
    from app.adapters.tasks import task_commands
    from app.modules.tasks.api import TaskAuthorityDenied
    from app.adapters.artifacts import PendingSubmissionReader
    from app.modules.tasks.api.pending_submission import PendingSubmissionOperationUnavailable

    request_id, correlation_id = (UUID(value) for value in request_ids(request))
    context = _authorization_context(resolved, request_id, correlation_id)
    # Identity provisioning is committed by its owner. Discard its read-only
    # refresh transaction before TASK takes the sole command transaction.
    await session.rollback()
    authority = task_authorization(session, context)
    try:
        yield task_commands(
            session,
            settings=request.app.state.settings,
            authorization=authority,
            audit=task_transition_audit(session),
            actor_profile_id=context.actor_profile_id,
            pending_submissions=PendingSubmissionReader(session, context),
        )
    except TaskAuthorityDenied as exc:
        await session.rollback()
        try:
            if await authority.restage_denial(exc):
                await session.commit()
        except (AuthorizationEvidenceUnavailable, SQLAlchemyError) as evidence_error:
            await session.rollback()
            raise StructuredHTTPException(
                status_code=503,
                detail="Task authority unavailable",
                error_code="task_authority_unavailable",
                error_message="Task authority unavailable",
                retryable=True,
            ) from evidence_error
        if isinstance(exc.__cause__, AuthorizationDenied) and exc.__cause__.decision.action_id in TASK_CONCEALED_READ_ACTIONS:
            raise authorization_http_error(exc.__cause__) from exc
        raise StructuredHTTPException(
            status_code=403,
            detail="Task authority denied",
            error_code="permission_not_granted",
            error_message=("This task action is unavailable. Check the current task status and your "
                           "project permissions before trying again."),
        ) from exc
    except (AuthorizationEvidenceUnavailable, SQLAlchemyError, PendingSubmissionOperationUnavailable) as exc:
        await session.rollback()
        raise StructuredHTTPException(
            status_code=503,
            detail="Task authority unavailable",
            error_code="task_authority_unavailable",
            error_message="Task authority unavailable",
            retryable=True,
        ) from exc
    finally:
        if session.in_transaction():
            await session.rollback()


async def get_authorization_actor_identity(
    resolved: Annotated[ResolvedActor, Depends(get_authorization_actor)],
) -> ActorIdentityFacts:
    """Project the resolved request actor into the dependency-safe AUTH facts."""
    service_identity = resolved.profile.service_identity
    return ActorIdentityFacts(
        actor_profile_id=UUID(resolved.profile.id),
        identity_link_id=UUID(resolved.identity_link.id),
        actor_kind=(
            PublicActorKind.SERVICE
            if resolved.profile.actor_kind == ActorKind.SERVICE
            else PublicActorKind.HUMAN
        ),
        service_identity=service_identity,
    )


async def resolve_authorization_actor(
    request: Request,
    result: AuthVerificationResult,
    session: AsyncSession,
    rate_control: RateControlService,
) -> ResolvedActor:
    """Resolve an actor after any route-specific pre-provisioning prerequisites."""
    if result.token.subject_kind not in {"human", "service"}:
        raise actor_registry_http_error(UnsupportedSubjectKind("Unsupported subject kind"))
    service = ActorService(session)
    try:
        if result.token.subject_kind == "service":
            return await service.resolve_service_for_authorization(result.token)
        existing = await service.find_actor_for_authorization(result.token)
        if existing is None:
            if session.in_transaction():
                await session.rollback()
            settings = request.app.state.settings
            await enforce_rate_control(
                request=request,
                result=result,
                service=rate_control,
                control_scope=FIRST_ACCESS_SCOPE,
                limit=settings.api_first_access_rate_limit,
                window_seconds=settings.api_first_access_rate_window_seconds,
            )
        if existing is not None:
            resolved = existing
        else:
            request_id, correlation_id = request_ids(request)
            resolved = await service.resolve_actor_for_authorization(
                result.token,
                request_id=UUID(request_id),
                correlation_id=UUID(correlation_id),
            )
        app_state = getattr(getattr(request, "app", None), "state", None)
        req_settings = getattr(app_state, "settings", None)
        if (
            req_settings is not None
            and getattr(req_settings, "database_url", None)
            and rate_control is not None
        ):
            # Release the actor-lookup DB connection before RateControlService opens its own session.
            if session.in_transaction():
                session_info = getattr(session, "info", None)
                if isinstance(session_info, dict):
                    session_info["_workstream_actor_read_commit"] = True
                try:
                    await session.commit()
                finally:
                    if isinstance(session_info, dict):
                        session_info.pop("_workstream_actor_read_commit", None)
            method = getattr(request, "method", "GET").upper()
            if method in {"GET", "HEAD", "OPTIONS"}:
                await enforce_rate_control(
                    request=request,
                    result=result,
                    service=rate_control,
                    control_scope=AUTHORIZATION_READ_SCOPE,
                    limit=req_settings.api_authorization_read_rate_limit,
                    window_seconds=req_settings.api_authorization_read_rate_window_seconds,
                )
            else:
                await enforce_rate_control(
                    request=request,
                    result=result,
                    service=rate_control,
                    control_scope=ADMIN_MUTATION_SCOPE,
                    limit=req_settings.api_admin_mutation_rate_limit,
                    window_seconds=req_settings.api_admin_mutation_rate_window_seconds,
                )
        return resolved
    except ActorRegistryError as exc:
        await session.rollback()
        raise actor_registry_http_error(exc) from exc
    except SQLAlchemyError as exc:
        await session.rollback()
        logger.exception("authorization actor resolution failed")
        raise actor_registry_unavailable_error() from exc


def authorization_http_error(exc: AuthorizationDenied) -> StructuredHTTPException:
    """Translate a bounded decision without exposing internal catalogue state."""
    messages = {
        "identity_link_revoked": "Identity link is revoked",
        "actor_deactivated": "Actor is deactivated",
        "actor_suspended": "Actor is suspended",
        "resource_guard_denied": "Resource guard denied",
        "permission_not_granted": "Permission not granted",
        "scope_not_authorized": "Scope not authorized",
        "self_grant_forbidden": "Self grant is forbidden",
        "self_role_revoke_forbidden": "Self role revocation is forbidden",
        "actor_not_found": "Actor not found",
        "grant_not_found": "Grant not found",
        "resource_not_found": "Resource not found",
    }
    concealed_project_reads = {
        ActionId.TASK_QUEUE_READ, ActionId.PROJECT_TASK_QUEUE_READ, ActionId.OPERATIONS_TASK_QUEUE_READ,
        ActionId.PROJECT_CONTRIBUTOR_CANDIDATE_LIST,
        ActionId.PROJECT_ROLE_GRANT_LIST,
        ActionId.PROJECT_ROLE_GRANT_READ,
        ActionId.PROJECT_READ,
        ActionId.PROJECT_CATALOGUE_LIST,
        ActionId.ACTOR_AUTHORIZATION_CONTEXT_READ,
        ActionId.PROJECT_SETUP_RUN_READ,
        ActionId.PROJECT_GUIDE_SUFFICIENCY_REPORT_LIST,
        ActionId.PROJECT_GUIDE_SUFFICIENCY_REPORT_READ,
        ActionId.PROJECT_SUBMISSION_ARTIFACT_POLICY_LIST,
        ActionId.PROJECT_SUBMISSION_ARTIFACT_POLICY_READ,
        ActionId.PROJECT_EFFECTIVE_SUBMISSION_ARTIFACT_POLICY_READ,
        ActionId.PROJECT_PRE_SUBMIT_CHECKER_POLICY_READ,
        ActionId.PROJECT_ACTIVE_GUIDE_READ,
    }
    if exc.decision.action_id in (
        concealed_project_reads | TASK_CONCEALED_READ_ACTIONS | HISTORY_READ_ACTIONS | CONTRIBUTOR_READ_ACTIONS
        | PROJECT_MANAGEMENT_READ_ACTIONS
    ):
        return StructuredHTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Project authorization resource not found",
            error_code="project_authorization_resource_not_found",
            error_message="Project authorization resource not found",
        )
    code = exc.public_code
    message = messages[code]
    status_code = (
        status.HTTP_404_NOT_FOUND
        if code in {"actor_not_found", "grant_not_found", "resource_not_found"}
        else status.HTTP_403_FORBIDDEN
    )
    return StructuredHTTPException(
        status_code=status_code,
        detail=message,
        error_code=code,
        error_message=message,
    )


async def enforce_human_authorization_read(
    _rate_control: Annotated[None, Depends(enforce_authorization_read_rate_limit)],
    result: Annotated[AuthVerificationResult, Depends(get_auth_verification_result)],
) -> None:
    """Consume rate first, then conceal every nonhuman authorization read."""
    if result.token.subject_kind != "human":
        raise StructuredHTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Project authorization resource not found",
            error_code="project_authorization_resource_not_found",
            error_message="Project authorization resource not found",
        )


async def get_authorization_service(
    request: Request,
    resolved: Annotated[ResolvedActor, Depends(get_authorization_actor)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> AsyncIterator[AuthorizationService]:
    """Yield one service and own final decision transaction cleanup."""
    request_id, correlation_id = (UUID(value) for value in request_ids(request))
    service = _compose_authorization_service(resolved, session, request_id, correlation_id)
    actor_service = ActorService(session)

    context = _authorization_context(resolved, request_id, correlation_id)
    try:
        if (
            isinstance(context, ServiceAuthorizationContext)
            and context.actor_status is ActorStatus.ACTIVE
            and context.identity_link_status is IdentityLinkStatus.ACTIVE
        ):
            await actor_service.touch_after_authorization(resolved)
        yield service
    except AuthorizationDenied as exc:
        await session.rollback()
        try:
            await service._restage_denial(exc.decision)
            await session.commit()
        except (AuthorizationEvidenceUnavailable, SQLAlchemyError) as persistence_error:
            await session.rollback()
            raise actor_registry_unavailable_error() from persistence_error
        raise authorization_http_error(exc) from exc
    except AuthorizationEvidenceUnavailable as exc:
        await session.rollback()
        raise actor_registry_unavailable_error() from exc
    except SQLAlchemyError as exc:
        await session.rollback()
        logger.exception("authorization decision transaction failed")
        raise actor_registry_unavailable_error() from exc
    except BaseException:
        await session.rollback()
        raise
    else:
        if session.in_transaction():
            await session.rollback()


def _compose_authorization_service(
    resolved: ResolvedActor,
    session: AsyncSession,
    request_id: UUID,
    correlation_id: UUID,
    admin_repository: AdminAuthorizationRepository | None = None,
) -> AuthorizationService:
    """Build the shared kernel without assigning transaction ownership."""
    actor_service = ActorService(session)

    async def revalidate_actor_self(
        context: AuthorizationContext,
        resource: (
            ActorSelfResourceContext
            | ActorAuthorizationContextResourceContext
            | ProjectReadResourceContext
            | ProjectDiagnosticReadResourceContext
        ),
    ) -> AuthorizationContext:
        """Rebuild actor state from exact rows locked in the caller transaction."""
        if (
            isinstance(
                resource, (ActorSelfResourceContext, ActorAuthorizationContextResourceContext)
            )
            and resource.resource_id != context.actor_profile_id
        ):
            return context
        locked = await actor_service.lock_actor_self_for_authorization(resolved)
        return _authorization_context(locked, request_id, correlation_id)

    async def revalidate_service(
        context: ServiceAuthorizationContext,
        _action_id: ActionId,
    ) -> ServiceAuthorizationContext | None:
        """Rebuild fixed-service authority from exact locked actor rows."""
        try:
            locked = await actor_service.lock_actor_for_authorization(resolved)
            refreshed = _authorization_context(locked, request_id, correlation_id)
        except (RuntimeError, ValueError):
            return None
        if not isinstance(refreshed, ServiceAuthorizationContext):
            return None
        if refreshed.service_identity is not context.service_identity:
            return None
        return refreshed

    context = _authorization_context(resolved, request_id, correlation_id)
    return AuthorizationService(
        session,
        context,
        revalidate_actor_self=revalidate_actor_self,
        revalidate_service=revalidate_service,
        admin_repository=admin_repository,
    )


async def get_prepared_authorization_service(
    request: Request,
    resolved: Annotated[ResolvedActor, Depends(get_authorization_actor)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> AsyncIterator[PreparedAuthorizationService]:
    """Compose one request-local prepared service without taking commit ownership."""
    async with prepared_authorization_service(request, resolved, session) as service:
        yield service


@asynccontextmanager
async def prepared_authorization_service(
    request: Request,
    resolved: ResolvedActor,
    session: AsyncSession,
) -> AsyncIterator[PreparedAuthorizationService]:
    """Yield PREP around an actor resolved by the caller's dependency chain."""
    request_id, correlation_id = (UUID(value) for value in request_ids(request))
    context = _authorization_context(resolved, request_id, correlation_id)
    repository = AdminAuthorizationRepository(session)
    authorization = _compose_authorization_service(
        resolved, session, request_id, correlation_id, repository
    )
    service = PreparedAuthorizationService(
        session,
        context,
        authorization,
        repository,
    )
    try:
        yield service
    except AuthorizationDenied as exc:
        await session.rollback()
        try:
            await authorization._restage_denial(exc.decision)
            await session.commit()
        except (AuthorizationEvidenceUnavailable, SQLAlchemyError) as persistence_error:
            await session.rollback()
            raise actor_registry_unavailable_error() from persistence_error
        raise authorization_http_error(exc) from exc
    except AuthorizationEvidenceUnavailable as exc:
        await session.rollback()
        raise actor_registry_unavailable_error() from exc
    except SQLAlchemyError as exc:
        await session.rollback()
        logger.exception("prepared authorization transaction failed")
        raise actor_registry_unavailable_error() from exc
    except BaseException:
        await session.rollback()
        raise
    else:
        if session.in_transaction():
            await session.rollback()
    finally:
        service.close()


async def get_task_queue_authorization(
    request: Request,
    authority: Annotated[AuthorizationService, Depends(get_authorization_service)],
):
    """Reuse the existing decision transaction and denial-restaging owner."""
    from app.adapters.auth import task_queue_authorization
    return task_queue_authorization(authority, request.app.state.settings.pagination_cursor_hmac_secret)


async def find_active_finance_authority_grant_id(
    session: AsyncSession,
    actor_profile_id: UUID,
    *,
    project_id: UUID | None = None,
    identity_link_id: UUID | None = None,
) -> UUID | None:
    """Return the active finance_authority AdminRoleGrant.id covering system or project."""
    return await AdminAuthorizationRepository(session).find_active_admin_grant_id(
        actor_profile_id=actor_profile_id,
        role="finance_authority",
        project_id=project_id,
        identity_link_id=identity_link_id,
    )


async def has_any_active_finance_authority_grant(
    session: AsyncSession,
    actor_profile_id: UUID,
    *,
    identity_link_id: UUID | None = None,
) -> bool:
    """Return True if an active human actor holds any active system or project finance_authority grant."""
    return await AdminAuthorizationRepository(session).has_any_active_admin_role(
        actor_profile_id=actor_profile_id,
        role="finance_authority",
        identity_link_id=identity_link_id,
    )


async def has_active_finance_authority_grant(
    session: AsyncSession,
    actor_profile_id: UUID,
    *,
    project_id: UUID | None = None,
    identity_link_id: UUID | None = None,
) -> bool:
    """Check active human finance_authority grant via the canonical AUTH repository."""
    return (
        await find_active_finance_authority_grant_id(
            session,
            actor_profile_id,
            project_id=project_id,
            identity_link_id=identity_link_id,
        )
        is not None
    )
