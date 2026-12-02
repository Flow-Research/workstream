# Add voluntary contributor task skip and email-based role granting across API, MCP, and CLI

- Initiative: None
- Durable disposition: Complete
- Intended merge outcome: Contributors can voluntarily skip unsubmitted `in_progress` tasks back to `ready` (`POST /api/v1/tasks/{task_id}/skip`, MCP `workstream_task_skip`, CLI `workstream task skip`), and admins/project managers can grant admin and project roles by verified Flow Identity email (`target_actor_email`) or `target_actor_profile_id` across API, MCP, and CLI.

## Intent

1. Allow contributors and AI agents who claimed a task (`in_progress`) and decide not to finish it to release the task cleanly back to `ready` before submitting work, without manual database intervention, without broadening generic manager transitions, and without weakening ownership, locked lineage, or immutable audit evidence.
2. Remove the operational friction of manually looking up contributor UUIDs when granting admin or project roles by allowing callers to target an active human actor by their verified Flow Identity email (`target_actor_email`).

## Current behavior

- Once a contributor claims a task (`ready -> in_progress`), there is no public contributor operation in the backend API, MCP server, or Go CLI to release an unsubmitted assignment back to `ready`. Timed submission windows and revision-expiry reclaim remain deferred outside v0.1.
- Admin and project role grant endpoints (`POST /api/v1/admin-role-grants`, `POST /api/v1/projects/{project_id}/role-grants`), MCP tools, and Go CLI commands require `target_actor_profile_id` (UUID) even though Workstream already synchronizes verified Flow Identity emails onto `actor_profiles.contact_email` + `actor_identity_links.email_verified`.

## Bounded change

### Allowed

- `backend/alembic/versions/0004_contributor_task_skip.py` and `backend/app/modules/tasks/models.py` (allow `'task.skip'` in `task_command_receipts` CHECK constraints and `('task.skip', 'task.claim')` in `audit_events` authorization evidence constraint).
- `backend/app/modules/authorization/` (`ActionId.TASK_SKIP`, active definition reusing `PermissionId.TASK_CLAIM`, exact `task_resource_guard` requiring `in_progress` + `own_assignment` on first call and valid replay receipt on retry; mutually exclusive `target_actor_profile_id` / `target_actor_email` on `AdminRoleGrantIssueBody` and `ProjectRoleGrantIssueBody` and internal verified-email resolution in `router.py`).
- `backend/app/modules/actors/repository.py` (`find_active_human_ids_by_verified_email`).
- `backend/app/modules/audit/` and `backend/app/adapters/audit/` (`LifecycleAuditEventType.TASK_SKIPPED = "TaskSkipped"`, `in_progress -> ready`).
- `backend/app/modules/tasks/` (`TaskAuthorityOperation.SKIP`, `AssignmentStatus` `"skipped"`, `TaskCommandReplay` recovery, `AuthorizedTaskCommands.skip`, `POST /api/v1/tasks/{task_id}/skip`).
- `mcp_server/` (`workstream_task_skip` tool, `target_actor_email` support on `workstream_admin_grants_issue` and `workstream_project_grants_issue`, refreshed contract snapshots, and tests).
- `cli/` (`Client.SkipTask`, `workstream task skip`, `target_actor_email` support in `IssueAdminGrant` and `IssueProjectRole`, `cli/README.md`, and tests).
- Focused backend, MCP, and CLI tests protecting ownership, pre-submit guard, active-upload guard, idempotent replay, reclaim by another contributor, denial of non-owners / post-submit tasks, verified-email grant resolution, anti-enumeration on unauthorized callers, unverified-email rejection, and ambiguous-email fail-closed behavior.
- This Commitrail record (`.commitrail/changes/contributor-task-skip.md`).

### Not allowed

- Timed submission windows, automatic expiry, Celery expiry scanners, or `ProjectGuide` lease-duration fields (still deferred).
- Skipping tasks that already have a `Submission` or an active pending submission upload operation.
- Resolving unverified emails, allowing Workstream-side email editing, or disclosing email existence to unauthorized callers.
- Broadening generic manager transitions or weakening `authority_revoked` reconciliation.

## Design and decisions

- **Task skip action & permission:** `ActionId.TASK_SKIP = "task.skip"` reuses `PermissionId.TASK_CLAIM` under `ActionOwner.TASK_PROJECT_GRANT` (matching `SUBMISSION_UPLOAD_AUTHORIZE` reusing `PermissionId.SUBMISSION_CREATE`), guarded by `task_resource_guard` requiring `task_status == "in_progress"` and exact `own_assignment` (`assignment_contributor_id == actor_profile_id == assigned_to`).
- **Pre-submit custody guard:** `AuthorizedTaskCommands.skip` rejects any task that already has a `Submission` (`has_submission(task_id)`) or an active submission upload operation (`task.active_submission_operation_id is not None`) with `409`, so skip never conflicts with checking/review or in-flight intake custody.
- **Atomic release + replay:** Closes the exact active assignment (`status="skipped"`, `released_at=func.clock_timestamp()`), sets `task.status = "ready"`, `task.assigned_to = None`, records `TaskSkipped` audit event with `authorization_decision_id`, and commits a `TaskCommandReceipt` (`action_id="task.skip"`) so exact retries return the committed response even if another contributor later claims the task.
- **Verified Flow Identity email grant resolution:** `AdminRoleGrantIssueBody` and `ProjectRoleGrantIssueBody` accept exactly one of `target_actor_profile_id` or `target_actor_email`. `ActorRepository.find_active_human_ids_by_verified_email` matches case-insensitively only active human profiles with an active `email_verified=True` identity link. Authorization runs before any target-email existence or ambiguity error is disclosed (`403` for unauthorized callers, `409 target_actor_email_ambiguous` for authorized callers if >1 active human shares the email). All persisted grants, receipts, audit events, and welcome emails continue storing canonical `actor_profile_id` UUIDs.
- **MCP & CLI parity:** Expose `workstream_task_skip` in `mcp_server`, `workstream task skip` in `cli`, and `target_actor_email` on both admin and project role grant issue surfaces across API, MCP, and CLI.

