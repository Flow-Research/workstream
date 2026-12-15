# operator-review-lifecycle-api-cli-mcp — Expose public Operator review-lifecycle API, Go CLI, and MCP tools, remove retired CLI artifact readiness subcommand, and record live AI & 3-node runner proofs

- Initiative: None
- Durable disposition: Complete
- Intended merge outcome: Expose system-Operator `GET /api/v1/operations/review-lifecycle` and `POST /api/v1/operations/review-lifecycle/transition` wrapping the existing `JointLifecycleController` and `review.lifecycle.activation.manage` AUTH contract across Backend API, Go CLI (`workstream operations review lifecycle status|transition`), and MCP Server (`workstream_operations_review_lifecycle_get`, `workstream_operations_review_lifecycle_transition`); remove the retired dead CLI subcommand `workstream operations artifact readiness`; and record the redacted 2026-12-15 hosted AWS proofs for live AI `mode: "assistant"` guide setup (`openai/gpt-5.6-luna` via OpenRouter) and 3-node `m7i.large` SmolVM runner scaling/failover in `docs/roadmap_status.md`.

## Intent

1. Close `#580` so system Operators can inspect and transition `joint_lifecycle_release_control` (`disabled -> shadow -> live`, `shadow -> disabled`, `live -> draining`, `draining -> disabled`) through the public REST API, Go CLI, and MCP Server with full AUTH (`review.lifecycle.activation.manage`), optimistic generation locking, and exact idempotency-key replay instead of relying solely on the local DB script `backend/scripts/transition_review_lifecycle.py`.
2. Remove the retired dead CLI subcommand `workstream operations artifact readiness` (whose backend route `/api/v1/operator/artifacts/readiness` was already removed) before cutting the v0.1 Go CLI release (`#562`).
3. Record the redacted 2026-12-15 hosted AWS live verification proofs for AI `mode: "assistant"` guide setup and 3-node SmolVM runner scaling/failover in `docs/roadmap_status.md`, and keep `docs/cli_command_reference.md` and `mcp_server/README.md` in exact sync.

## Current behavior

On `main` (`e96388684`):

- `JointLifecycleController` (`backend/app/modules/reviews/lifecycle/service.py`) and its AUTH contract (`review.lifecycle.activation.manage` in `backend/app/modules/authorization/lifecycle_authorization.py`) are implemented and tested, but exposed only via the local DB script `backend/scripts/transition_review_lifecycle.py`.
- `cli/internal/command/artifact_operator.go` still registers `workstream operations artifact readiness` targeting the retired `/api/v1/operator/artifacts/readiness` route.
- `docs/roadmap_status.md` still lists `#580` as script-only and lists hosted live-AI `mode: "assistant"` setup and multi-node runner scaling/failover as unverified live.

## Bounded change

### Allowed

- Create this standalone Commitrail change record `.commitrail/changes/operator-review-lifecycle-api-cli-mcp.md`.
- Backend AUTH, REV lifecycle owner, adapters, routes, and tests:
  - `backend/app/modules/authorization/domain/lifecycle.py`, `backend/app/modules/authorization/domain/action_groups.py`, `backend/app/modules/authorization/domain/audit_targets.py`, `backend/app/modules/authorization/runtime.py`, `backend/app/modules/authorization/kernel.py`, `backend/app/modules/authorization/prepared.py`, `backend/app/modules/authorization/prepared_admin_authority.py`, `backend/app/modules/authorization/lifecycle_authorization.py` (canonical system-Operator `authorize_status_read` and `record_transition_denial` audit evidence under `review.lifecycle.activation.manage`)
  - `backend/app/modules/reviews/api/public.py` (closed strict Pydantic request/response models for review-lifecycle status & transition)
  - `backend/app/modules/reviews/lifecycle/service.py` (REV-owned `allowed_next_phases`, `read_lifecycle_status`, and fenced `JointLifecycleController.transition_public` eliminating pre-fence replay races)
  - `backend/app/adapters/auth/__init__.py` and `backend/app/adapters/reviews/__init__.py` (thin composition helpers preserving the frozen AUTH import boundary)
  - `backend/app/api/routes/reviews.py` (`GET /api/v1/operations/review-lifecycle` and `POST /api/v1/operations/review-lifecycle/transition` using `get_authorization_actor`, `get_db_session`, single-tx AUTH, and `x-workstream-action-id: review.lifecycle.activation.manage`)
  - `backend/tests/test_api_controls_openapi.py`, `backend/tests/test_api_rate_controls.py`, and `backend/tests/reviews/lifecycle/test_transitions.py`
