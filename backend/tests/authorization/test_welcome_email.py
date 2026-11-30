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
    PROJECT_ROLE_GRANT_WELCOME_EMAIL_EVENT,
    ProjectRoleGrantWelcomeEmailHandler,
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
    assert "claim ready tasks" in sub.text
    assert "governed review decisions" in rev.text
    assert sub.html and "Submitter Access Live" in sub.html
    assert rev.html and "Reviewer Access Granted" in rev.html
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
