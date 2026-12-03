"""Send one private alert for current, committed contributor quality feedback."""

from collections.abc import Awaitable, Callable
from datetime import timedelta
import html
import json
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from workstream_external_services import ExternalServiceAdapterError

from app.interfaces.submission_feedback_email import (
    SubmissionFeedbackEmail, SubmissionFeedbackEmailAdapter, is_single_mailbox,
)
from app.modules.outbox.api import CommittedInvocationPort, HandlerOutcome, OutboxEventEnvelope
from app.modules.tasks.models import Submission, WorkstreamTask
from app.modules.tasks.post_submit_routing.models import TaskPostSubmitRoutingManifest
from app.modules.tasks.post_submit_routing.outcome import (
    FeedbackOutcome, routing_outcome_complete, submission_feedback_email_event,
)
from app.modules.tasks.revision.models import TaskRevisionPreparation
from app.modules.tasks.revision.service import read_task_revision

SUBMISSION_FEEDBACK_EMAIL_LIFETIME = timedelta(hours=12)


class TaskSubmissionFeedbackEmailHandler:
    """Read an independently committed source before allowing any external effect."""

    def __init__(
        self, sessions: async_sessionmaker[AsyncSession], *, observer: CommittedInvocationPort,
        recipient: Callable[[AsyncSession, UUID, UUID], Awaitable[str | None]],
        adapter: SubmissionFeedbackEmailAdapter,
    ) -> None:
        """Receive scoped recipient lookup and the typed transport from composition."""
        self._sessions, self._observer, self._recipient = sessions, observer, recipient
        self._adapter = adapter

    async def __call__(self, envelope: OutboxEventEnvelope) -> HandlerOutcome:
        """Stop at expiry and prevent foreign or obsolete effects before the HTTP call."""
        try:
            payload = json.loads(envelope.payload_json)
            outcome = payload["outcome"]
        except (TypeError, ValueError, KeyError):
            return HandlerOutcome.REJECT
        if payload.get("source") == "human_review":
            return await self._handle_human_review_feedback(envelope, payload, outcome)
        try:
            manifest_id = UUID(payload["routing_manifest_id"])
        except (TypeError, ValueError, KeyError):
            return HandlerOutcome.REJECT
        if outcome not in ("needs_revision", "rejected"):
            return HandlerOutcome.REJECT
        observed = await self._observer.observe_invocation(envelope)
        if (observed is None or not envelope.occurred_at <= observed.observed_at
                < envelope.occurred_at + SUBMISSION_FEEDBACK_EMAIL_LIFETIME):
            return HandlerOutcome.REJECT
        async with self._sessions() as session:
            await session.connection(execution_options={"isolation_level": "REPEATABLE READ"})
            manifest = await session.get(TaskPostSubmitRoutingManifest, manifest_id)
            if manifest is None or not _matches(envelope, payload, manifest, outcome):
                return HandlerOutcome.REJECT
            if not await _current_outcome(session, manifest, outcome):
                return HandlerOutcome.ACKNOWLEDGE
            recipient = await self._recipient(session, UUID(manifest.project_id), UUID(manifest.contributor_id))
            if recipient is None or not is_single_mailbox(recipient):
                return HandlerOutcome.ACKNOWLEDGE
            message = _message(envelope.claim.event_id, manifest, outcome, recipient)
        try:
            await self._adapter.send(message)
        except ExternalServiceAdapterError as error:
            return HandlerOutcome.RETRY if error.retryable else HandlerOutcome.REJECT
        return HandlerOutcome.ACKNOWLEDGE

    async def _handle_human_review_feedback(
        self, envelope: OutboxEventEnvelope, payload: dict, outcome: object,
    ) -> HandlerOutcome:
        """Send branded email ONLY for human needs_revision when revisions remain."""
        if outcome != "needs_revision":
            return HandlerOutcome.REJECT
        try:
            project_id = UUID(payload["project_id"])
            task_id = UUID(payload["task_id"])
            assignment_id = UUID(payload["assignment_id"])
            submission_id = UUID(payload["submission_id"])
            review_id = UUID(payload["review_id"])
        except (TypeError, ValueError, KeyError):
            return HandlerOutcome.REJECT
        if (
            envelope.claim.project_id != project_id
            or envelope.aggregate_type != "submission"
            or envelope.aggregate_id != submission_id
            or envelope.idempotency_key != f"human-review-needs-revision-email:{review_id}"
        ):
            return HandlerOutcome.REJECT
        observed = await self._observer.observe_invocation(envelope)
        if (observed is None or not envelope.occurred_at <= observed.observed_at
                < envelope.occurred_at + SUBMISSION_FEEDBACK_EMAIL_LIFETIME):
            return HandlerOutcome.REJECT
        async with self._sessions() as session:
            await session.connection(execution_options={"isolation_level": "REPEATABLE READ"})
            prep = (await session.execute(select(TaskRevisionPreparation).where(
                TaskRevisionPreparation.source_kind == "human_review",
                TaskRevisionPreparation.source_review_id == str(review_id),
                TaskRevisionPreparation.task_id == str(task_id),
                TaskRevisionPreparation.assignment_id == str(assignment_id),
                TaskRevisionPreparation.submission_id == str(submission_id),
            ))).scalar_one_or_none()
            if prep is None:
                return HandlerOutcome.REJECT
            latest = (await session.execute(select(
                Submission.id, Submission.attempt_status, Submission.status_reason, Submission.contributor_id,
            ).where(
                Submission.task_assignment_id == str(assignment_id),
            ).order_by(Submission.version.desc()).limit(1))).one_or_none()
            if (
                latest is None
                or latest.id != str(submission_id)
                or latest.attempt_status != "needs_revision"
                or latest.status_reason is not None
            ):
                return HandlerOutcome.ACKNOWLEDGE
            task = (await session.execute(select(
                WorkstreamTask.status, WorkstreamTask.assigned_to, WorkstreamTask.active_submission_operation_id,
            ).where(WorkstreamTask.id == str(task_id)))).one_or_none()
            if (
                task is None
                or task.status != "needs_revision"
                or task.assigned_to != latest.contributor_id
                or task.active_submission_operation_id is not None
            ):
                return HandlerOutcome.ACKNOWLEDGE
            if prep.outcome != "kept":
                return HandlerOutcome.ACKNOWLEDGE
            recipient = await self._recipient(session, project_id, UUID(latest.contributor_id))
            if recipient is None or not is_single_mailbox(recipient):
                return HandlerOutcome.ACKNOWLEDGE
            message = _human_review_needs_revision_message(
                envelope.claim.event_id, str(assignment_id), recipient,
            )
        try:
            await self._adapter.send(message)
        except ExternalServiceAdapterError as error:
            return HandlerOutcome.RETRY if error.retryable else HandlerOutcome.REJECT
        return HandlerOutcome.ACKNOWLEDGE


