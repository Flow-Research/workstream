# WS-REV-001-HR-A — Human review policy, schema, SQL guards, and lock-order foundation

- Initiative: `WS-REV-001`
- Durable disposition: `Complete`
- Risk: `L1` — Immutable policy lineage hashing, PostgreSQL schema/triggers, lock ordering, and award-completeness custody.
- Intended merge outcome: `ReviewPolicy` stops accepting caller-supplied `reject_policy` and synthesizes `return_to_ready` while preserving historical `close_task` hash verification; forward migration `0004_human_review_foundation` installs `submission_finding_responses`, `review_command_requests`, `review_decision_requests.authorization_decision_event_id`, canonical lock ordering in `guard_review_source_creation()`, source-dispatched `FinalAcceptance` closure, `review_pending` attempt transitions (`needs_revision` / `human_review_rejected` / `revision_limit_reached`), `review_rejected` assignment terminal guards, and `completed_review` SQL award-completeness enforcement; `ReviewPacketRepository.store()` adopts canonical `queue -> lease` lock order and caller-preallocated `packet_manifest_id`. No public human-review routes or runtime writers are exposed yet.

## Intent

Before implementing human review admission, claim, decision, and revision runtime slices (`HR-B` through `HR-F`), the underlying policy contract and PostgreSQL schema/triggers must remove pre-existing blockers and lock-order cycles:

1. **Fixed human rejection semantics**: Human `reject` always returns the Task to `ready` (`Submission.attempt_status='rejected'`, `status_reason='human_review_rejected'`, `TaskAssignment.status='review_rejected'`, `Task.status='ready'`, `Task.assigned_to=NULL`). Remove `reject_policy` from caller-writable `ReviewPolicyInput`, synthesize `return_to_ready` for new policies, preserve exact historical `close_task` v1/v2 hash verification, and block new `close_task` inserts at PostgreSQL.
2. **Canonical lock order**: `guard_review_source_creation()` currently locks `review_leases -> review_queue_entries -> workstream_tasks`, and `ReviewPacketRepository.store()` locks `review_leases -> review_queue_entries`, both contradicting the canonical `Task -> Assignment/Submission -> Queue -> Lease` partial order. Fix both before concurrent claim/decision writers exist.
3. **Packet preallocation**: `ReviewPacketRepository.store()` currently allocates `packet.id` internally, preventing AUTH PREP from binding exact `packet_manifest_id` before insert. Accept optional caller-preallocated `packet_manifest_id` and verify it on idempotent replay.
4. **Database integrity seams**:
   - `final_acceptance_source_authority` currently calls `guard_task_routing_closure()` unconditionally, rejecting any `human_review` `FinalAcceptance` at commit. Scope routing closure to `acceptance_source='task_post_submit_route'` and validate `human_review` acceptance source against `reviews` (`decision='accept'`).
   - `guard_submission_attempt_status()` and `ck_submissions_status_reason` must permit Review-backed `review_pending -> needs_revision` and `review_pending -> rejected` (`human_review_rejected` or `revision_limit_reached`).
   - `task_assignments` terminal guards must protect `review_rejected` as an immutable terminal state backed by `reviews(decision='reject')`.
   - Award-completeness triggers must enforce exact complete award sets for both `accepted_submission` and `completed_review` contributions.
   - Add `review_decision_requests.authorization_decision_event_id` (nullable for retained pre-feature rows, unique non-null FK to `audit_events.id` for new rows), `review_command_requests` (for `review.claim`, `review.release`, `review.decline_preference`, `review.lease.force_release` exact replay), and `submission_finding_responses`.

## Allowed files

