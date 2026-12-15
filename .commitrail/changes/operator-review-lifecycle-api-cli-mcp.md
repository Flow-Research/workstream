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
- Backend API & adapter composition:
  - `backend/app/modules/reviews/api/public.py` (closed strict Pydantic request/response models for review-lifecycle status & transition)
  - `backend/app/adapters/auth/__init__.py` and `backend/app/adapters/reviews/__init__.py` (thin composition helpers wrapping `JointLifecycleController`, `JointLifecycleReleaseControl`, `lifecycle_transition_authorization`, and `compensation_fulfillment_readiness` while preserving the frozen AUTH import boundary)
  - `backend/app/api/routes/reviews.py` (`GET /api/v1/operations/review-lifecycle` and `POST /api/v1/operations/review-lifecycle/transition` with active human system-Operator authority, idempotency-key exact replay vs conflict, and `x-workstream-action-id: review.lifecycle.activation.manage`)
  - `backend/tests/test_api_controls_openapi.py` (add the two new OpenAPI action declarations)
  - `backend/tests/reviews/test_human_review_http_cli_mcp.py` and `backend/tests/reviews/lifecycle/test_public_api.py` (and `backend/tests/test_ci_lane_catalogue.py` if registering the new test file)
- Go CLI & tests:
  - `cli/internal/api/reviews.go`, `cli/internal/api/reviews_test.go`, `cli/internal/command/review.go` (add `workstream operations review lifecycle status` and `transition`)
  - `cli/internal/command/artifact_operator.go`, `cli/internal/api/artifact_operator.go`, `cli/tests/integration/test_artifact_operator_http.py`, `cli/tests/journey/artifact_work.py` (remove retired `operations artifact readiness` subcommand and obsolete test cases)
- MCP Server & tests:
  - `mcp_server/workstream_mcp/tools/reviews.py`, `mcp_server/workstream_mcp/http_gateway.py`, `mcp_server/tests/test_reviews_tools.py`, `mcp_server/README.md` (add flat-schema `workstream_operations_review_lifecycle_get` and `workstream_operations_review_lifecycle_transition`)
- Docs:
  - `README.md`, `docs/cli_command_reference.md`, `docs/roadmap_status.md`

### Not allowed

- No changes to `JointLifecycleController` state machine edges, database schema/migrations, `LifecycleAuthorizationAdapter`, or `backend/app/modules/reviews/lifecycle/service.py` ownership boundaries.
- No parallel lifecycle state store, compatibility alias, or bypass of `review.lifecycle.activation.manage`.
- No secrets, tokens, private IPs, or personal emails in committed files.
- No live-mode Paystack changes or frontend work.

## Design and decisions

- **Single shared owner (`JointLifecycleController`):** The new `POST /api/v1/operations/review-lifecycle/transition` route constructs a `LifecycleTransitionCommand` and delegates directly to `JointLifecycleController.transition(...)` under `LifecycleAuthorizationAdapter` (`review.lifecycle.activation.manage`, system scope) and `compensation_fulfillment_readiness`, sharing the exact PostgreSQL fence, AUTH audit event, and `JointLifecycleTransition` history with `backend/scripts/transition_review_lifecycle.py`.
- **Exact idempotent replay without weakening `JointLifecycleController`:** `JointLifecycleController.transition` verifies `retained.command == checked` (including `deadline`) and re-validates AUTH replay via `authority.validate_replay(...)`. When an existing `JointLifecycleTransition` exists for `operation_id` and all caller-supplied fields (`actor_profile_id`, `identity_link_id`, `singleton_id`, `expected_generation`, `current_phase`, `target_phase`, `reason`) match `retained.command`, the adapter passes `retained.command.deadline` into `JointLifecycleController.transition(...)` so AUTH replay validation still executes and returns HTTP `200` (`replayed: true`). Any mismatch falls through with fresh input and returns `409 Conflict`.
- **System-scope Operator read guard:** `GET /api/v1/operations/review-lifecycle` requires an active human actor holding a **system-scoped** active `operator` grant (`scope_type = 'system'`); project-scoped operators, project managers, contributors, and service actors are denied with `403 Forbidden`.
- **Flat MCP schemas:** Both new MCP tools declare flat object `input_schema`s with explicit `additionalProperties: false` and zero `oneOf` unions.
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
| Public Operator review-lifecycle API enforces auth, transitions, replay, conflicts, and OpenAPI/boundary invariants | Real PostgreSQL 16 (`tests/reviews/lifecycle/test_transitions.py`), OpenAPI & ownership (`tests/test_api_controls_openapi.py`, `tests/test_behavior_ownership.py` — 182 passed), `module_boundaries`, `authorization_boundary`, `test_structure_boundary`, `behavior_ownership`, `ruff`, `docstr-coverage` (80.4%) | Verified locally | Full 25-lane CI matrix runs on PR |
| Go CLI lifecycle commands & retired `operations artifact readiness` removal pass | `cd cli && go test ./... && go vet ./...` + built-binary `cli/tests/integration/test_artifact_operator_http.py` (10 passed) | Verified locally | Real-API CLI contract CI job runs on PR |
| MCP Server flattened lifecycle tools pass | `uv --directory mcp_server run pytest --ignore=tests/integration -q` (959 passed, 0 failed), `ruff check`, `mypy` (32 files, 0 issues) | Verified locally | MCP real-API contract CI job runs on PR |
| Repo docs, wording, links, Commitrail, and agent gates pass | All 6 check scripts (`check_stale_*`, `check_markdown_links`, `check_commitrail_records`) + `test_lightweight_agent_gates.py` (31 passed) | Verified locally | None |