def _matches(
    envelope: OutboxEventEnvelope, payload: dict, manifest: TaskPostSubmitRoutingManifest,
    outcome: FeedbackOutcome,
) -> bool:
    expected = submission_feedback_email_event(manifest, outcome)
    return (envelope.event_type == expected.event_type
            and envelope.event_version == expected.event_version
            and envelope.aggregate_type == expected.aggregate_type
            and envelope.aggregate_id == expected.aggregate_id
            and envelope.claim.project_id == expected.project_id
            and envelope.correlation_id == expected.correlation_id
            and envelope.causation_event_id == expected.causation_event_id
            and envelope.idempotency_key == expected.idempotency_key
            and payload == expected.payload)


async def _current_outcome(
    session: AsyncSession, manifest: TaskPostSubmitRoutingManifest, outcome: FeedbackOutcome,
) -> bool:
    """Reuse TASK's exact outcome closure and current revision projection."""
    if manifest.routing_recommendation != "needs_revision":
        return False
    latest = (await session.execute(select(
        Submission.id, Submission.attempt_status, Submission.status_reason,
    ).where(
        Submission.task_assignment_id == manifest.assignment_id,
    ).order_by(Submission.version.desc()).limit(1))).one_or_none()
    expected_reason = "revision_limit_reached" if outcome == "rejected" else None
    if (latest is None or latest.id != manifest.submission_id
            or latest.attempt_status != outcome or latest.status_reason != expected_reason):
        return False
    if not await routing_outcome_complete(session, manifest.id):
        return False
    if outcome == "rejected":
        return True
    task = (await session.execute(select(
        WorkstreamTask.status, WorkstreamTask.assigned_to, WorkstreamTask.active_submission_operation_id,
    ).where(WorkstreamTask.id == manifest.task_id))).one_or_none()
    if (task is None or task.assigned_to != manifest.contributor_id
            or task.active_submission_operation_id is not None):
        return False
    revision = await read_task_revision(
        session, task_id=manifest.task_id, status=task.status, assignment_id=manifest.assignment_id,
    )
    return revision is not None and revision.disposition in {"ready", "context_blocked"}


