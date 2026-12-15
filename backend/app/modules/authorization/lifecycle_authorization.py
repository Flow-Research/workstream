"""Live system Operator preparation for the sole REV lifecycle controller."""

from contextlib import asynccontextmanager
from uuid import UUID

from app.modules.authorization.api import AuthorizationDenied as BoundaryDenied
from app.modules.authorization.catalogue import ACTION_BY_ID, ActionAvailability, PermissionId
from app.modules.authorization.domain.lifecycle import (
    ACTION,
    ReviewLifecycleActivationContract,
    ReviewLifecyclePrepareDenialResourceContext,
    ReviewLifecycleStatusReadResourceContext,
)
from app.modules.authorization.kernel import AuthorizationService
from app.modules.authorization.prepared import PreparedAuthorizationService
from app.modules.authorization.repository import AdminAuthorizationRepository
from app.modules.authorization.runtime import (
    ActorKind,
    ActorStatus,
    AuthorizationDenialCode,
    AuthorizationDenied,
    HumanAuthorizationContext,
    IdentityLinkStatus,
    PreparedAuthorizationInput,
    PreparedAuthorizationUnsupported,
    PreparedAuthorityScope,
    PreparedAuthorityScopeKind,
)
from app.modules.authorization.schemas import AdminRole
from app.modules.reviews.api.lifecycle import LifecycleAuthorityReceipt, LifecycleTransitionCommand


class _PreparedLifecycle:
    def __init__(self, service, handle, caller_input):
        self._service, self._handle, self._input = service, handle, caller_input

    async def consume_new(self, facts):
        resource = ReviewLifecycleActivationContract(resource_id=facts.command.singleton_id, facts=facts)
        decision = await self._service.consume(self._handle, ACTION, self._input, resource)
        return LifecycleAuthorityReceipt(
            decision_event_id=decision.decision_id,
            resource_context_digest=decision.resource_context_digest,
        )

    async def validate_replay(self, facts, decision_id):
        resource = ReviewLifecycleActivationContract(resource_id=facts.command.singleton_id, facts=facts)
        await self._service.validate_replay(self._handle, ACTION, self._input, resource, decision_id)


def _denial_code_for_context(context, exc: Exception) -> AuthorizationDenialCode:
    """Resolve the canonical AUTH denial code, preferring the locked authorization outcome."""
    if isinstance(exc, PreparedAuthorizationUnsupported):
        return exc.denial_code
    if isinstance(exc, AuthorizationDenied) and exc.decision.denial_code is not None:
        return exc.decision.denial_code
    if getattr(context, "identity_link_status", None) is IdentityLinkStatus.REVOKED:
        return AuthorizationDenialCode.IDENTITY_LINK_REVOKED
    if getattr(context, "actor_status", None) is ActorStatus.DEACTIVATED:
        return AuthorizationDenialCode.ACTOR_DEACTIVATED
    if getattr(context, "actor_status", None) is ActorStatus.SUSPENDED:
        return AuthorizationDenialCode.ACTOR_SUSPENDED
    return AuthorizationDenialCode.PERMISSION_NOT_GRANTED


