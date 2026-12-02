# Change Record: Hosted Email Delivery & System-Scoped Welcome Dispatch

- **Initiative:** None
- **Status:** Complete
- **Risk Class:** L2 (Runtime Configuration & Worker Dispatch)
- **Roadmap Impact:** None — production bug fix for existing welcome and feedback email delivery.

## Intent

Restore hosted production delivery for role-grant welcome emails (both system-scoped and project-scoped), human-review revision emails, and post-submission feedback emails while preserving least-privilege secret isolation (only `platform-ops-worker` mounts `WORKSTREAM_RESEND_API_KEY_FILE`).

## Root Cause

1. `Settings.submission_feedback_email_enabled` derived strictly from `resend_api_key_file is not None`, so `api` and `submission-evaluation-worker` (which intentionally do not mount the Resend API key) always evaluated `submission_feedback_email_enabled == False` and never enqueued welcome, review, or feedback emails.
2. System-scoped admin role grants (`scope_type == "system"`) attempted to send welcome emails inside `api` via FastAPI `BackgroundTasks`, where the Resend API key is not mounted, and swallowed the exception.
3. `deploy/hosted/compose.submission-feedback-email.yml` only set `WORKSTREAM_SUBMISSION_FEEDBACK_EMAIL_ENABLED: "true"` on `platform-ops-worker`, not on `api` or `submission-evaluation-worker`.

## Allowed Files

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
- `.commitrail/changes/hosted-email-delivery-fix.md`

## Prohibited Changes

- Do not mount `WORKSTREAM_RESEND_API_KEY_FILE` or `resend_api_key` on `api` or `submission-evaluation-worker`.
- Do not weaken `email_verified = true` checks for notification recipients.

## Acceptance Criteria

- `Settings(environment="test", submission_feedback_email_enabled=True)` enables email enqueueing without requiring `resend_api_key_file`; `resend_api_key_file` still auto-enables it when not explicitly disabled.
- System-scoped admin role grants dispatch `workstream.outbox.send_system_admin_welcome_email` onto `workstream.submission_feedback_email` (`platform-ops-worker`) when `celery_broker_url` is configured and not eager.
- `deploy/hosted/compose.submission-feedback-email.yml` enables `WORKSTREAM_SUBMISSION_FEEDBACK_EMAIL_ENABLED=true` on `api`, `submission-evaluation-worker`, and `platform-ops-worker` while keeping `resend_api_key` mounted only on `platform-ops-worker`.
- Existing unit, topology, config, and hosted preflight tests pass.

## Verification

- `ruff check`
- `pytest tests/test_config.py tests/outbox/test_delivery_topology.py tests/authorization/test_welcome_email.py`
- Hosted preflight tests (`tests/test_hosted_preflight.py` / `deploy/hosted/tests`)
- `module_boundaries`, `authorization_boundary`, `test_structure_boundary`
- `check_markdown_links.py`, `check_stale_workstream_wording.py`, `check_commitrail_records.py`

## Reviewers & Human Focus

- Confirm `resend_api_key` remains isolated strictly to `platform-ops-worker`.
- Confirm system-scoped admin welcome emails never fail an already-committed grant on broker hiccup.
