"""Send one role-specific welcome email when a project-role grant is issued."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import timedelta
import html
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


def _render_html(
    *,
    badge: str,
    badge_bg: str,
    badge_fg: str,
    heading: str,
    intro: str,
    steps: list[tuple[str, str]],
    cli_commands: list[str],
    project_name: str,
    project_id: UUID,
) -> str:
    """Render a clean, table-safe HTML email with strict escaping."""
    steps_html = "".join(
        f'<tr><td style="padding:10px 0;border-bottom:1px solid #e2e8f0;vertical-align:top;">'
        f'<div style="font-size:14px;font-weight:600;color:#0f172a;margin-bottom:2px;">{html.escape(title)}</div>'
        f'<div style="font-size:13px;line-height:1.5;color:#475569;">{html.escape(desc)}</div>'
        f"</td></tr>"
        for title, desc in steps
    )
    cli_html = "\n".join(html.escape(cmd) for cmd in cli_commands)
    return (
        '<!DOCTYPE html><html lang="en"><body style="margin:0;padding:0;background-color:#f1f5f9;'
        'font-family:-apple-system,BlinkMacSystemFont,\'Segoe UI\',Roboto,Helvetica,Arial,sans-serif;color:#0f172a;">'
        '<table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background-color:#f1f5f9;padding:32px 16px;">'
        '<tr><td align="center">'
        '<table role="presentation" width="600" cellspacing="0" cellpadding="0" '
        'style="max-width:600px;width:100%;background-color:#ffffff;border-radius:12px;overflow:hidden;'
        'border:1px solid #e2e8f0;box-shadow:0 4px 12px rgba(15,23,42,0.06);">'
        '<tr><td style="background:linear-gradient(135deg,#0f172a 0%,#1e293b 100%);padding:28px 32px;">'
        '<div style="font-size:12px;letter-spacing:0.12em;text-transform:uppercase;color:#94a3b8;font-weight:600;">Workstream &middot; Flow Research</div>'
        f'<div style="margin-top:12px;"><span style="display:inline-block;padding:4px 10px;border-radius:999px;'
        f'background-color:{badge_bg};color:{badge_fg};font-size:11px;font-weight:700;letter-spacing:0.06em;'
        f'text-transform:uppercase;">{html.escape(badge)}</span></div>'
        f'<h1 style="margin:14px 0 0 0;font-size:22px;line-height:1.3;color:#ffffff;font-weight:700;">{html.escape(heading)}</h1>'
        "</td></tr>"
        '<tr><td style="padding:28px 32px;">'
        f'<p style="margin:0 0 20px 0;font-size:15px;line-height:1.6;color:#334155;">{html.escape(intro)}</p>'
        '<table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="margin-bottom:24px;">'
        f"{steps_html}"
        "</table>"
        '<div style="background-color:#0f172a;border-radius:8px;padding:16px 18px;margin-bottom:20px;">'
        '<div style="font-size:11px;text-transform:uppercase;letter-spacing:0.08em;color:#94a3b8;margin-bottom:8px;font-weight:600;">Quick Start (CLI)</div>'
        f'<pre style="margin:0;font-family:\'SFMono-Regular\',Consolas,\'Liberation Mono\',Menlo,monospace;'
        f'font-size:12.5px;line-height:1.6;color:#e2e8f0;white-space:pre-wrap;word-break:break-all;">{cli_html}</pre>'
        "</div>"
        '<div style="background-color:#f8fafc;border:1px solid #e2e8f0;border-radius:8px;padding:12px 16px;font-size:12px;color:#475569;">'
        f'<strong style="color:#0f172a;">Project:</strong> {html.escape(project_name)}<br/>'
        f'<strong style="color:#0f172a;">Project ID:</strong> <span style="font-family:monospace;">{html.escape(str(project_id))}</span>'
        "</div>"
        "</td></tr>"
        '<tr><td style="background-color:#f8fafc;border-top:1px solid #e2e8f0;padding:18px 32px;font-size:12px;color:#64748b;line-height:1.5;">'
        "You received this notification because an authorized Project Manager granted you access in Workstream. "
        "Connect using the Workstream CLI, MCP server, or API with your Flow Identity credentials."
        "</td></tr>"
        "</table></td></tr></table></body></html>"
    )


def build_welcome_email(
    *,
    event_id: UUID,
    recipient: str,
    project_id: UUID,
    project_name: str,
    role: str,
) -> SubmissionFeedbackEmail:
    """Render distinct branded HTML + plaintext welcome instructions for submitter vs reviewer grants."""
    safe_name = " ".join(project_name.split())[:120] or "your Workstream project"
    if role == "reviewer":
        subject = f"Welcome to {safe_name} | Workstream Reviewer Access"
        intro = (
            f"You have been granted Reviewer access on {safe_name}. "
            "You can now inspect the active project guide, review submitted work, "
            "and record governed review decisions."
        )
        steps = [
            ("1. Review the active project guide", "Inspect the locked project guide and acceptance criteria before reviewing submissions."),
            ("2. Inspect queued work", "List project tasks and pending submissions through the CLI, MCP, or API."),
            ("3. Record governed decisions", "Submit structured accept, needs_revision, or reject findings with clear evidence."),
        ]
        cli_commands = [
            "workstream me projects",
            f"workstream project task-list {project_id}",
        ]
        html_body = _render_html(
            badge="Reviewer Access Granted",
            badge_bg="#e0e7ff",
            badge_fg="#3730a3",
            heading=f"Welcome to {safe_name}",
            intro=intro,
            steps=steps,
            cli_commands=cli_commands,
            project_name=safe_name,
            project_id=project_id,
        )
        text = (
            f"Welcome to {safe_name}!\n\n"
            f"{intro}\n\n"
            "Quick start (CLI):\n"
            f"  {cli_commands[0]}\n"
            f"  {cli_commands[1]}\n"
        )
    else:
        subject = f"Welcome to {safe_name} | Workstream Submitter Invitation"
        intro = (
            f"You have been invited as a Submitter on {safe_name}. "
            "Your access is live — you can now read the project guide, claim ready tasks, "
            "and submit verified work for automated checks and governed acceptance."
        )
        steps = [
            ("1. Read the project guide", "Review the active guide requirements, archive format, and pre-submission checks."),
            ("2. Claim a ready task", "Claiming a task immediately starts your assignment and locks the governing rules."),
            ("3. Upload your submission", "Submit your ZIP archive via the Workstream CLI, MCP, or API and track automated checks."),
        ]
        cli_commands = [
            "workstream me projects",
            f"workstream project tasks ready {project_id}",
        ]
        html_body = _render_html(
            badge="Submitter Access Live",
            badge_bg="#dcfce7",
            badge_fg="#166534",
            heading=f"Welcome to {safe_name}",
            intro=intro,
            steps=steps,
            cli_commands=cli_commands,
            project_name=safe_name,
            project_id=project_id,
        )
        text = (
            f"Welcome to {safe_name}!\n\n"
            f"{intro}\n\n"
            "Quick start (CLI):\n"
            f"  {cli_commands[0]}\n"
            f"  {cli_commands[1]}\n"
        )
    return SubmissionFeedbackEmail(
        event_id=event_id,
        recipient=recipient,
        subject=subject,
        text=text,
        html=html_body,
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
