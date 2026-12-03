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
from app.modules.authorization.models import AdminRoleGrant, ProjectRoleGrant
from app.modules.outbox.api import (
    CommittedInvocationPort,
    HandlerOutcome,
    OutboxAppendInput,
    OutboxEventEnvelope,
)

PROJECT_ROLE_GRANT_WELCOME_EMAIL_EVENT = "ProjectRoleGrantWelcomeEmailRequested"
ADMIN_ROLE_GRANT_WELCOME_EMAIL_EVENT = "AdminRoleGrantWelcomeEmailRequested"
WELCOME_EMAIL_LIFETIME = timedelta(hours=12)

_ADMIN_ROLE_META: dict[str, tuple[str, str, str, list[tuple[str, str]], list[str]]] = {
    "project_manager": (
        "Project Manager",
        "#dbeafe",
        "#1e40af",
        [
            ("1. Upload and configure the guide", "Declare project guide documents, set review/revision policies, and trigger setup."),
            ("2. Approve automated checks", "Review proposed PRE/POST check specifications and bind registered checker images."),
            ("3. Publish tasks and onboard contributors", "Create or bulk-import draft tasks, publish them, and grant submitter/reviewer roles."),
        ],
        ["workstream me projects", "workstream project guide setup-start <PROJECT_ID> <GUIDE_ID> --mode assistant"],
    ),
    "finance_authority": (
        "Finance Authority",
        "#fef3c7",
        "#92400e",
        [
            ("1. Configure contribution policies", "Create and publish compensation or project-points award policies for projects."),
            ("2. Inspect earned contributions", "Audit immutable ContributionRecords and conditional award commitments."),
        ],
        ["workstream me projects", "workstream project contribution-policy list <PROJECT_ID>"],
    ),
    "operator": (
        "Operator",
        "#f3e8ff",
        "#6b21a8",
        [
            ("1. Manage checker registry & model profiles", "Register verified checker container digests and provision project model profiles/budgets."),
            ("2. Monitor operational health", "Inspect artifact custody, checker retries, and delivery reconciliation."),
        ],
        ["workstream whoami", "workstream operations task list <PROJECT_ID>"],
    ),
    "access_administrator": (
        "Access Administrator",
        "#fce7f3",
        "#9d174d",
        [
            ("1. Govern administrative access", "Issue or revoke system and project administrative role grants with explicit reasons."),
            ("2. Manage actor lifecycle", "Inspect actor profiles, suspend/reactivate accounts, and provision service actors."),
        ],
        ["workstream whoami", "workstream admin role-grants --scope system"],
    ),
    "audit_authority": (
        "Audit Authority",
        "#e0f2fe",
        "#075985",
        [
            ("1. Inspect locked task lineage", "Read immutable task policy lineage and locked-context projections without altering lifecycle state."),
            ("2. Verify evidence and audit trails", "Review bounded contribution evidence and audit records across authorized projects."),
        ],
        ["workstream whoami", "workstream audit task locked-context <PROJECT_ID> <TASK_ID>"],
    ),
}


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


def admin_role_grant_welcome_email_event(
    *,
    grant_id: UUID,
    project_id: UUID,
    actor_profile_id: UUID,
    role: str,
    project_name: str,
    correlation_id: str,
    causation_event_id: UUID | None,
) -> OutboxAppendInput:
    """Build the immutable outbox event for a newly issued project-scoped admin grant."""
    return OutboxAppendInput(
        event_type=ADMIN_ROLE_GRANT_WELCOME_EMAIL_EVENT,
        event_version=1,
        aggregate_type="admin_role_grant",
        aggregate_id=grant_id,
        project_id=project_id,
        correlation_id=correlation_id,
        causation_event_id=causation_event_id,
        idempotency_key=f"admin-role-grant-welcome-email:{grant_id}",
        payload={
            "grant_id": str(grant_id),
            "project_id": str(project_id),
            "actor_profile_id": str(actor_profile_id),
            "role": role,
            "scope_type": "project",
            "project_name": project_name,
        },
    )


