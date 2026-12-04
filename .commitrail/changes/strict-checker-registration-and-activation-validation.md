# Strict Checker Registration, Attachment, and Activation Validation

- Initiative: None
- Durable disposition: Complete
- Intended merge outcome: Fail-closed live runner image-cache validation on Operator checker registration, PM pre-submission approval, activation readiness, and guide activation; read-only Operator `GET /api/v1/operations/external-checker-registry/runner-images` endpoint; strict `input_schema.document.properties.requirement_id` validation at `approve-pre`; constrained `examples/incident_summary/registry.py` descriptor; and unified Operator/PM checker setup guide.
- Risk Class: L2 (Authorization-adjacent policy & operations surface; fail-closed validation on checker registration, guide approval, readiness, and activation)

## Intent

Close the live operational validation gap discovered during production MicroVM E2E drills:
1. Operators could register any syntactically valid `sha256:...` checker `image_digest` without verifying that a healthy MicroVM runner actually has that platform manifest cached, and had no read-only API to inspect cached runner digests.
2. Project managers could approve (`approve-pre`) and activate (`activate`) a guide with a `requirement_id` violating the checker's `input_schema` or referencing an uncached/unavailable runner image, only discovering the mismatch later as a contributor-facing `503 submission_infrastructure_unavailable`.
3. There was no unified Operator + Project Manager setup runbook linking runner image inventory, digest-pinned registration, `input_schema`/`requirement_id` binding, readiness checks, and activation.

## Bounded change

### Allowed Files
- `backend/app/interfaces/external_checker_execution.py`
- `backend/app/adapters/runner.py`
- `backend/app/adapters/checkers/external_service.py`
- `backend/app/adapters/checkers/__init__.py`
- `backend/app/adapters/projects/__init__.py`
- `backend/app/modules/checkers/api/external_policy.py`
- `backend/app/modules/checkers/api/external.py`
- `backend/app/modules/checkers/api/__init__.py`
- `backend/app/modules/checkers/external_registry.py`
- `backend/app/modules/checkers/router.py`
- `backend/app/api/deps/checker_registry.py`
- `backend/app/api/deps/guide_proposals.py`
- `backend/app/api/deps/guide_activation.py`
- `backend/app/api/deps/project_guide_reads.py`
- `backend/app/modules/projects/api/guide_activation.py`
- `backend/app/modules/projects/guide_activation/service.py`
- `backend/app/modules/projects/guide_compilation/proposal_service.py`
- `backend/app/modules/projects/guide_compilation/proposal_approval.py`
- `examples/incident_summary/registry.py`
- `docs/operations_checker_setup_guide.md`
- `docs/operations_operator_workflow.md`
- `docs/operations_project_operating_manual.md`
- `backend/scripts/test_lane_catalogue.py`
- `backend/tests/test_ci_lane_catalogue.py`
- `backend/tests/checkers/external/test_strict_checker_validation.py`
- `backend/tests/test_api_controls_openapi.py`
- `backend/tests/test_api_rate_controls.py`
- `mcp_server/contracts/guide_activation_readiness_get.json`
- `mcp_server/tests/test_task_operation_contract_drift.py`
- `.commitrail/changes/strict-checker-registration-and-activation-validation.md`

### Prohibited Changes
- No Rust runner protocol changes (`external_checkers/workstream-checker-service/**`) — reuse existing mTLS `placement` inventory (`RunnerReadiness.images`).
- No database schema/Alembic migrations.
- No network I/O while holding open PostgreSQL row or advisory locks.
- No relaxation of existing authorization, fail-closed, or idempotency-replay guards.
- No backward-compatibility aliases or dual code paths.

## Acceptance criteria