_FEEDBACK_EMAIL_HEAD = (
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
    ".ws-eyebrow{color:#cbd5e1 !important;}"
    ".ws-meta,.ws-footer{background-color:#1e293b !important;border-color:#334155 !important;color:#cbd5e1 !important;}"
    ".ws-code{background-color:#0f172a !important;border-color:#334155 !important;}"
    "}"
    "[data-ogsb] .ws-bg{background-color:#0b1120 !important;}"
    "[data-ogsb] .ws-card,[data-ogsb] .ws-header{background-color:#111827 !important;border-color:#1f2937 !important;}"
    "[data-ogsc] .ws-title,[data-ogsc] .ws-strong,[data-ogsc] .ws-code-text{color:#f8fafc !important;}"
    "[data-ogsc] .ws-text{color:#e2e8f0 !important;}"
    "[data-ogsc] .ws-eyebrow{color:#cbd5e1 !important;}"
    "[data-ogsb] .ws-code{background-color:#0f172a !important;border-color:#334155 !important;}"
    "[data-ogsb] .ws-meta,[data-ogsb] .ws-footer{background-color:#1e293b !important;border-color:#334155 !important;}"
    "[data-ogsc] .ws-meta,[data-ogsc] .ws-footer{color:#cbd5e1 !important;}"
    "</style>"
    "</head>"
)


def _render_feedback_html(
    *,
    badge: str,
    badge_bg: str,
    badge_fg: str,
    heading: str,
    summary: str,
    assignment_id: str,
    cli_hint: str,
) -> str:
    """Render a clean, Gmail/Apple/Outlook dark-mode-safe HTML feedback notification."""
    return (
        f'<!DOCTYPE html><html lang="en">{_FEEDBACK_EMAIL_HEAD}'
        '<body class="ws-bg" style="margin:0;padding:0;background-color:#f8fafc;'
        'font-family:-apple-system,BlinkMacSystemFont,\'Segoe UI\',Roboto,Helvetica,Arial,sans-serif;color:#111827;">'
        f'<div style="display:none;max-height:0;overflow:hidden;opacity:0;mso-hide:all;">{html.escape(summary)}</div>'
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
        f'<p class="ws-text" style="margin:0 0 20px 0;font-size:15px;line-height:1.6;color:#1f2937;">{html.escape(summary)}</p>'
        '<div class="ws-meta" style="background-color:#f9fafb;border:1px solid #e5e7eb;border-radius:8px;padding:14px 16px;margin-bottom:20px;font-size:13px;color:#374151;line-height:1.7;">'
        f'<strong class="ws-strong" style="color:#111827;">Assignment:</strong> <span style="font-family:monospace;">{html.escape(assignment_id)}</span>'
        "</div>"
        '<div class="ws-code" style="background-color:#f3f4f6;border:1px solid #d1d5db;border-radius:8px;padding:16px 18px;">'
        '<div class="ws-eyebrow" style="font-size:11px;text-transform:uppercase;letter-spacing:0.08em;color:#374151;margin-bottom:8px;font-weight:600;">Inspect Feedback (CLI)</div>'
        f'<pre class="ws-code-text" style="margin:0;font-family:\'SFMono-Regular\',Consolas,\'Liberation Mono\',Menlo,monospace;'
        f'font-size:12.5px;line-height:1.6;color:#111827;white-space:pre-wrap;word-break:break-all;">{html.escape(cli_hint)}</pre>'
        "</div>"
        "</td></tr>"
        '<tr><td class="ws-footer" style="background-color:#f9fafb;border-top:1px solid #e5e7eb;padding:18px 32px;font-size:12px;color:#374151;line-height:1.5;">'
        "Inspect the full check findings and revision deadline using the CLI, API, or MCP."
        "</td></tr>"
        "</table></td></tr></table></body></html>"
    )