- `.commitrail/initiatives/WS-REV-001/WS-REV-001-HR-A.md`
- `backend/alembic/env.py`
- `backend/alembic/versions/0004_human_review_foundation.py`
- `backend/app/modules/projects/api/policy_lineage.py`
- `backend/app/modules/projects/schemas.py`
- `backend/app/modules/projects/models.py`
- `backend/app/modules/projects/policy_mutation_service.py`
- `backend/app/modules/reviews/models.py`
- `backend/app/modules/reviews/decision/models.py`
- `backend/app/modules/reviews/packet/repository.py`
- `backend/app/modules/tasks/models.py`
- `backend/app/modules/tasks/api/contributor_reads.py`
- `backend/app/modules/tasks/api/submission_history.py`
- `mcp_server/workstream_mcp/schemas.py`, `mcp_server/contracts/review_policy_put.json`, `mcp_server/tests/test_policies.py` (only for removing caller-writable `reject_policy` and accepting `return_to_ready` / retained `close_task` reads)
- `cli/internal/api/guide_config.go`, `cli/internal/api/guide_inspection.go`, `cli/tests/integration/test_guide_*_http.py` (same policy contract alignment)
- Affected tests in `backend/tests/conftest.py`, `backend/tests/projects/review_policy/`, `backend/tests/reviews/`, `backend/tests/test_policy_identity_lineage.py`, `backend/tests/test_projects.py`, `backend/tests/test_tasks.py`, `backend/tests/test_alembic.py`, `backend/scripts/`

## Prohibited changes

- Do not expose new public `/api/v1/reviews/*` HTTP routes or activate planned `review.*` AUTH actions in this slice.
- Do not modify `backend/alembic/baseline/v01_schema.sql` or already-applied migrations `0001`–`0003`.
- Do not alter existing `human_review_required=false` automatic acceptance behavior or weaken existing SQL closure/immutability guards.
- Do not rewrite retained `close_task` policy hashes or add backward-compatibility aliases for caller-supplied `reject_policy`.

## Acceptance criteria

- `ReviewPolicyInput` forbids `reject_policy`; new policies persist and hash `reject_policy="return_to_ready"`; retained `close_task` v1/v2 policies still verify their exact stored digests; PostgreSQL rejects new `close_task` policy inserts.
- Forward migration `0004_human_review_foundation` upgrades cleanly from `0003_guide_doc_upload_auth` and downgrades cleanly on empty new tables.
- Direct PostgreSQL tests prove:
  - `guard_review_source_creation()` locks `workstream_tasks` before `review_queue_entries` and `review_leases`.
  - `final_acceptance_source_authority` permits valid `human_review` `FinalAcceptance` rows while continuing to enforce full routing closure for `task_post_submit_route`.
  - `guard_submission_attempt_status()` permits Review-backed `review_pending -> needs_revision`, `review_pending -> rejected` (`human_review_rejected` and `revision_limit_reached`), and rejects unbacked transitions.
  - `task_assignments` enforces immutable `review_rejected` backed by `reviews(decision='reject')`.
  - `completed_review` contributions enforce exact complete award sets in PostgreSQL (rejecting missing or extra awards).
  - `review_command_requests` and `submission_finding_responses` enforce UUIDv7, uniqueness, FK lineage, and immutability.
- `ReviewPacketRepository.store()` locks `ReviewQueueEntry` before `ReviewLease`, accepts optional `packet_manifest_id`, and rejects conflicting replay IDs.

## Verification

- Real PostgreSQL `pytest` suites: `tests/test_policy_identity_lineage.py`, `tests/projects/review_policy/`, `tests/reviews/`, `tests/test_review_queue_persistence.py`, `tests/test_review_lease_persistence.py`, `tests/test_alembic.py`, plus new focused PostgreSQL guard tests for `0004_human_review_foundation`.
- Affected CLI (`go test ./...`) and MCP (`pytest` contract drift/policy tests) verification.
- `ruff` / lint and schema contract checks.

## Reviewers

- `security`, `architecture`, `qa`, `senior-engineer`, `test-delta` (per `.ci/reviewer-evidence/REVIEWER_MATRIX.md` for L1 schema/policy/custody changes).

## Human review focus

- Verify historical `close_task` policy hashes remain untouched and verifiable while new inserts are blocked.
- Verify `0004_human_review_foundation.py` preserves all existing `task_post_submit_route` closure checks while enabling `human_review` acceptance, attempt, assignment, and reviewer award-completeness guards.
- Verify lock order in both `guard_review_source_creation()` and `ReviewPacketRepository.store()`.