async def enqueue_admin_grant_welcome_email(
    session: object,
    background_tasks: object,
    *,
    scope_type: str,
    scope_project_id: UUID | None,
    project_name: str | None = None,
    grant_id: UUID,
    actor_profile_id: UUID,
    role: str,
    correlation_id: str,
    causation_event_id: UUID | None,
) -> None:
    """Enqueue or schedule the welcome email for a newly issued admin role grant."""
    from app.core.config import get_settings

    if not get_settings().submission_feedback_email_enabled:
        return
    if scope_type == "project" and scope_project_id is not None:
        from app.adapters.outbox import outbox_append

        await outbox_append(session).append(  # type: ignore[arg-type]
            admin_role_grant_welcome_email_event(
                grant_id=grant_id,
                project_id=scope_project_id,
                actor_profile_id=actor_profile_id,
                role=role,
                project_name=project_name or "your assigned project",
                correlation_id=correlation_id,
                causation_event_id=causation_event_id,
            )
        )
    elif scope_type == "system":
        from app.adapters.auth import schedule_system_admin_grant_welcome_email

        schedule_system_admin_grant_welcome_email(
            background_tasks,
            grant_id=grant_id,
            actor_profile_id=actor_profile_id,
            role=role,
        )


async def enqueue_project_grant_welcome_email(
    session: object,
    *,
    grant_id: UUID,
    project_id: UUID,
    actor_profile_id: UUID,
    role: str,
    project_name: str,
    correlation_id: str,
    causation_event_id: UUID | None,
) -> None:
    """Enqueue the welcome email for a newly issued project role grant."""
    from app.core.config import get_settings

    if not get_settings().submission_feedback_email_enabled:
        return
    from app.adapters.outbox import outbox_append

    await outbox_append(session).append(  # type: ignore[arg-type]
        project_role_grant_welcome_email_event(
            grant_id=grant_id,
            project_id=project_id,
            actor_profile_id=actor_profile_id,
            role=role,
            project_name=project_name,
            correlation_id=correlation_id,
            causation_event_id=causation_event_id,
        )
    )


def build_admin_role_welcome_email(
    *,
    event_id: UUID,
    recipient: str,
    role: str,
    scope_type: str,
    project_id: UUID | None = None,
    project_name: str | None = None,
) -> SubmissionFeedbackEmail:
    """Render a branded HTML + plaintext access notification for an admin role grant."""
    label, badge_bg, badge_fg, steps, cli_commands = _ADMIN_ROLE_META[role]
    if scope_type == "project" and project_id is not None:
        safe_name = " ".join((project_name or "").split())[:120] or "your assigned project"
        subject = f"{label} Access Granted — {safe_name}"
        heading = f"{label} Access Active"
        intro = (
            f"You have been granted {label} access on {safe_name}. "
            "Your permissions are active immediately. If you did not expect this change, "
            "contact an Access Administrator."
        )
        resolved_cli = [cmd.replace("<PROJECT_ID>", str(project_id)) for cmd in cli_commands]
        scope_label = safe_name
    else:
        subject = f"System {label} Access Granted"
        heading = f"System {label} Access Active"
        intro = (
            f"You have been granted system-wide {label} access. "
            "Your permissions are active immediately. If you did not expect this change, "
            "contact an Access Administrator."
        )
        resolved_cli = cli_commands
        scope_label = "System-wide"

    html_body = _render_html(
        badge=f"{label} · {scope_type.title()} Scope",
        badge_bg=badge_bg,
        badge_fg=badge_fg,
        heading=heading,
        intro=intro,
        steps=steps,
        cli_commands=resolved_cli,
        project_name=scope_label,
        project_id=project_id if project_id is not None else event_id,
        is_system_scope=project_id is None,
        granter_label="an authorized administrator",
    )
    text = (
        f"{heading}\n\n"
        f"{intro}\n\n"
        "Quick start (CLI):\n"
        + "\n".join(f"  {cmd}" for cmd in resolved_cli)
        + "\n"
    )
    return SubmissionFeedbackEmail(
        event_id=event_id,
        recipient=recipient,
        subject=subject,
        text=text,
        html=html_body,
    )


class AdminRoleGrantWelcomeEmailHandler:
    """Re-verify a committed active project-scoped admin grant before sending."""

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
        if role not in _ADMIN_ROLE_META or not isinstance(project_name, str):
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
                        AdminRoleGrant.id,
                        AdminRoleGrant.target_actor_profile_id,
                        AdminRoleGrant.role,
                        AdminRoleGrant.scope_type,
                        AdminRoleGrant.scope_project_id,
                        AdminRoleGrant.status,
                    ).where(AdminRoleGrant.id == str(grant_id))
                )
            ).one_or_none()
            if (
                grant is None
                or grant.status != "active"
                or grant.target_actor_profile_id != str(actor_profile_id)
                or grant.role != role
                or grant.scope_type != "project"
                or grant.scope_project_id != str(project_id)
            ):
                return HandlerOutcome.ACKNOWLEDGE
            mailbox = await self._recipient(session, actor_profile_id)
            if mailbox is None or not is_single_mailbox(mailbox):
                return HandlerOutcome.ACKNOWLEDGE
            message = build_admin_role_welcome_email(
                event_id=envelope.claim.event_id,
                recipient=mailbox,
                role=role,
                scope_type="project",
                project_id=project_id,
                project_name=project_name,
            )
        try:
            await self._adapter.send(message)
        except ExternalServiceAdapterError as error:
            return HandlerOutcome.RETRY if error.retryable else HandlerOutcome.REJECT
        return HandlerOutcome.ACKNOWLEDGE