class LifecycleAuthorizationAdapter:
    """Explicit request-local AUTH composition; command actor selectors are untrusted."""

    def __init__(self, session, context):
        self._session, self._context = session, context

    async def authorize_status_read(self, correlation_id: UUID) -> None:
        """Authorize system-Operator status read; record canonical denials without forging transition allows."""
        context = self._context.model_copy(update={"correlation_id": correlation_id})
        repository = AdminAuthorizationRepository(self._session)
        kernel = AuthorizationService(self._session, context, admin_repository=repository)
        denial, refreshed, revalidated = await self._evaluate_status_read(repository, context)
        if denial is not None:
            await kernel._complete_decision(
                action=ACTION_BY_ID[ACTION],
                denial=denial,
                resource_context=ReviewLifecycleStatusReadResourceContext(
                    resource_id=correlation_id,
                ),
                context=refreshed,
                matched_kind=None,
                matched_grant_id=None,
                matched_project_id=None,
                revalidated=revalidated,
            )

    @staticmethod
    async def _evaluate_status_read(repository: AdminAuthorizationRepository, context):
        if type(context) is not HumanAuthorizationContext:
            return AuthorizationDenialCode.PERMISSION_NOT_GRANTED, context, False
        lifecycle = AuthorizationService._lifecycle_denial(context)
        if lifecycle is not None:
            return lifecycle, context, False
        if ACTION_BY_ID[ACTION].availability is not ActionAvailability.ACTIVE:
            return AuthorizationDenialCode.ACTION_UNAVAILABLE, context, False
        locked = await repository.lock_request_actor(
            context.identity_link_id,
            context.actor_profile_id,
        )
        if locked is None:
            return AuthorizationDenialCode.IDENTITY_LINK_REVOKED, context, True
        link, profile = locked
        if profile.actor_kind != ActorKind.HUMAN.value:
            return AuthorizationDenialCode.PERMISSION_NOT_GRANTED, context, True
        refreshed = HumanAuthorizationContext(
            actor_profile_id=UUID(profile.id),
            actor_kind=ActorKind(profile.actor_kind),
            actor_status=ActorStatus(profile.status),
            identity_link_id=UUID(link.id),
            identity_link_status=IdentityLinkStatus(link.status),
            request_id=context.request_id,
            correlation_id=context.correlation_id,
        )
        lifecycle = AuthorizationService._lifecycle_denial(refreshed)
        if lifecycle is not None:
            return lifecycle, refreshed, True
        grant = await repository.find_effective_grant(
            refreshed.actor_profile_id,
            PermissionId.OPERATIONS_RECONCILE_RUN,
            scope_project_id=None,
            system_scope_only=True,
            for_update=True,
            allowed_roles=(AdminRole.OPERATOR,),
        )
        if grant is None:
            return AuthorizationDenialCode.PERMISSION_NOT_GRANTED, refreshed, True
        return None, refreshed, True

    async def record_transition_denial(
        self,
        command: LifecycleTransitionCommand,
        denial_exc: Exception,
    ) -> None:
        """Persist canonical SensitiveAuthorizationDenied evidence in a clean transaction."""
        context = self._context.model_copy(update={"correlation_id": command.operation_id})
        repository = AdminAuthorizationRepository(self._session)
        kernel = AuthorizationService(self._session, context, admin_repository=repository)
        service = PreparedAuthorizationService(self._session, context, kernel, repository)
        caller_input = PreparedAuthorizationInput(
            idempotency_key=command.operation_id,
            request_value=command.model_dump(mode="json"),
        )
        denial_resource = ReviewLifecyclePrepareDenialResourceContext(
            resource_id=command.singleton_id,
            command=command,
        )
        denial = PreparedAuthorizationUnsupported(_denial_code_for_context(context, denial_exc))
        try:
            await service.deny_unsupported(ACTION, caller_input, denial_resource, denial)
        except AuthorizationDenied:
            return
        finally:
            service.close()

    @asynccontextmanager
    async def lock_scope(self, command):
        context = self._context
        if (
            type(context) is not HumanAuthorizationContext
            or context.actor_profile_id != command.actor_profile_id
            or context.identity_link_id != command.identity_link_id
        ):
            raise BoundaryDenied("lifecycle authority denied")
        context = context.model_copy(update={"correlation_id": command.operation_id})
        repository = AdminAuthorizationRepository(self._session)
        kernel = AuthorizationService(self._session, context, admin_repository=repository)
        service = PreparedAuthorizationService(self._session, context, kernel, repository)
        caller_input = PreparedAuthorizationInput(
            idempotency_key=command.operation_id, request_value=command.model_dump(mode="json"),
        )
        try:
            handle = await service.prepare(
                ACTION, caller_input, PreparedAuthorityScope(kind=PreparedAuthorityScopeKind.SYSTEM),
            )
            yield _PreparedLifecycle(service, handle, caller_input)
        finally:
            service.close()