1. **Runner cached-image inventory:** `RemoteTlsExternalCheckerAdapter` exposes `runner_inventory()` (using existing read-only mTLS `placement` probe across all configured runner endpoints), returning cached `platform_manifest_digest` + `config_image_id` entries from healthy, non-draining runners, or raising `ExternalServiceUnavailableError` when no healthy runner responds.
2. **Operator runner-images read endpoint:** `GET /api/v1/operations/external-checker-registry/runner-images` (Operator authority `checker.registry.read`) returns the live cached runner image inventory so Operators can verify digests before registering.
3. **Fail-closed registration check:** When `WORKSTREAM_EXTERNAL_RUNNER_ENDPOINTS` is configured, `POST /api/v1/operations/external-checker-registry` verifies (outside DB transactions/locks) that `image_digest` is cached on at least one healthy, non-draining runner; returns `422` (`external_checker_image_not_cached`) if uncached and `503` (`external_checker_registry_unavailable`, `retryable=True`) if no healthy runner responds. When no remote runners are configured (local/unit test mode), registration remains self-contained.
4. **Strict `requirement_id` validation against `input_schema`:** `_resolve_attachments` in `external_policy.py` validates `attachment.requirement_id` against `entry.input_schema.document["properties"]["requirement_id"]` (when present, preserving local `$defs` `$ref` resolution and boolean `false` schemas) using Draft 2020-12 JSON Schema, rejecting mismatches at `approve-pre` with `409 approval_blocked` instead of allowing broken guide activation. `examples/incident_summary/registry.py` declares exact `requirement_id` `const` constraints in its PRE and POST `input_schema`s.
5. **Fail-closed runner-image verification at `approve-pre`, `readiness`, and `activate`:**
   - `GuideActivationUnmetReason` includes `checker_image_not_cached` and `checker_runner_unavailable`.
   - When remote runners are configured, `readiness` reports and `activate` blocks if any locked PRE/POST binding's `image_digest` is not cached on a healthy runner or if no healthy runner responds (probed before entering DB locks).
   - `approve-pre` similarly fails closed before opening DB locks if any newly attached PRE/POST `registry_entry`'s `image_digest` is not cached on a healthy runner.
6. **Unified Operator & PM Setup Guide:** `docs/operations_checker_setup_guide.md` documents the end-to-end Operator + PM workflow and is linked from `docs/operations_operator_workflow.md` and `docs/operations_project_operating_manual.md`.

## Verification

- Focused unit & API tests for:
  - `runner_inventory()` and `RunnerTransport.probe_all()` (healthy, partial-draining, unreachable, `fits_admission`, all-unavailable).
  - `GET /api/v1/operations/external-checker-registry/runner-images` (Operator allow/configured/unconfigured/503, non-Operator 404 concealment, non-human denial).
  - `POST /api/v1/operations/external-checker-registry` (cached passes, replay succeeds when runner unavailable, uncached -> 422 `retryable=False`, runner down -> 503 `retryable=True`).
  - `compile_external_checker_policy_bundle` (`requirement_id` matches `input_schema` -> passes; mismatch -> `ExternalCheckerPolicyError`; local `$ref` to `$defs` & boolean `false` schema; unconstrained `input_schema` -> passes).
  - `GuideActivationService.readiness` (`collect=True`) & `activate` (`collect=False`) + `ProjectGuideReadOperation.activation_readiness` (`checker_image_not_cached`, `checker_runner_unavailable`, and happy path with cached digests).
- Existing regression suites: `backend/tests/checkers/external/`, `backend/tests/projects/guide_activation/`, `backend/tests/project_reads/test_activation_readiness.py`, `backend/tests/test_api_controls_openapi.py`.
- Markdown link check & stale wording scan.
- Internal engineering reviewers per `.ci/reviewer-evidence/REVIEWER_MATRIX.md` (`qa-review`, `security-review`, `senior-engineer-review`, `docs-review`).

## Risk and review routing

- Risk class: L2 (Authorization-adjacent operations and policy approval/activation surface)
- Required internal reviewers: `qa-review`, `security-review`, `senior-engineer-review`, `docs-review`

## Evidence

- `backend/.venv/bin/pytest backend/tests/checkers/external/test_strict_checker_validation.py backend/tests/checkers/external/test_policy.py backend/tests/checkers/external/test_registry.py backend/tests/checkers/external/test_runtime.py backend/tests/test_api_controls_openapi.py -q`: 91 passed.
- `python3 scripts/check_markdown_links.py`: passed for 4 changed Markdown files.
- `python3 scripts/check_stale_workstream_wording.py`: passed.

## Human review focus

- Confirm runner-inventory probing occurs strictly outside DB transactions/locks.
- Confirm `GET /api/v1/operations/external-checker-registry/runner-images` enforces `checker.registry.read` Operator authority.
- Confirm fail-closed behavior when `WORKSTREAM_EXTERNAL_RUNNER_ENDPOINTS` is configured vs. unconfigured local/unit-test environments.