_EMAIL_HEAD = (
    "<head>"
    '<meta charset="utf-8">'
    '<meta name="viewport" content="width=device-width,initial-scale=1">'
    '<meta name="color-scheme" content="light dark">'
    '<meta name="supported-color-schemes" content="light dark">'
    "<style>"
    ":root{color-scheme:light dark;supported-color-schemes:light dark;}"
    "@media (prefers-color-scheme: dark){"
    ".ws-bg{background-color:#0b1120 !important;}"
    ".ws-card,.ws-header{background-color:#111827 !important;border-color:#1f2937 !important;}"
    ".ws-title,.ws-strong,.ws-code-text{color:#f8fafc !important;}"
    ".ws-text{color:#e2e8f0 !important;}"
    ".ws-muted,.ws-eyebrow{color:#cbd5e1 !important;}"
    ".ws-divider{border-bottom-color:#334155 !important;}"
    ".ws-meta,.ws-footer{background-color:#1e293b !important;border-color:#334155 !important;color:#cbd5e1 !important;}"
    ".ws-code{background-color:#0f172a !important;border-color:#334155 !important;}"
    "}"
    "[data-ogsb] .ws-bg{background-color:#0b1120 !important;}"
    "[data-ogsb] .ws-card,[data-ogsb] .ws-header{background-color:#111827 !important;border-color:#1f2937 !important;}"
    "[data-ogsc] .ws-title,[data-ogsc] .ws-strong,[data-ogsc] .ws-code-text{color:#f8fafc !important;}"
    "[data-ogsc] .ws-text{color:#e2e8f0 !important;}"
    "[data-ogsc] .ws-muted,[data-ogsc] .ws-eyebrow{color:#cbd5e1 !important;}"
    "[data-ogsb] .ws-code{background-color:#0f172a !important;border-color:#334155 !important;}"
    "[data-ogsb] .ws-meta,[data-ogsb] .ws-footer{background-color:#1e293b !important;border-color:#334155 !important;}"
    "[data-ogsc] .ws-meta,[data-ogsc] .ws-footer{color:#cbd5e1 !important;}"
    "</style>"
    "</head>"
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
    is_system_scope: bool = False,
    granter_label: str = "an authorized Project Manager",
) -> str:
    """Render a clean, Gmail/Apple/Outlook dark-mode-safe HTML email with strict escaping."""
    steps_html = "".join(
        f'<tr><td class="ws-divider" style="padding:10px 0;border-bottom:1px solid #e5e7eb;vertical-align:top;">'
        f'<div class="ws-title" style="font-size:14px;font-weight:600;color:#111827;margin-bottom:2px;">{html.escape(title)}</div>'
        f'<div class="ws-muted" style="font-size:13px;line-height:1.5;color:#374151;">{html.escape(desc)}</div>'
        f"</td></tr>"
        for title, desc in steps
    )
    cli_html = "\n".join(html.escape(cmd) for cmd in cli_commands)
    if is_system_scope:
        meta_html = (
            f'<strong class="ws-strong" style="color:#111827;">Scope:</strong> '
            f"{html.escape(project_name)} (system)"
        )
    else:
        meta_html = (
            f'<strong class="ws-strong" style="color:#111827;">Project:</strong> {html.escape(project_name)}<br/>'
            f'<strong class="ws-strong" style="color:#111827;">Project ID:</strong> '
            f'<span style="font-family:monospace;">{html.escape(str(project_id))}</span>'
        )
    return (
        f'<!DOCTYPE html><html lang="en">{_EMAIL_HEAD}'
        '<body class="ws-bg" style="margin:0;padding:0;background-color:#f8fafc;'
        'font-family:-apple-system,BlinkMacSystemFont,\'Segoe UI\',Roboto,Helvetica,Arial,sans-serif;color:#111827;">'
        f'<div style="display:none;max-height:0;overflow:hidden;opacity:0;mso-hide:all;">{html.escape(intro)}</div>'
        '<table role="presentation" width="100%" cellspacing="0" cellpadding="0" class="ws-bg" style="background-color:#f8fafc;padding:28px 16px;">'
        '<tr><td align="center">'
        '<table role="presentation" width="600" cellspacing="0" cellpadding="0" class="ws-card" '
        'style="max-width:600px;width:100%;background-color:#ffffff;border-radius:12px;overflow:hidden;'
        'border:1px solid #e5e7eb;">'
        f'<tr><td style="background-color:{badge_fg};height:4px;font-size:0;line-height:0;">&nbsp;</td></tr>'
        '<tr><td class="ws-header" style="background-color:#ffffff;padding:24px 32px 20px 32px;border-bottom:1px solid #e5e7eb;">'
        '<div class="ws-eyebrow" style="font-size:12px;letter-spacing:0.12em;text-transform:uppercase;color:#374151;font-weight:600;">Workstream &middot; Flow Research</div>'
        f'<div style="margin-top:12px;"><span style="display:inline-block;padding:4px 10px;border-radius:999px;'
        f'background-color:{badge_bg};color:{badge_fg};border:1px solid #cbd5e1;font-size:11px;font-weight:700;letter-spacing:0.06em;'
        f'text-transform:uppercase;">{html.escape(badge)}</span></div>'
        f'<h1 class="ws-title" style="margin:14px 0 0 0;font-size:22px;line-height:1.3;color:#111827;font-weight:700;">{html.escape(heading)}</h1>'
        "</td></tr>"
        '<tr><td style="padding:24px 32px;">'
        f'<p class="ws-text" style="margin:0 0 20px 0;font-size:15px;line-height:1.6;color:#1f2937;">{html.escape(intro)}</p>'
        '<table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="margin-bottom:24px;">'
        f"{steps_html}"
        "</table>"
        '<div class="ws-code" style="background-color:#f3f4f6;border:1px solid #d1d5db;border-radius:8px;padding:16px 18px;margin-bottom:20px;">'
        '<div class="ws-eyebrow" style="font-size:11px;text-transform:uppercase;letter-spacing:0.08em;color:#374151;margin-bottom:8px;font-weight:600;">Quick Start (CLI)</div>'
        f'<pre class="ws-code-text" style="margin:0;font-family:\'SFMono-Regular\',Consolas,\'Liberation Mono\',Menlo,monospace;'
        f'font-size:12.5px;line-height:1.6;color:#111827;white-space:pre-wrap;word-break:break-all;">{cli_html}</pre>'
        "</div>"
        f'<div class="ws-meta" style="background-color:#f9fafb;border:1px solid #e5e7eb;border-radius:8px;padding:12px 16px;font-size:12px;color:#374151;">'
        f"{meta_html}"
        "</div>"
        "</td></tr>"
        '<tr><td class="ws-footer" style="background-color:#f9fafb;border-top:1px solid #e5e7eb;padding:18px 32px;font-size:12px;color:#374151;line-height:1.5;">'
        f"You received this notification because {html.escape(granter_label)} granted you access in Workstream. "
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
        subject = f"Welcome to {safe_name} | Reviewer Access"
        intro = (
            f"You've been added as a Reviewer on {safe_name}. "
            "Your access is now active — you can inspect the project guide, review incoming "
            "submissions, and publish structured review decisions."
        )
        steps = [
            ("1. Check your next review offer", "Run workstream review current to see your next eligible submission offer or active lease."),
            ("2. Claim and inspect the review packet", "Claim the submission to lock an immutable review packet, then download the submission and guide."),
            ("3. Record clear review decisions", "Submit accept, needs_revision, or reject decisions backed by concrete structured findings."),
        ]
        cli_commands = [
            f"workstream review current --project-id {project_id}",
            "workstream review claim",
        ]
        html_body = _render_html(
            badge="Reviewer Access Active",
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
        subject = f"Welcome to {safe_name} | Submitter Invitation"
        intro = (
            f"You're in — you now have Submitter access to {safe_name}. "
            "Read through the project guide, claim a ready task, and submit your work "
            "for automated checks and review."
        )
        steps = [
            ("1. Read the project guide", "Review the task requirements, expected archive layout, and automated check rules."),
            ("2. Claim a ready task", "Claiming a task starts your assignment immediately and locks in the current guide version."),
            ("3. Submit and track progress", "Upload your ZIP via the CLI, MCP, or API and follow automated check results in real time."),
        ]
        cli_commands = [
            "workstream me projects",
            f"workstream task ready {project_id}",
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