## Acceptance criteria

- [x] Migration `0004_contributor_task_skip` upgrades cleanly from `0003_guide_doc_upload_auth` and enforces exact `task.skip` receipt/audit constraints.
- [x] Active assignee can skip an unsubmitted `in_progress` task via `POST /api/v1/tasks/{task_id}/skip`; task returns to `ready`, assignment is `skipped` with `released_at`, `TaskSkipped` audit event is recorded, exact retry replays cleanly, and another contributor can reclaim the task.
- [x] Non-owners, revoked submitters, non-`in_progress` tasks, tasks with an existing `Submission`, and tasks with an active submission upload operation are denied with no state mutation.
- [x] Admin and project role grants accept `target_actor_email` (mutually exclusive with `target_actor_profile_id`), resolve verified Flow Identity emails case-insensitively to canonical `actor_profile_id`, replay idempotently, prevent unauthorized email enumeration, and fail closed on unverified or ambiguous emails.
- [x] MCP tools (`workstream_task_skip`, `workstream_admin_grants_issue`, `workstream_project_grants_issue`) and Go CLI commands pass unit, contract-drift, and HTTP integration tests.
- [x] Backend, MCP, Go CLI, ruff, markdown link, stale wording, and Commitrail checks pass.

## Risk and review routing

- Risk class: L1 (task lifecycle state transition, authorization guards, role-grant target resolution, DB migration, public API + MCP + CLI)
- Required reviewers: Security, QA, architecture
- Human review focus: `task_resource_guard` in `task_authority.py`, `AuthorizedTaskCommands.skip` pre-submit/replay custody, `_resolve_grant_target_actor_id` anti-enumeration & verified-email lookup in `authorization/router.py`, and migration `0004_contributor_task_skip.py`.

## Evidence

| Claim | Command or proof | Result | Remaining uncertainty |
|---|---|---|---|
| Backend migration `0004`, task skip replay/denial, catalogue, OpenAPI, and email role grant tests pass against real PostgreSQL | Isolated PostgreSQL pytest via `backend/scripts/run_isolated_tests.py` | Passed | Hosted CI full suite. |
| MCP server unit and backend OpenAPI contract drift tests pass | `pytest` in `mcp_server/` (including `WORKSTREAM_MCP_OPENAPI_COMMAND`) | Passed (939+ tests, 92 drift checks) | Hosted CI. |
| Go CLI unit, vet, format, and HTTP integration tests pass | `go vet`, `go test ./...`, and `cli/tests/integration/test_contributor_task_mutations.py` | Passed | Hosted CI. |
| Lint and repo hygiene pass | `ruff check`, `check_markdown_links.py`, `check_stale_workstream_wording.py`, `check_commitrail_records.py` | Passed | Hosted CI. |

## Review findings

Internal security review on `05e4da962` returned `REQUEST_CHANGES` with 1 blocking finding (`SEC-01`), 1 operational handoff (`backend/alembic/env.py` head revision), and 3 medium/low findings (`SEC-02`, `SEC-03`, `SEC-04`). All 5 were resolved in the follow-up commit:

- **SEC-01 (resolved):** Replaced monkeypatched skip-denial proof with real PostgreSQL `SubmissionIntakeOperation` (`active_submission_operation_id`) and real `Submission` row tests, added revoked-submitter skip denial (`403`), and asserted zero `TaskSkipped` audit events and zero `task.skip` receipts persisted on denied skips.
- **Alembic preflight handoff (resolved):** Updated `_CURRENT_HEAD_REVISION = "0004_contributor_task_skip"` and `_SUPPORTED_STARTING_REVISIONS` in `backend/alembic/env.py` plus `backend/tests/test_alembic.py`.
- **SEC-02 (resolved):** Added deterministic `.order_by(ActorProfile.id)` in `ActorRepository.find_active_human_ids_by_verified_email` and deterministic non-caller probe selection on ambiguous matches so authorized callers consistently receive `409 target_actor_email_ambiguous`.
- **SEC-03 (resolved):** Scoped `find_active_human_ids_by_verified_email` by canonical `_configured_issuer(verifier)`.
- **SEC-04 (resolved):** Strengthened anti-enumeration assertions to exact identical `(status_code, error.code)` pairs and added unverified + ambiguous email tests for `POST /api/v1/projects/{project_id}/role-grants`.
