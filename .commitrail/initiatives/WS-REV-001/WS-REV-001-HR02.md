# WS-REV-001-HR02 — Human-Review Resubmission Intake, Upload-Auth Finding Responses, and Revision Expiry

- **Initiative**: `WS-REV-001`
- **Status**: `Complete`
- **Risk Class**: `L1` (SQL lifecycle custody triggers, submission intake & upload authorization, revision expiry)

## Intent & Gap Closed
PR #733 (`WS-REV-001-HR01`) delivered the core human contribution-review lifecycle (`accept`, `reject`, `needs_revision` + branded emails, review queue/leases/packets/expiry, CLI, and MCP). This change closes the remaining contributor resubmission and re-claim gaps in the end-to-end human-review loop:
1. **Next-contributor submission after human `reject`, `revision_exhausted`, or `revision_expired`**: extend `task_revision_released_assignment_current()` so a new contributor claiming a returned task can submit fresh work.
2. **Contributor v2 resubmission after human `needs_revision`**: populate `candidate` lineage on `TaskRevisionPreparation(source_kind='human_review')`, extend `select_submission_context()`, `lock_submission_context()`, `TaskEvaluationRevisionService`, and the SQL intake/dispatch/evaluation guards to accept `source_kind='human_review'` preparations paired with v1's admitting `allow_review` (`human_review_required=true`) routing manifest.
3. **`finding_responses` passthrough on single-use `SubmissionUploadAuthorization`**: persist `finding_responses_json`/`finding_responses_sha256` on `SubmissionUploadAuthorization` and forward them into `SubmissionIntakeMetadata` (plus MCP `submission_upload_authorize` input schema/gateway).
4. **Human-review revision deadline expiry**: add `expire_due_human_revisions()` with SQL custody/closure triggers and wire it into the 60s `REVIEW_EXPIRY_SCAN_TASK` periodic sweep.

## Allowed Files
- `.commitrail/initiatives/WS-REV-001/WS-REV-001-HR02.md`
- `.commitrail/initiatives/WS-REV-001/OVERVIEW.md`
- `.commitrail/INDEX.md`
- `docs/roadmap_status.md`
- `backend/alembic/env.py`
- `backend/alembic/versions/0007_human_revision_intake_and_expiry.py`
- `backend/app/adapters/artifacts/__init__.py`
- `backend/app/adapters/reviews/__init__.py`
- `backend/app/adapters/tasks/__init__.py`
- `backend/app/modules/authorization/api/submission_upload_authorization.py`
- `backend/app/modules/authorization/submission_upload_authorizations.py`
- `backend/app/modules/checkers/api/evaluation_context.py`
- `backend/app/modules/checkers/revision_feedback.py`
- `backend/app/modules/tasks/evaluation_revision.py`
- `backend/app/modules/tasks/repository.py`
- `backend/app/modules/tasks/revision/human_revision.py`
- `backend/app/modules/tasks/revision/models.py`
- `backend/app/modules/tasks/revision/service.py`
- `backend/app/modules/tasks/submission_context.py`
- `backend/tests/conftest.py`
- `backend/tests/test_alembic.py`
- `backend/tests/reviews/test_human_review_e2e.py`
- `mcp_server/workstream_mcp/schemas.py`
- `mcp_server/workstream_mcp/http_gateway.py`
- `mcp_server/contracts/submission_upload_authorize.json`

## Prohibited Changes
- No backward-compatibility shims or parallel intake subsystems.
- No weakening of authorization, locked lineage, immutability, or SQL custody guards.
- No changes to unrelated modules or CI bypasses.

## Acceptance Criteria
1. After human `needs_revision`, the contributor can upload v2 (both multipart and single-use `SubmissionUploadAuthorization`) with `finding_responses`, pass PRE/POST, re-enter the review queue, and have the reviewer read `finding_responses`, resolve blocking findings, and `accept` into atomic `FinalAcceptance` + submitter/reviewer `ContributionRecord`s.
2. After human `needs_revision` passes `deadline_at`, `expire_due_human_revisions()` atomically records `task_revision_expirations(source_kind='human_review')`, moves assignment to `revision_expired` and task to `ready`, and a second contributor can claim and submit cleanly.
3. After human `reject` or human revision cap exhaustion, a second contributor can claim the returned task and submit cleanly.
4. Alembic `0007` upgrades and downgrades cleanly, and `EXPECTED_PUBLIC_SCHEMA_SHA256` matches PostgreSQL 16.

## Verification & Reviewers
- Focused PostgreSQL 16 E2E tests (`tests/reviews/test_human_review_e2e.py`, `tests/test_alembic.py`, `tests/test_database_reset.py`), MCP contract-drift tests, `ruff`, `mypy`, Agent Gates.
- Required internal reviewers per `.ci/reviewer-evidence/REVIEWER_MATRIX.md`: `security-review`, `qa-review`, `senior-engineer-review`.

## Human Review Focus
- SQL guard parity in `0007_human_revision_intake_and_expiry.py` across `guard_selected_pre_submit_run_insert`, `submission_dispatch_valid`, `checker_input_context_valid`, `task_revision_released_assignment_current`, and `guard_human_revision_expiration`.
- Atomicity and lock order of `expire_due_human_revisions()`.
