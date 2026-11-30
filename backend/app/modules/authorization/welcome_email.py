"""Send one role-specific welcome email when a project-role grant is issued."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import timedelta
import json
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from workstream_external_services import ExternalServiceAdapterError

from app.interfaces.submission_feedback_email import (
    SubmissionFeedbackEmail,
    SubmissionFeedbackEmailAdapter,
    is_single_mailbox,
)
from app.modules.authorization.models import ProjectRoleGrant
from app.modules.outbox.api import (
    CommittedInvocationPort,
    HandlerOutcome,
    OutboxAppendInput,
    OutboxEventEnvelope,
)

PROJECT_ROLE_GRANT_WELCOME_EMAIL_EVENT = "ProjectRoleGrantWelcomeEmailRequested"
WELCOME_EMAIL_LIFETIME = timedelta(hours=12)


def project_role_grant_welcome_email_event(
    *,
    grant_id: UUID,
    project_id: UUID,
    actor_profile_id: UUID,
    role: str,
    project_name: str,
    correlation_id: str,
    causation_event_id: UUID | None,
) -> OutboxAppendInput:
    """Build the immutable outbox event for a newly issued project-role grant."""
    return OutboxAppendInput(
        event_type=PROJECT_ROLE_GRANT_WELCOME_EMAIL_EVENT,
        event_version=1,
        aggregate_type="project_role_grant",
        aggregate_id=grant_id,
        project_id=project_id,
        correlation_id=correlation_id,
        causation_event_id=causation_event_id,
        idempotency_key=f"project-role-grant-welcome-email:{grant_id}",
        payload={
            "grant_id": str(grant_id),
            "project_id": str(project_id),
            "actor_profile_id": str(actor_profile_id),
            "role": role,
            "project_name": project_name,
        },
    )


def build_welcome_email(
    *,
    event_id: UUID,
    recipient: str,
    project_id: UUID,
    project_name: str,
    role: str,
) -> SubmissionFeedbackEmail:
    """Render distinct plaintext welcome instructions for submitter vs reviewer grants."""
    safe_name = " ".join(project_name.split())[:120] or "your Workstream project"
    if role == "reviewer":
        subject = f"Welcome to {safe_name} | Workstream Reviewer Access"
        text = (
            f"Welcome to {safe_name}!\n\n"
            f"You have been granted Reviewer access on {safe_name}.\n\n"
            "You can inspect the active project guide, review queue, and submitted work "
            "using the Workstream API, CLI, or MCP.\n\n"
            "Quick start (CLI):\n"
            "  workstream me projects\n"
            f"  workstream project task-list {project_id}\n"
        )
    else:
        subject = f"Welcome to {safe_name} | Workstream Submitter Invitation"
        text = (
            f"Welcome to {safe_name}!\n\n"
            f"You have been granted Submitter access on {safe_name} and can now claim "
            "ready tasks and submit work.\n\n"
            "Read the project guide and claim your first ready task using the Workstream "
            "API, CLI, or MCP.\n\n"
            "Quick start (CLI):\n"
            "  workstream me projects\n"
            f"  workstream project tasks ready {project_id}\n"
        )
    return SubmissionFeedbackEmail(
        event_id=event_id,
        recipient=recipient,
        subject=subject,
        text=text,
    )


class ProjectRoleGrantWelcomeEmailHandler:
    """Re-verify the committed active grant and verified mailbox before sending."""

    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        *,
        observer: CommittedInvocationPort,
        recipient: Callable[[AsyncSession, UUID], Awaitable[str | None]],
        adapter: SubmissionFeedbackEmailAdapter,
    ) -> None:
        self._sessions = sessions
        self._observer = observer
        self._recipient = recipient
        self._adapter = adapter

    async def __call__(self, envelope: OutboxEventEnvelope) -> HandlerOutcome:
        try:
            payload = json.loads(envelope.payload_json)
            grant_id = UUID(payload["grant_id"])
            project_id = UUID(payload["project_id"])
            actor_profile_id = UUID(payload["actor_profile_id"])
            role = payload["role"]
            project_name = payload["project_name"]
        except (TypeError, ValueError, KeyError):
            return HandlerOutcome.REJECT
        if role not in ("submitter", "reviewer") or not isinstance(project_name, str):
            return HandlerOutcome.REJECT
        observed = await self._observer.observe_invocation(envelope)
        if (
            observed is None
            or not envelope.occurred_at
            <= observed.observed_at
            < envelope.occurred_at + WELCOME_EMAIL_LIFETIME
        ):
            return HandlerOutcome.REJECT
        async with self._sessions() as session:
            await session.connection(execution_options={"isolation_level": "REPEATABLE READ"})
            grant = (
                await session.execute(
                    select(
                        ProjectRoleGrant.id,
                        ProjectRoleGrant.project_id,
                        ProjectRoleGrant.actor_profile_id,
                        ProjectRoleGrant.role,
                        ProjectRoleGrant.status,
                    ).where(ProjectRoleGrant.id == str(grant_id))
                )
            ).one_or_none()
            if (
                grant is None
                or grant.status != "active"
                or grant.project_id != str(project_id)
                or grant.actor_profile_id != str(actor_profile_id)
                or grant.role != role
            ):
                return HandlerOutcome.ACKNOWLEDGE
            mailbox = await self._recipient(session, actor_profile_id)
            if mailbox is None or not is_single_mailbox(mailbox):
                return HandlerOutcome.ACKNOWLEDGE
            message = build_welcome_email(
                event_id=envelope.claim.event_id,
                recipient=mailbox,
                project_id=project_id,
                project_name=project_name,
                role=role,
            )
        try:
            await self._adapter.send(message)
        except ExternalServiceAdapterError as error:
            return HandlerOutcome.RETRY if error.retryable else HandlerOutcome.REJECT
        return HandlerOutcome.ACKNOWLEDGE