- Go CLI & tests:
  - `cli/internal/api/reviews.go`, `cli/internal/api/reviews_test.go`, `cli/internal/command/review.go`, `cli/internal/command/review_lifecycle_test.go` (add `workstream operations review lifecycle status` and `transition` with non-GET `GetBody=nil`, `OutcomeUnknown`, `safeMutationResponse`, and response binding)
  - `cli/internal/command/artifact_operator.go`, `cli/internal/api/artifact_operator.go`, `cli/tests/integration/test_artifact_operator_http.py`, `cli/tests/journey/artifact_work.py` (remove retired `operations artifact readiness` subcommand and obsolete test cases)
- MCP Server, container test, & docs:
  - `mcp_server/workstream_mcp/tools/reviews.py`, `mcp_server/workstream_mcp/http_gateway.py`, `mcp_server/tests/test_reviews_tools.py`, `mcp_server/tests/test_task_operation_contract_drift.py`, `mcp_server/README.md`, `scripts/test_hosted_mcp_container.py` (add flat-schema `workstream_operations_review_lifecycle_get` and `workstream_operations_review_lifecycle_transition` with response binding, uncertainty handling, `180` non-health OpenAPI operations, and `REVIEWED_TOOL_COUNT = 134`)
- Docs & Commitrail navigation:
  - `README.md`, `cli/README.md`, `docs/README.md`, `docs/cli_command_reference.md`, `docs/roadmap_status.md`, `.commitrail/INDEX.md`

### Not allowed

- No changes to `JointLifecycleController` state machine edges, database schema/migrations, or `REV_12A4A_CONTROL_TARGETS` file layout.
- No parallel lifecycle state store, raw-SQL AUTH bypass, compatibility alias, or bypass of `review.lifecycle.activation.manage`.
- No secrets, tokens, private IPs, or personal emails in committed files.
- No live-mode Paystack changes or frontend work.

## Design and decisions