def _human_review_needs_revision_message(
    event_id: UUID, assignment_id: str, recipient: str,
) -> SubmissionFeedbackEmail:
    hint = f"workstream task status {assignment_id}"
    subject = "Action Required — Human Reviewer Requested Revisions"
    status = (
        f"A human reviewer has reviewed your submission on assignment {assignment_id} and "
        "requested revisions before it can be accepted. Inspect the reviewer's findings, "
        "address each item, and resubmit before the revision deadline."
    )
    html_body = _render_feedback_html(
        badge="Human Review · Needs Revision",
        badge_bg="#fef3c7",
        badge_fg="#92400e",
        heading="Reviewer Requested Revisions on Your Submission",
        summary=status,
        assignment_id=assignment_id,
        cli_hint=hint,
    )
    text = (
        f"{subject}\n\n"
        f"{status}\n\n"
        f"Assignment: {assignment_id}\n"
        f"Inspect feedback: {hint}\n"
    )
    return SubmissionFeedbackEmail(
        event_id=event_id,
        recipient=recipient,
        subject=subject,
        text=text,
        html=html_body,
    )


def _message(
    event_id: UUID, manifest: TaskPostSubmitRoutingManifest, outcome: FeedbackOutcome, recipient: str,
) -> SubmissionFeedbackEmail:
    hint = f"workstream task status {manifest.assignment_id}"
    if outcome == "needs_revision":
        subject = "Action Required — Submission Feedback Available"
        status = (
            f"Your submission on assignment {manifest.assignment_id} has been evaluated and requires "
            "a few revisions before it can be approved. Review the feedback, update your work, "
            "and resubmit before the revision deadline."
        )
        html_body = _render_feedback_html(
            badge="Action Required · Needs Revision",
            badge_bg="#fef3c7",
            badge_fg="#92400e",
            heading="Your Submission Needs a Few Revisions",
            summary=status,
            assignment_id=str(manifest.assignment_id),
            cli_hint=hint,
        )
    else:
        subject = "Submission Closed — Revision Limit Reached"
        status = (
            f"Your submission on assignment {manifest.assignment_id} has reached the maximum number "
            "of revision rounds for this project and has been closed."
        )
        html_body = _render_feedback_html(
            badge="Revision Limit Reached",
            badge_bg="#fee2e2",
            badge_fg="#991b1b",
            heading="Revision Limit Reached",
            summary=status,
            assignment_id=str(manifest.assignment_id),
            cli_hint=hint,
        )
    return SubmissionFeedbackEmail(
        event_id,
        recipient,
        subject,
        (
            f"{status}\n\nReview the full feedback using the CLI, API, or MCP.\n\n"
            f"CLI command:\n  {hint}\n"
        ),
        html=html_body,
    )
