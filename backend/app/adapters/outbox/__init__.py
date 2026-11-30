"""Explicit composition of the shared delivery owner; feature registration is separate."""

from collections.abc import Callable, Mapping
from typing import Literal
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.modules.authorization.api.outbox_dispatch import OutboxDispatchAuthorizationPort
from app.modules.outbox.api import (
    DeliveryOptions,
    FinalizedUnknownDeliveryPort,
    InvocationFencePort,
    OutboxAppendPort,
)
from app.modules.outbox.delivery import OutboxDelivery, CommittedInvocationReader
from app.modules.outbox.delivery_repository import DeliveryRepository
from app.modules.outbox.registry import HandlerRegistry


def outbox_invocation_fence(session: AsyncSession) -> InvocationFencePort:
    """Use the existing owner's locks in the caller's effect transaction."""
    return DeliveryRepository(session)


def finalized_unknown_deliveries(session: AsyncSession) -> FinalizedUnknownDeliveryPort:
    """Expose exact terminal UNKNOWN observation through OUTBOX's public port."""
    return DeliveryRepository(session)


def outbox_delivery(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    authorization_factory: Callable[[AsyncSession], OutboxDispatchAuthorizationPort],
    registry: HandlerRegistry,
    options: DeliveryOptions,
    event_options: Mapping[tuple[str, int], DeliveryOptions] | None = None,
    excluded_events: frozenset[tuple[str, int]] = frozenset(),
) -> OutboxDelivery:
    """No default authority, installed handler, worker or runtime discovery."""
    return OutboxDelivery(
        session_factory,
        authorization_factory=authorization_factory,
        registry=registry,
        options=options,
        event_options=event_options,
        excluded_events=excluded_events,
    )