- **Single shared owner (`JointLifecycleController`) & fenced replay:** `JointLifecycleController.transition_public` acquires the PostgreSQL advisory fence (`self._fence.lock_controller()`) FIRST, resolves any matching retained `JointLifecycleTransition` deadline inside the fence (eliminating concurrent same-key replay races), and then enters `self._authorization.lock_scope(command)` to run AUTH `validate_replay` or `consume_new`. No pre-fence ORM queries or duplicated edge tables remain in `app/adapters/reviews/__init__.py`.
- **Canonical AUTH custody & denial audit evidence on both `GET` and `POST`:** Both routes use `get_authorization_actor` + `_authorization_context` + `get_db_session` (eliminating double rate-limit charging and raw SQL on `admin_role_grants`). `GET` authorizes via `LifecycleAuthorizationAdapter.authorize_status_read` (locking actor, identity link, and active system `AdminRole.OPERATOR` grant in the same transaction, persisting `SensitiveAuthorizationDenied` on any denial while preserving PostgreSQL's `joint_lifecycle_authority_closure` invariant that `SensitiveAuthorizationAllowed` for `review.lifecycle.activation.manage` corresponds 1:1 with committed `joint_lifecycle_transitions` rows). `POST` persists `SensitiveAuthorizationDenied` via `PreparedAuthorizationService.deny_unsupported` over `ReviewLifecyclePrepareDenialResourceContext` in a clean transaction after product rollback.
- **Flat MCP schemas & safe mutation uncertainty:** Both MCP tools declare flat object `input_schema`s with explicit `additionalProperties: false`, zero `oneOf` unions, int64 bounds, response-payload binding, and `workstream_execution_uncertain` (`retryable=false`) on non-GET transport/timeout failures.
- **Dead CLI cleanup:** Removing `workstream operations artifact readiness` eliminates a command bound to a deleted backend route before v0.1 CLI release (`#562`).

## Acceptance criteria

- [x] `GET /api/v1/operations/review-lifecycle` returns `singleton_id`, `phase`, `generation`, `new_effects_enabled`, `fulfillment_source_instance_id`, `allowed_next_phases`, and last-transition metadata for active human system Operators, and denies non-system-operators (`403`) and unauthenticated callers (`401`).
- [x] `POST /api/v1/operations/review-lifecycle/transition` commits authorized transitions (`disabled -> shadow -> live`, `shadow -> disabled`, `live -> draining`, `draining -> disabled`) via `JointLifecycleController`, returns `201` (`replayed: false`) on new transition, `200` (`replayed: true`) on exact `Idempotency-Key` replay, `409` on changed replay / stale generation / invalid edge / blocked readiness, and `403` when lacking system Operator authority.
- [x] `workstream operations review lifecycle status` and `workstream operations review lifecycle transition` work in Go CLI with strict validation and tests.
- [x] Retired `workstream operations artifact readiness` is removed from Go CLI, tests, and `docs/cli_command_reference.md`.
- [x] `workstream_operations_review_lifecycle_get` and `workstream_operations_review_lifecycle_transition` are exposed in MCP Server with flat schemas and passing unit/catalogue/HTTP tests.
- [x] `docs/roadmap_status.md`, `docs/cli_command_reference.md`, `README.md`, and `mcp_server/README.md` reflect `#580` implementation plus redacted 2026-12-15 hosted AWS live-AI `mode: "assistant"` and 3-node runner scaling/failover proofs.
- [ ] Backend, Go CLI, MCP, OpenAPI, and repo doc/Commitrail gates pass locally and in CI, with applicable internal reviewers (`architecture`, `security`, `qa`, `documentation`) passing.

## Risk and review routing

- Risk class: L1 (touches system Operator lifecycle authorization surface, public API, CLI, and MCP)
- Required reviewers: `architecture`, `security`, `qa`, `documentation`
- Human review focus: Verify system-only Operator scope enforcement on read & transition, exact `JointLifecycleController` delegation and replay semantics, flat MCP schemas, clean removal of dead `operations artifact readiness`, and redacted live drill evidence in `docs/roadmap_status.md`.

## Evidence

| Claim | Command or proof | Result | Remaining uncertainty |
|---|---|---|---|
| Public Operator review-lifecycle API enforces AUTH, fenced concurrent replay, audit denials, conflicts, and OpenAPI/boundary invariants | Real PostgreSQL 16 (`tests/reviews/lifecycle/{test_contracts,test_fence,test_transition_storage,test_authority_binding,test_transitions}.py`: all 63 tests passed including 7/7 public API tests covering `SensitiveAuthorizationDenied` audit rows for non-operator admin/PM/revoked-op, suspended operator `actor_suspended`, provisioned `service` actor `permission_not_granted`, revoked identity link `identity_link_revoked`, deactivated operator `actor_deactivated`, concurrent `asyncio.gather` replay, 422s, cross-operator 409, and post-revocation 403), `module_boundaries`, `authorization_boundary`, `test_structure_boundary`, `behavior_ownership`, `ruff`, `docstr-coverage` (80.4%), and 364 architecture/OpenAPI/catalogue/contract tests | Verified locally | Full 25-lane CI matrix runs on PR |
| Go CLI lifecycle commands & retired `operations artifact readiness` removal pass | `cd cli && go test ./... && go vet ./...` (including `TestAdminReviewLifecycleClientEndpoints` and `TestOperationsReviewLifecycleCommands`) + built-binary `cli/tests/integration/test_artifact_operator_http.py` (10 passed) | Verified locally | Real-API CLI contract CI job runs on PR |
| MCP Server flattened lifecycle tools, error passthrough, uncertainty handling, and container test catalogue parity pass | `uv --directory mcp_server run --frozen pytest --ignore=tests/integration -q` (959 passed + 10/10 `test_reviews_tools.py` + `test_catalogue.py`), `ruff check`, `mypy` (32 files, 0 issues), and static parity check of `scripts/test_hosted_mcp_container.py` (`REVIEWED_TOOL_COUNT = 134` and exact `names[-30:]` tail) | Verified locally (container build executes in CI) | MCP real-API contract & hosted container CI jobs run on PR |
| Repo docs, wording, links, Commitrail, and agent gates pass | All 6 check scripts (`check_commitrail_records`, `check_markdown_links`, `check_stale_*`) + `scripts/test_lightweight_agent_gates.py` (31 passed, 182 subtests) | Verified locally | None |
