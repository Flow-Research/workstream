# Fix pre-existing CLI public-contract CI failures on main

- Initiative: None
- Durable disposition: Complete
- Intended merge outcome: Both `cli-public-contract (http)` and `cli-public-contract (api)` pass cleanly against the consolidated v0.1 public API and Go CLI contracts without backward-compatibility shims or weaker redaction/contract checks.

## Intent

Restore green `cli-public-contract (http)` and `cli-public-contract (api)` CI suites on `main` after PR #725 consolidated guide setup dispatch, retired manual submission-artifact-policy and task-import-source/screen/release endpoints, standardized `422` invalid-cursor responses, added `ETag` JSON output on task detail reads, and added canonical JSON body `correlation_id` fallback.

## Current behavior

1. `cli/internal/api/guide_dispatch.go` passes `"application/json"` as the `query` argument to `Client.requestWithKey`, causing `POST /api/v1/projects/{project}/guides/{guide}/setup?application/json`.
2. `cli/tests/integration/test_guide_dispatch_http.py` still invokes the retired `project guide assist` and `project guide compile-requirements` commands instead of `project guide setup-start --mode assistant|manager_authored`.
3. `cli/tests/integration/test_guide_artifact_policy_mutations_http.py` tests the retired `project guide artifact-policy create/update` commands whose CLI and backend mutation owners were removed in PR #725.
4. `cli/tests/integration/test_guide_approval_http.py`, `test_guide_post_approval_http.py`, and `test_guide_post_correction_http.py` assert `"correlation_id" not in error` when `X-Correlation-ID` reflects a bearer token even though the canonical JSON error body supplies a distinct, safe `correlation_id` fallback; they did not test reflected body `correlation_id`.
5. `cli/tests/integration/test_public_self_service.py`, `task_journey.py`, `manager_task_journey.py`, `contributor_task_journey.py`, `contributor_candidate_journey.py`, `project_role_read_journey.py`, and `test_task_batch_public_api.py` retain pre-PR-#725 expectations (`project_roles` on `ActorProfileResponse`, forbidden `source_ref`/`source_type`/`import_batch_id` on `TaskCreate`, missing `etag` on `project task -o json`, retired `screen`/`release` and `source-declare`/`source-upload`/`source-download` commands, `TaskImportItemInput`, and `400` instead of `422` for `invalid_cursor`).

## Bounded change

### Allowed

- `cli/internal/api/guide_dispatch.go` (pass empty query string `""` to `requestWithKey`).
- `cli/tests/integration/` tests and journey helpers affected by the pre-existing `cli-public-contract` failures, including removing the obsolete `test_guide_artifact_policy_mutations_http.py`.
- This Commitrail record (`.commitrail/changes/fix-cli-public-contract.md`).

### Not allowed

- Backend product API changes, migrations, or backward-compatibility aliases/shims.
- Weakening credential redaction, `outcome_unknown` boundaries, or test coverage of live CLI contracts.
- Unrelated refactors or workflow/CI gate changes.

## Design and decisions

- Fix the genuine Go CLI bug in `cli/internal/api/guide_dispatch.go` where `"application/json"` was passed into the `query` parameter of `requestWithKey` (`openRequest` already sets `Content-Type: application/json` for non-nil bodies).
- Remove `cli/tests/integration/test_guide_artifact_policy_mutations_http.py` because the manual submission-artifact-policy create/update routes and Go CLI commands were intentionally removed in PR #725 (paralleling the removal of `test_guide_sufficiency_mutations_http.py`); read coverage remains in `test_guide_inspection_http.py` and `test_guide_inspection_public_api.py`.
- Rewrite `cli/tests/integration/test_guide_dispatch_http.py` around `project guide setup-start` for both `assistant` (including default mode) and `manager_authored` modes.
- In `test_guide_approval_http.py`, `test_guide_post_approval_http.py`, and `test_guide_post_correction_http.py`, assert that a reflected `X-Correlation-ID` header never leaks and does not hide a safe canonical JSON body `correlation_id` fallback (matching `test_http_boundary.py`), and additionally assert that when both header and body `correlation_id` reflect the bearer token, `correlation_id` is omitted entirely.
- Align `test_public_self_service.py`, its journey helpers, and `test_task_batch_public_api.py` with the current public API (`ActorProfileResponse`, `TaskCreate`, `project task` ETag JSON output, `publish`, `422 invalid_cursor`, and single-call `task-batch import`/`publish`).

## Acceptance criteria

- [x] `go vet ./...`, `gofmt`, `go mod tidy -diff`, and `go test ./...` pass in `cli/`.
- [x] `ruff check cli/tests` and `ruff format --check cli/tests` pass.
- [x] All `cli-public-contract (http)` suites pass locally against the built Go CLI binary.
- [x] All `cli-public-contract (api)` suites (`*_public_api.py`, `test_public_self_service.py`, `test_task_batch_public_api.py`) pass locally against real PostgreSQL and MinIO.
- [x] Credential reflection redaction (`credential_canary_AAA` and UUID bearer tokens in headers, codes, and body `correlation_id`) is preserved and tested.
- [x] Repository hygiene checks (`check_markdown_links.py`, `check_stale_workstream_wording.py`, `check_commitrail_records.py --base-ref origin/main`) pass.

## Risk and review routing

- Risk class: L2
- Required reviewers: QA, test delta, security
- Human review focus: `cli/internal/api/guide_dispatch.go` query-string fix, reflected-credential `correlation_id` assertions, and removal of obsolete `test_guide_artifact_policy_mutations_http.py`.

## Evidence

| Claim | Command or proof | Result | Remaining uncertainty |
|---|---|---|---|
| Go CLI builds and passes unit/contract tests | `go mod tidy -diff`, `gofmt`, `go vet ./...`, `go test ./...` in `cli/` | Passed locally | None. |
| `cli-public-contract (http)` passes | All 3 pytest suites from `.github/workflows/cli.yml` against built binary | Passed locally (329 + 103 + 190 tests) | Hosted CI run on PR head. |
| `cli-public-contract (api)` passes | `test_public_self_service.py`, `test_task_batch_public_api.py`, and native `*_public_api.py` via `run_isolated_tests.py` | Passed locally against PostgreSQL 16 + MinIO | Hosted CI run on PR head. |
| Repo lint and hygiene pass | `ruff check/format`, `check_markdown_links.py`, `check_stale_workstream_wording.py`, `check_commitrail_records.py` | Passed locally | None. |

## Review findings

No open findings. No roadmap impact (`docs/roadmap_status.md` unchanged) because this PR restores existing CLI contract tests and fixes a query-string bug in an already-shipped CLI command without altering capabilities or exposure.