def production_outbox_delivery(
    session_factory, *, worker_group: Literal["post", "finalization", "feedback"] | None = None,
):
    """Compose all handlers for discovery, or one explicit worker group for delivery."""
    from app.adapters.artifacts import worker_post_submission_materialization
    from app.adapters.artifacts import (
        worker_submission_finalization_handler, worker_submission_finalization_recovery_handler,
    )
    from app.modules.artifacts.api.submission_recovery import FINALIZATION_RECOVERY_EVENT
    from app.modules.artifacts.api.submission_finalization import SUBMISSION_FINALIZATION_DELIVERY_LEASE_SECONDS
    from app.adapters.auth import (
        outbox_dispatch_authorization,
        assignment_invalidation_authorization,
        revision_expiry_authorization,
    )
    from app.adapters.tasks import (
        TransactionalAssignmentInvalidationHandler,
        TransactionalTaskRevisionExpiryHandler,
        TransactionalTaskRevisionExpiredNoticeHandler,
        TransactionalTaskRevisionBlockedNoticeHandler,
        TransactionalTaskRevisionExhaustedNoticeHandler,
        evaluation_completion_handler,
        evaluation_request_handler,
        submission_feedback_email_handler,
    )
    from app.adapters.checkers import post_submit_delivery_reconciliation_handler
    from app.modules.checkers.api.delivery_reconciliation import (
        POST_SUBMIT_DELIVERY_RECONCILIATION_EVENT as RECONCILIATION_EVENT,
    )
    from app.modules.checkers.api.execution import COMPLETION_EVENT, REQUEST_EVENT
    from app.modules.checkers.api.external_policy import (
        SELECTED_POST_DELIVERY_LEASE_SECONDS,
    )
    from app.modules.tasks.api.assignment_invalidation import ASSIGNMENT_INVALIDATION_EVENT
    from app.modules.tasks.api.revision_exhaustion import REVISION_EXHAUSTED_EVENT
    from app.modules.tasks.api.revision_expiry import (
        REVISION_EXPIRY_EVENT, REVISION_EXPIRED_EVENT, REVISION_CONTEXT_BLOCKED_EVENT,
    )
    from app.core.config import get_settings
    from app.modules.tasks.api.routing_outcome import SUBMISSION_FEEDBACK_EMAIL_EVENT

    finalization_options = DeliveryOptions(lease_seconds=SUBMISSION_FINALIZATION_DELIVERY_LEASE_SECONDS)
    feedback_options = DeliveryOptions(lease_seconds=60, handler_timeout_seconds=20,
                                       retry_base_seconds=60)
    feedback_key = (SUBMISSION_FEEDBACK_EMAIL_EVENT, 1)
    settings = get_settings()
    entries = [
        (
            "SubmissionFinalizationRequested",
            1,
            worker_submission_finalization_handler(
                sessions=session_factory, delivery_options=finalization_options,
            ),
        ),
        (
            FINALIZATION_RECOVERY_EVENT,
            1,
            worker_submission_finalization_recovery_handler(
                sessions=session_factory, delivery_options=finalization_options,
            ),
        ),
        (
            ASSIGNMENT_INVALIDATION_EVENT,
            1,
            TransactionalAssignmentInvalidationHandler(
                session_factory,
                observer=CommittedInvocationReader(session_factory),
                authorization_factory=assignment_invalidation_authorization,
            ),
        ),
        (
            REVISION_EXPIRY_EVENT,
            1,
            TransactionalTaskRevisionExpiryHandler(
                session_factory,
                observer=CommittedInvocationReader(session_factory),
                authorization_factory=revision_expiry_authorization,
            ),
        ),
        (
            REVISION_EXPIRED_EVENT,
            1,
            TransactionalTaskRevisionExpiredNoticeHandler(
                session_factory,
                observer=CommittedInvocationReader(session_factory),
            ),
        ),
        (
            REVISION_CONTEXT_BLOCKED_EVENT,
            1,
            TransactionalTaskRevisionBlockedNoticeHandler(
                session_factory,
                observer=CommittedInvocationReader(session_factory),
            ),
        ),
        (
            REVISION_EXHAUSTED_EVENT,
            1,
            TransactionalTaskRevisionExhaustedNoticeHandler(
                session_factory,
                observer=CommittedInvocationReader(session_factory),
            ),
        ),
        (
            REQUEST_EVENT,
            1,
            evaluation_request_handler(
                sessions=session_factory,
                materialization=worker_post_submission_materialization(
                    sessions=session_factory
                ),
            ),
        ),
        (
            COMPLETION_EVENT,
            1,
            evaluation_completion_handler(sessions=session_factory),
        ),
        (
            RECONCILIATION_EVENT,
            1,
            post_submit_delivery_reconciliation_handler(
                sessions=session_factory,
                materialization=worker_post_submission_materialization(
                    sessions=session_factory
                ),
            ),
        ),
    ]
    welcome_key = ("ProjectRoleGrantWelcomeEmailRequested", 1)
    admin_welcome_key = ("AdminRoleGrantWelcomeEmailRequested", 1)
    if settings.submission_feedback_email_enabled:
        observer = CommittedInvocationReader(session_factory)
        entries.append((*feedback_key, submission_feedback_email_handler(
            session_factory, observer=observer, settings=settings,
        )))
        entries.append((*welcome_key, _project_role_welcome_email_handler(
            session_factory, observer=observer, settings=settings,
        )))
        entries.append((*admin_welcome_key, _admin_role_welcome_email_handler(
            session_factory, observer=observer, settings=settings,
        )))
    finalization_keys = frozenset({("SubmissionFinalizationRequested", 1), (FINALIZATION_RECOVERY_EVENT, 1)})
    feedback_keys = frozenset({feedback_key, welcome_key, admin_welcome_key})
    replay_safe = finalization_keys | feedback_keys | {
        (REVISION_EXPIRY_EVENT, 1), (REVISION_EXPIRED_EVENT, 1), (REVISION_CONTEXT_BLOCKED_EVENT, 1),
        (REVISION_EXHAUSTED_EVENT, 1),
    }
    groups = {
        "finalization": finalization_keys, "feedback": feedback_keys,
        "post": {(kind, version) for kind, version, _handler in entries} - finalization_keys - feedback_keys,
    }
    if worker_group is not None:
        entries = [entry for entry in entries if entry[:2] in groups[worker_group]]
    registry = HandlerRegistry(entries, replay_safe=frozenset(
        (kind, version) for kind, version, _handler in entries if (kind, version) in replay_safe
    ))
    post_options = DeliveryOptions(
        lease_seconds=SELECTED_POST_DELIVERY_LEASE_SECONDS,
        handler_timeout_seconds=None,
        background_heartbeat=True,
    )
    event_options = {
        ("SubmissionFinalizationRequested", 1): finalization_options,
        (FINALIZATION_RECOVERY_EVENT, 1): finalization_options,
        feedback_key: feedback_options,
        welcome_key: feedback_options,
        admin_welcome_key: feedback_options,
        (REQUEST_EVENT, 1): post_options,
        (RECONCILIATION_EVENT, 1): post_options,
    }
    return outbox_delivery(
        session_factory, authorization_factory=outbox_dispatch_authorization,
        registry=registry, options=DeliveryOptions(),
        event_options={key: value for key, value in event_options.items() if key in registry.keys},
    )


