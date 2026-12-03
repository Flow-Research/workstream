"""Focused tests for role-specific project-role grant welcome emails."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
import json
from types import SimpleNamespace
from uuid import uuid4

import pytest
from workstream_external_services import (
    ExternalServiceAdapterIdentity,
    ExternalServiceProtocolError,
    ExternalServiceUnavailableError,
)

from app.modules.authorization.welcome_email import (
    ADMIN_ROLE_GRANT_WELCOME_EMAIL_EVENT,
    PROJECT_ROLE_GRANT_WELCOME_EMAIL_EVENT,
    AdminRoleGrantWelcomeEmailHandler,
    ProjectRoleGrantWelcomeEmailHandler,
    admin_role_grant_welcome_email_event,
    build_admin_role_welcome_email,
    build_welcome_email,
    project_role_grant_welcome_email_event,
)
from app.modules.outbox.api import HandlerOutcome


class _FakeSession:
    def __init__(self, row):
        self._row = row

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def connection(self, **_kwargs):
        return None

    async def execute(self, _stmt):
        return SimpleNamespace(one_or_none=lambda: self._row)


class _FakeObserver:
    def __init__(self, observed_at):
        self._observed_at = observed_at

    async def observe_invocation(self, _envelope):
        return SimpleNamespace(observed_at=self._observed_at) if self._observed_at else None


class _FakeAdapter:
    def __init__(self, error=None):
        self.sent = []
        self._error = error

    async def send(self, message):
        if self._error is not None:
            raise self._error
        self.sent.append(message)


def _envelope(grant_id, project_id, actor_id, role, occurred_at):
    draft = project_role_grant_welcome_email_event(
        grant_id=grant_id,
        project_id=project_id,
        actor_profile_id=actor_id,
        role=role,
        project_name="Terminus 3",
        correlation_id=str(uuid4()),
        causation_event_id=None,
    )
    assert draft.event_type == PROJECT_ROLE_GRANT_WELCOME_EMAIL_EVENT
    return SimpleNamespace(
        claim=SimpleNamespace(event_id=uuid4(), project_id=project_id),
        occurred_at=occurred_at,
        payload_json=json.dumps(draft.payload),
    )


def test_welcome_email_templates_differ_for_submitter_vs_reviewer():
    project_id = uuid4()
    sub = build_welcome_email(
        event_id=uuid4(),
        recipient="sub@example.com",
        project_id=project_id,
        project_name="Terminus 3",
        role="submitter",
    )
    rev = build_welcome_email(
        event_id=uuid4(),
        recipient="rev@example.com",
        project_id=project_id,
        project_name="Terminus 3",
        role="reviewer",
    )
    assert "Submitter Invitation" in sub.subject
    assert "Reviewer Access" in rev.subject
    assert "claim a ready task" in sub.text
    assert "structured review decisions" in rev.text
    assert sub.html and "Submitter Access Live" in sub.html
    assert rev.html and "Reviewer Access Active" in rev.html
    assert str(project_id) in sub.text and str(project_id) in rev.text


@pytest.mark.asyncio
async def test_handler_sends_for_active_grant_and_skips_revoked_or_unverified():
    now = datetime.now(UTC)
    grant_id, project_id, actor_id = uuid4(), uuid4(), uuid4()
    active_row = SimpleNamespace(
        id=str(grant_id),
        project_id=str(project_id),
        actor_profile_id=str(actor_id),
        role="submitter",
        status="active",
    )
    adapter = _FakeAdapter()

    async def verified_mailbox(_session, _actor_id):
        return "contributor@example.com"

    handler = ProjectRoleGrantWelcomeEmailHandler(
        lambda: _FakeSession(active_row),
        observer=_FakeObserver(now + timedelta(seconds=5)),
        recipient=verified_mailbox,
        adapter=adapter,
    )
    outcome = await handler(_envelope(grant_id, project_id, actor_id, "submitter", now))
    assert outcome is HandlerOutcome.ACKNOWLEDGE
    assert len(adapter.sent) == 1
    assert adapter.sent[0].recipient == "contributor@example.com"
    assert "Submitter Invitation" in adapter.sent[0].subject

    # Revoked grant -> acknowledges without sending
    revoked_row = SimpleNamespace(**(active_row.__dict__ | {"status": "revoked"}))
    adapter2 = _FakeAdapter()
    handler2 = ProjectRoleGrantWelcomeEmailHandler(
        lambda: _FakeSession(revoked_row),
        observer=_FakeObserver(now + timedelta(seconds=5)),
        recipient=verified_mailbox,
        adapter=adapter2,
    )
    assert await handler2(_envelope(grant_id, project_id, actor_id, "submitter", now)) is HandlerOutcome.ACKNOWLEDGE
    assert adapter2.sent == []

    # Transient Resend failure -> RETRY; protocol error -> REJECT
    ident = ExternalServiceAdapterIdentity("submission_feedback_email", "resend")
    handler_retry = ProjectRoleGrantWelcomeEmailHandler(
        lambda: _FakeSession(active_row),
        observer=_FakeObserver(now + timedelta(seconds=5)),
        recipient=verified_mailbox,
        adapter=_FakeAdapter(ExternalServiceUnavailableError(ident)),
    )
    assert await handler_retry(_envelope(grant_id, project_id, actor_id, "submitter", now)) is HandlerOutcome.RETRY

    handler_reject = ProjectRoleGrantWelcomeEmailHandler(
        lambda: _FakeSession(active_row),
        observer=_FakeObserver(now + timedelta(seconds=5)),
        recipient=verified_mailbox,
        adapter=_FakeAdapter(ExternalServiceProtocolError(ident)),
    )
    assert await handler_reject(_envelope(grant_id, project_id, actor_id, "submitter", now)) is HandlerOutcome.REJECT


@pytest.mark.asyncio
async def test_admin_role_welcome_email_templates_and_handler():
    now = datetime.now(UTC)
    grant_id, project_id, actor_id = uuid4(), uuid4(), uuid4()

    pm_mail = build_admin_role_welcome_email(
        event_id=uuid4(),
        recipient="pm@example.com",
        role="project_manager",
        scope_type="project",
        project_id=project_id,
        project_name="Project Meridian",
    )
    assert pm_mail.subject == "Project Manager Access Granted — Project Meridian"
    assert pm_mail.html and "Project Manager · Project Scope" in pm_mail.html
    assert str(project_id) in pm_mail.text

    sys_mail = build_admin_role_welcome_email(
        event_id=uuid4(),
        recipient="ops@example.com",
        role="operator",
        scope_type="system",
    )
    assert sys_mail.subject == "System Operator Access Granted"
    assert sys_mail.html and "System-wide" in sys_mail.html

    draft = admin_role_grant_welcome_email_event(
        grant_id=grant_id,
        project_id=project_id,
        actor_profile_id=actor_id,
        role="finance_authority",
        project_name="Project Meridian",
        correlation_id=str(grant_id),
        causation_event_id=None,
    )
    assert draft.event_type == ADMIN_ROLE_GRANT_WELCOME_EMAIL_EVENT
    env = SimpleNamespace(
        claim=SimpleNamespace(event_id=uuid4(), project_id=project_id),
        occurred_at=now,
        payload_json=json.dumps(draft.payload),
    )
    active_admin = SimpleNamespace(
        id=str(grant_id),
        target_actor_profile_id=str(actor_id),
        role="finance_authority",
        scope_type="project",
        scope_project_id=str(project_id),
        status="active",
    )
    adapter = _FakeAdapter()

    async def verified_mailbox(_session, _actor_id):
        return "finance@example.com"

    handler = AdminRoleGrantWelcomeEmailHandler(
        lambda: _FakeSession(active_admin),
        observer=_FakeObserver(now + timedelta(seconds=5)),
        recipient=verified_mailbox,
        adapter=adapter,
    )
    assert await handler(env) is HandlerOutcome.ACKNOWLEDGE
    assert len(adapter.sent) == 1
    assert adapter.sent[0].subject == "Finance Authority Access Granted — Project Meridian"


def test_welcome_email_cli_commands_match_current_cli_surface():
    project_id = uuid4()
    sub = build_welcome_email(
        event_id=uuid4(),
        recipient="sub@example.com",
        project_id=project_id,
        project_name="Terminus 3",
        role="submitter",
    )
    rev = build_welcome_email(
        event_id=uuid4(),
        recipient="rev@example.com",
        project_id=project_id,
        project_name="Terminus 3",
        role="reviewer",
    )
    op = build_admin_role_welcome_email(
        event_id=uuid4(),
        recipient="op@example.com",
        role="operator",
        scope_type="system",
    )
    aa = build_admin_role_welcome_email(
        event_id=uuid4(),
        recipient="aa@example.com",
        role="access_administrator",
        scope_type="system",
    )
    audit = build_admin_role_welcome_email(
        event_id=uuid4(),
        recipient="audit@example.com",
        role="audit_authority",
        scope_type="project",
        project_id=project_id,
        project_name="Terminus 3",
    )
    assert f"workstream task ready {project_id}" in sub.text
    assert f"workstream review current --project-id {project_id}" in rev.text
    assert "workstream operations task list <PROJECT_ID>" in op.text
    assert "workstream admin role-grants --scope system" in aa.text
    assert f"workstream audit task locked-context {project_id} <TASK_ID>" in audit.text
    assert audit.subject == "Audit Authority Access Granted — Terminus 3"


def test_welcome_and_feedback_emails_include_dark_mode_readability_styles():
    from app.modules.tasks.post_submit_routing.feedback_email import _render_feedback_html

    project_id = uuid4()
    welcome_html = build_welcome_email(
        event_id=uuid4(),
        recipient="sub@example.com",
        project_id=project_id,
        project_name="Terminus 3",
        role="submitter",
    ).html
    admin_html = build_admin_role_welcome_email(
        event_id=uuid4(),
        recipient="pm@example.com",
        role="project_manager",
        scope_type="system",
    ).html
    feedback_html = _render_feedback_html(
        badge="Action Required",
        badge_bg="#fef3c7",
        badge_fg="#92400e",
        heading="Revisions Needed",
        summary="Please address the check findings.",
        assignment_id=str(uuid4()),
        cli_hint="workstream task status 123",
    )
    for rendered in (welcome_html, admin_html, feedback_html):
        assert rendered is not None
        assert '<meta name="color-scheme" content="light dark">' in rendered
        assert "@media (prefers-color-scheme: dark)" in rendered
        assert "[data-ogsc]" in rendered
        assert "linear-gradient(" not in rendered
        assert "background-color:#0f172a;padding" not in rendered
        assert 'class="ws-header" style="background-color:#ffffff;' in rendered
        assert 'class="ws-code" style="background-color:#f3f4f6;' in rendered
        assert "color:#f8fafc !important;" in rendered
        assert "color:#e2e8f0 !important;" in rendered
    assert "an authorized administrator granted you access" in (admin_html or "")
    assert "Scope:</strong> System-wide (system)" in (admin_html or "")


def test_submission_upload_tab_whitespace_header_requires_content_length():
    from starlette.requests import Request
    from app.api.submission_intake import submission_intake_headers
    from app.core.api_controls import StructuredHTTPException

    scope = {
        "type": "http",
        "method": "POST",
        "path": f"/api/v1/tasks/{uuid4()}/submissions",
        "headers": [
            (b"authorization", b"SubmissionUpload\twsu1.01950000-0000-7000-8000-000000000001.AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"),
            (b"x-task-assignment-id", str(uuid4()).encode("ascii")),
            (b"idempotency-key", str(uuid4()).encode("ascii")),
            (b"content-type", b"application/zip"),
            (b"transfer-encoding", b"chunked"),
        ],
    }
    with pytest.raises(StructuredHTTPException) as exc_info:
        submission_intake_headers(Request(scope), uuid4())
    assert exc_info.value.status_code == 422
    assert exc_info.value.error_code == "submission_packet_invalid"


def test_system_admin_welcome_email_routes_to_feedback_queue_when_celery_configured(monkeypatch):
    from app.adapters.auth import schedule_system_admin_grant_welcome_email
    from app.core.config import Settings, get_settings
    from app.workers.outbox_topology import FEEDBACK_EMAIL_QUEUE

    monkeypatch.setenv("WORKSTREAM_CELERY_BROKER_URL", "redis://127.0.0.1:6379/0")
    get_settings.cache_clear()
    try:
        from app.workers import outbox

        grant_id, actor_id = uuid4(), uuid4()
        dispatched: list[tuple[tuple[str, ...], str]] = []
        bg_calls: list[tuple[object, dict[str, object]]] = []

        class _Bg:
            def add_task(self, fn, **kwargs):
                bg_calls.append((fn, kwargs))

        monkeypatch.setattr(
            outbox.send_system_admin_welcome_email,
            "apply_async",
            lambda *, args, queue: dispatched.append((args, queue)),
        )
        monkeypatch.setattr(
            "app.core.config.get_settings",
            lambda: Settings(
                environment="test",
                submission_feedback_email_enabled=True,
                celery_broker_url="redis://127.0.0.1:6379/0",
                celery_task_always_eager=False,
            ),
        )
        schedule_system_admin_grant_welcome_email(
            _Bg(), grant_id=grant_id, actor_profile_id=actor_id, role="project_manager",
        )
        assert dispatched == []
        assert len(bg_calls) == 1
        bg_fn, bg_kwargs = bg_calls.pop()
        bg_fn(**bg_kwargs)
        assert dispatched == [((str(grant_id), str(actor_id), "project_manager"), FEEDBACK_EMAIL_QUEUE)]

        monkeypatch.setattr(
            "app.core.config.get_settings",
            lambda: Settings(
                environment="test",
                submission_feedback_email_enabled=True,
                celery_broker_url=None,
            ),
        )
        schedule_system_admin_grant_welcome_email(
            _Bg(), grant_id=grant_id, actor_profile_id=actor_id, role="project_manager",
        )
        assert len(bg_calls) == 1
        assert bg_calls[0][1]["role"] == "project_manager"
    finally:
        get_settings.cache_clear()
