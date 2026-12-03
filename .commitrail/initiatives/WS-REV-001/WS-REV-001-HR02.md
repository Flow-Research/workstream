# WS-REV-001-HR02 — Human-Review Resubmission Intake, Upload-Auth Finding Responses, and Revision Expiry

- Initiative: WS-REV-001
- Durable disposition: Complete
- Intended merge outcome: Complete the remaining end-to-end human contribution-review gaps (`0016_human_rev_intake_expiry`, contributor v2 resubmission intake & revision reads, `finding_responses` single-use upload-authorization + MCP passthrough, next-contributor re-claim unlock, and periodic human-review revision deadline expiry).

## Intent

PR #733 (`WS-REV-001-HR01`) delivered the core human contribution-review lifecycle (`accept`, `reject`, `needs_revision` + branded emails, review queue/leases/packets/expiry, CLI, and MCP). This change closes the remaining contributor resubmission, re-claim, and expiry gaps in the end-to-end human-review loop:
1. **Next-contributor submission after human `reject`, `revision_exhausted`, or `revision_expired`**: extend `task_revision_released_assignment_current()` so a new contributor claiming a returned task can submit fresh work.
2. **Contributor v2 resubmission after human `needs_revision`**: populate full `RevisionCandidate` lineage (including `prior_reward_selection` / `target_reward_selection`) on `TaskRevisionPreparation(source_kind='human_review')`, extend `select_submission_context()`, `lock_submission_context()`, `read_task_revisions()`, `project_current_revisions()`, `TaskEvaluationRevisionContext` / `TaskEvaluationRevisionService`, and the SQL intake/acceptance/dispatch/evaluation guards to accept `source_kind='human_review'` preparations paired with v1's admitting `allow_review` (`human_review_required=true`) routing manifest.
3. **`finding_responses` passthrough on single-use `SubmissionUploadAuthorization` + MCP**: persist `finding_responses_json`/`finding_responses_sha256` on `SubmissionUploadAuthorization`, reconstruct `SubmissionFindingResponseInput` cleanly into `SubmissionIntakeMetadata`, and forward `finding_responses` (`{finding_id, response_text}`) in MCP `submission_upload_authorize` JSON body only.
4. **Human-review revision deadline expiry**: add `expire_due_human_revisions()` with canonical lock order, successor checks, SQL custody/closure triggers, and `TaskRevisionExpired` notice-handler support, wired into the 60s `REVIEW_EXPIRY_SCAN_TASK` periodic sweep.

## Bounded change

### Allowed

- `.commitrail/initiatives/WS-REV-001/WS-REV-001-HR02.md`, `.commitrail/initiatives/WS-REV-001/OVERVIEW.md`, `docs/roadmap_status.md`.
- `backend/alembic/env.py` and `backend/alembic/versions/0016_human_revision_intake_and_expiry.py`.
- `backend/app/adapters/artifacts/__init__.py`, `backend/app/adapters/reviews/__init__.py`, `backend/app/adapters/tasks/__init__.py`.
- `backend/app/modules/authorization/api/submission_upload_authorization.py`, `backend/app/modules/authorization/submission_upload_authorizations.py`.
- `backend/app/modules/checkers/api/evaluation_context.py`, `backend/app/modules/checkers/revision_feedback.py`.
- `backend/app/modules/tasks/api/evaluation_revision.py`, `backend/app/modules/tasks/evaluation_revision.py`, `backend/app/modules/tasks/repository.py`, `backend/app/modules/tasks/submission_context.py`, and `backend/app/modules/tasks/revision/` (`expired_notice.py`, `expiry_event.py`, `human_revision.py`, `models.py`, `service.py`).
- `backend/tests/conftest.py`, `backend/tests/test_alembic.py`, `backend/tests/reviews/test_human_review_e2e.py`.
- `mcp_server/workstream_mcp/schemas.py`, `mcp_server/workstream_mcp/http_gateway.py`.

### Not allowed

- No backward-compatibility shims or parallel intake subsystems.
- No weakening of authorization, locked lineage, immutability, or SQL custody guards.
- No changes to unrelated modules or CI bypasses.

## Acceptance criteria

- [x] After human `needs_revision`, the contributor can lock v2 submission context, read current revision status (`read_task_revisions`), upload v2 (multipart or single-use `SubmissionUploadAuthorization`) with `finding_responses`, pass PRE/POST, re-enter the review queue, and resolve blocking findings.
- [x] After human `needs_revision` passes `deadline_at`, `expire_due_human_revisions()` atomically records `task_revision_expirations(source_kind='human_review')` and `TaskRevisionExpired` outbox notice (handled cleanly by `TaskRevisionExpiredNoticeOperation`), moves assignment to `revision_expired` and task to `ready`, and unlocks next-contributor re-claim.
- [x] After human `reject` or human revision cap exhaustion, `task_revision_released_assignment_current()` unlocks next-contributor fresh submission cleanly.
- [x] Alembic `0016_human_rev_intake_expiry` upgrades and downgrades cleanly when no retained `source_kind='human_review'` expiration receipts exist, and `EXPECTED_PUBLIC_SCHEMA_SHA256` matches PostgreSQL 16. Once human-review expiration receipts exist on a populated database, direct downgrade is unsupported and the `23514` downgrade guard blocks rollback to preserve immutable receipts (do not delete receipts; use forward fixes or point-in-time backup restore).

## Risk and review routing

- Risk class: L1 (SQL lifecycle custody triggers, submission intake & upload authorization, revision expiry)
- Required reviewers: Security, QA, Senior Engineer
- Human review focus: SQL guard parity in `0016_human_revision_intake_and_expiry.py` across `guard_selected_pre_submit_run_insert`, `require_submission_acceptance_current`, `submission_dispatch_valid`, `checker_input_context_valid`, `revision_preparation_source_current`, `task_revision_released_assignment_current`, and `guard_human_revision_expiration`, plus lock order and atomicity of `expire_due_human_revisions()`.

## Evidence

| Claim | Command or proof | Result | Remaining uncertainty |
|---|---|---|---|
| Isolated PostgreSQL 16 human-review E2E & Alembic | `run_isolated_tests.py` + `pytest tests/reviews/test_human_review_e2e.py tests/test_alembic.py` + `0016` upgrade/downgrade/upgrade round-trip | Passed | Full GitHub Actions CI run on PR. |
| MCP schema & gateway | `pytest tests/test_task_execution_contract_drift.py tests/test_task_execution.py tests/test_http_gateway.py`, `ruff`, `mypy` | Passed (111 passed) | None. |
| Boundaries, lint, and Agent Gates | `module_boundaries`, `authorization_boundary`, `test_structure_boundary`, `behavior_ownership`, `ruff`, Agent Gates | Passed | None. |