def outbox_append(session: AsyncSession) -> OutboxAppendPort:
    """Compose the sole append participant behind its public transaction port."""
    from app.modules.outbox.service import OutboxService

    return OutboxService(session)


def _project_role_welcome_email_handler(sessions, *, observer, settings):
    """Compose the project-role welcome email handler behind the shared Resend adapter."""
    from workstream_external_services import ExternalServiceConfigurationError

    from app.adapters.actors import verified_notification_email
    from app.adapters.submission_feedback_email import submission_feedback_email_factory
    from app.interfaces.submission_feedback_email import RESEND_PROVIDER
    from app.modules.authorization.welcome_email import ProjectRoleGrantWelcomeEmailHandler
    from app.modules.outbox.api import HandlerOutcome

    issuer = settings.token_issuer

    async def recipient(session, actor_id):
        if issuer is None:
            return None
        return await verified_notification_email(session, actor_id, issuer)

    async def handle(envelope):
        try:
            adapter = submission_feedback_email_factory(settings).create(RESEND_PROVIDER)
        except ExternalServiceConfigurationError:
            return HandlerOutcome.REJECT
        return await ProjectRoleGrantWelcomeEmailHandler(
            sessions, observer=observer, recipient=recipient, adapter=adapter,
        )(envelope)

    return handle


def _admin_role_welcome_email_handler(sessions, *, observer, settings):
    """Compose the project-scoped admin-role welcome email handler behind Resend."""
    from workstream_external_services import ExternalServiceConfigurationError

    from app.adapters.actors import verified_notification_email
    from app.adapters.submission_feedback_email import submission_feedback_email_factory
    from app.interfaces.submission_feedback_email import RESEND_PROVIDER
    from app.modules.authorization.welcome_email import AdminRoleGrantWelcomeEmailHandler
    from app.modules.outbox.api import HandlerOutcome

    issuer = settings.token_issuer

    async def recipient(session, actor_id):
        if issuer is None:
            return None
        return await verified_notification_email(session, actor_id, issuer)

    async def handle(envelope):
        try:
            adapter = submission_feedback_email_factory(settings).create(RESEND_PROVIDER)
        except ExternalServiceConfigurationError:
            return HandlerOutcome.REJECT
        return await AdminRoleGrantWelcomeEmailHandler(
            sessions, observer=observer, recipient=recipient, adapter=adapter,
        )(envelope)

    return handle


def committed_invocation_reader(sessions):
    """Expose the existing independent observer without private cross-owner imports."""
    return CommittedInvocationReader(sessions)
