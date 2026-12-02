# Hosted Email Delivery & System-Scoped Welcome Dispatch

- Initiative: None
- Durable disposition: Complete
- Intended merge outcome: Hosted production delivers role-grant welcome emails (system and project scope), human-review revision emails, and post-submission feedback emails via `platform-ops-worker` while keeping `resend_api_key` isolated strictly to `platform-ops-worker`.

## Intent

Restore hosted production delivery for role-grant welcome emails (both system-scoped and project-scoped), human-review revision emails, and post-submission feedback emails while preserving least-privilege secret isolation (only `platform-ops-worker` mounts `WORKSTREAM_RESEND_API_KEY_FILE`).

## Bounded change

- Allowed files:
  - `backend/app/core/config.py`
  - `backend/app/workers/outbox_topology.py`
  - `backend/app/workers/celery_app.py`
  - `backend/app/workers/outbox.py`
  - `backend/app/adapters/auth/__init__.py`
  - `backend/app/modules/authorization/welcome_email.py`
  - `deploy/hosted/compose.submission-feedback-email.yml`
  - `backend/tests/test_config.py`
  - `backend/tests/outbox/test_delivery_topology.py`
  - `backend/tests/authorization/test_welcome_email.py`
  - `.ci/auth-boundaries/TEST_STRUCTURE_DEBT.json`
  - `.commitrail/changes/hosted-email-delivery-fix.md`
- Prohibited changes:
  - Do not mount `WORKSTREAM_RESEND_API_KEY_FILE` or `resend_api_key` on `api` or `submission-evaluation-worker`.
  - Do not weaken `email_verified = true` checks for notification recipients.

## Acceptance criteria

- `Settings(environment="test", submission_feedback_email_enabled=True)` enables email enqueueing without requiring `resend_api_key_file`; `resend_api_key_file` still auto-enables it when not explicitly disabled.
- System-scoped admin role grants register post-commit Celery dispatch (`workstream.outbox.send_system_admin_welcome_email` on `workstream.submission_feedback_email`) via FastAPI `BackgroundTasks` when `celery_broker_url` is configured and not eager.
- `deploy/hosted/compose.submission-feedback-email.yml` enables `WORKSTREAM_SUBMISSION_FEEDBACK_EMAIL_ENABLED=true` on `api`, `submission-evaluation-worker`, and `platform-ops-worker` while keeping `resend_api_key` mounted only on `platform-ops-worker`.
- Existing unit, topology, config, and boundary checks pass.

## Risk and review routing

- Risk class: L2 (Runtime Configuration & Worker Dispatch)
- Roadmap impact: None — production bug fix for existing welcome and feedback email delivery.
- Human review focus: Confirm `resend_api_key` stays isolated strictly to `platform-ops-worker` and system-scoped welcome dispatch runs post-commit without blocking or rolling back grants.

## Evidence

- `ruff check` passed.
- `pytest backend/tests/test_config.py backend/tests/outbox/test_delivery_topology.py backend/tests/authorization/test_welcome_email.py`: 259 passed (plus standalone `test_welcome_email.py`: 7 passed).
- `module_boundaries`, `authorization_boundary`, `test_structure_boundary`, `check_markdown_links.py`, `check_stale_workstream_wording.py`, and `check_commitrail_records.py` passed.
