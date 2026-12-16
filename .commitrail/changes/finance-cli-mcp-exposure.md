# finance-cli-mcp-exposure — Expose all 30 user-facing Finance API routes in Go CLI and MCP Server

- Initiative: None
- Durable disposition: Complete
- Intended merge outcome: Expose all 30 user-facing Finance REST routes (6 contributor self-service `/api/v1/finance/me/*` routes and 24 Finance Authority `/api/v1/finance/admin/*` routes) in both Go CLI (`workstream finance ...`, bringing CLI to `164` commands) and MCP Server (`workstream_finance_*` across new `workstream_mcp/tools/finance.py`, bringing MCP to `164` client-safe flattened tools across `17` modules), while keeping the 9 internal/webhook/worker-callback routes excluded from user clients; update `scripts/test_hosted_mcp_container.py`, `docs/cli_command_reference.md`, `cli/README.md`, `mcp_server/README.md`, `README.md`, and `docs/roadmap_status.md`.

## Intent

1. Expose every currently available user-facing Finance REST route (`6` contributor `/api/v1/finance/me/*` + `24` Finance Authority `/api/v1/finance/admin/*`) in both the v0.1 Go CLI and MCP Server before publishing the v0.1 CLI GitHub Release (`#562`), so contributors can manage their NGN bank accounts and check earnings and Finance Authorities can configure sources/bindings/rules/payees/destinations/arrangements/execution, inspect/plan/authorize obligations, preview/release payout batches, and submit Paystack transfer OTPs without raw `curl` calls.
2. Preserve strict client-safety and security boundaries:
   - Keep the `9` internal/service/webhook routes (`POST /api/v1/finance/webhooks/paystack`, `4` `/api/v1/finance/workstream/*`, and `4` `/api/v1/compensation/awards/{award_id}/*`) excluded from CLI and MCP.
   - Keep every MCP tool `input_schema` completely flat and closed (`additionalProperties: false`, zero `oneOf`/`allOf`/`if`/`then`/`else`/`not`/`$ref`/`$defs`).
   - Handle non-GET transport/timeout uncertainty cleanly (`OutcomeUnknown` in Go CLI; `workstream_execution_uncertain`, `retryable=false` in MCP) and never log or echo secret transfer OTPs or bearer tokens.
   - Send explicit JSON `null` for nullable-without-default Pydantic v2 fields (`expected_revision`, `ngn_per_point`, `expected_active_rule_id`, `destination_id`, `agreement_reference`, `agreement_sha256`, `expected_active_arrangement_id`, `expected_previous_attempt_id`) when omitted by CLI/MCP callers so users never hit avoidable 422 missing-field errors.

## Current behavior

On `main` (`18a4b5272219`):

- All `35` `/api/v1/finance/*` routes and `4` `/api/v1/compensation/awards/*` routes are mounted and live on hosted AWS (with Paystack in `test` mode).
- Go CLI exposes `134` commands and MCP Server exposes `134` tools across `16` modules; none of the `30` user-facing Finance routes are exposed in CLI or MCP yet.

## Bounded change

### Allowed

- Create this standalone Commitrail change record `.commitrail/changes/finance-cli-mcp-exposure.md`.
- Go CLI & tests:
  - `cli/internal/api/finance.go`, `cli/internal/api/finance_test.go`
  - `cli/internal/command/finance.go`, `cli/internal/command/finance_test.go`, `cli/internal/command/command.go`
- MCP Server, container test, & tests:
  - `mcp_server/workstream_mcp/tools/finance.py`
  - `mcp_server/workstream_mcp/http_gateway.py`
  - `mcp_server/workstream_mcp/server.py`
  - `mcp_server/tests/test_finance_tools.py`
  - `mcp_server/tests/test_catalogue.py`
  - `mcp_server/tests/test_schemas.py`
  - `scripts/test_hosted_mcp_container.py`
- Docs:
  - `docs/cli_command_reference.md`, `cli/README.md`, `mcp_server/README.md`, `docs/roadmap_status.md`, `docs/README.md`, `README.md`

### Not allowed

- No backend Finance domain logic, database schema, migration, or Paystack live-mode cutover changes.
- No exposure of the `9` internal/webhook/service-callback routes (`webhooks/paystack`, `/finance/workstream/*`, `/compensation/awards/*`).
- No top-level or nested client-breaking JSON Schema combinators (`oneOf`, `allOf`, `if`/`then`/`else`, `not`, `$ref`, `$defs`).
- No logging, printing, or echoing of bearer tokens, bank account numbers in error hints, or Paystack transfer OTPs.

## Design and decisions

- **Go CLI (`workstream finance ...`, 30 commands):**
  - Contributor self-service under `workstream finance me`: `earnings`, `banks`, `bank-accounts list|add|set-default|remove` (`6` commands).
  - Finance Authority under `workstream finance`: `source get|configure`, `bindings list|configure`, `execution set`, `payout-batches preview|release`, `payees create|get|suspend`, `destinations create|activate|revoke`, `arrangements create`, `rules create-draft|get|update-draft|publish`, `obligations list|get|plan|replace-plan|authorize`, `transfers submit-otp` (`24` commands).
  - Reuses the existing bounded HTTP request helper pattern (`GetBody = nil` on non-GET mutations, `OutcomeUnknown` on uncertain mutation transport errors, strict UUID validation on path parameters, exact status code expectations, and validated JSON output).
- **MCP Server (`workstream_mcp/tools/finance.py`, 30 tools):**
  - Exposes exact 1:1 flattened tools (`workstream_finance_me_*` and `workstream_finance_*`), bringing total tools from `134` to `164` across `17` modules.
  - Wraps the JSON array returned by `GET /api/v1/finance/admin/obligations` into `{"items": [...]}` so MCP `structured_content` is always a valid JSON object.
  - Marks all mutation tools `read_only_hint=False, destructive_hint=True` and returns `workstream_execution_uncertain` (`retryable=False`) on non-GET transport/timeout/invalid-payload errors without echoing request secrets (such as `otp` or `account_number`).
- **Roadmap reconciliation:** Updates `docs/roadmap_status.md` to record `#580` as deployed & proven on hosted AWS (`18a4b5272219`) and Finance CLI/MCP exposure (`164` CLI commands, `164` MCP tools) as implemented & exposed, keeping Paystack live-mode payout cutover, CLI GitHub Release (`#562`), and cold-capacity benchmarks as the remaining v0.1 release gates.

## Acceptance criteria

- [x] All `30` user-facing Finance commands are registered under `workstream finance`, enforce strict argument/UUID validation, send exact request bodies (including explicit `null` for nullable-without-default Pydantic fields), and pass `go vet ./...` and `go test ./...`.
- [x] All `30` user-facing Finance MCP tools are registered in `workstream_mcp/tools/finance.py`, pass flat-schema combinator checks (`test_schemas.py`), pass catalogue parity (`test_catalogue.py`), pass dedicated request/validation/error/uncertainty/OTP-privacy tests (`test_finance_tools.py`), and pass `ruff` and `mypy`.
- [x] `scripts/test_hosted_mcp_container.py` expects `REVIEWED_TOOL_COUNT = 164` and includes the new `workstream_finance_*` tail.
- [x] `docs/cli_command_reference.md`, `cli/README.md`, `mcp_server/README.md`, `README.md`, and `docs/roadmap_status.md` are fully updated and pass all markdown link, stale wording, and Commitrail checks.
- [ ] Internal reviewers (`security`, `qa`, `architecture`, `documentation`) pass with all valid findings addressed.

## Risk and review routing

- Risk class: L1 (exposes Finance Authority payout authorization, payout-batch release, bank-account management, and transient OTP submission surfaces in CLI and MCP)
- Required reviewers: `architecture`, `security`, `qa`, `documentation`
- Human review focus: Verify exact parity with backend Finance schemas (including nullable-without-default fields), strict exclusion of the 9 internal/webhook routes, zero OTP/secret leakage in CLI/MCP errors or logs, safe non-GET uncertainty handling, and flat MCP schemas.

## Evidence

| Claim | Command or proof | Result | Remaining uncertainty |
|---|---|---|---|
| Go CLI 30 Finance commands & client unit tests + live read-only AWS smoke | `cd cli && go vet ./... && go test ./...` (all packages pass; `TestFinanceClientAll30Endpoints`, `TestFinanceClientValidationAndMutationUncertainty`, `TestFinanceCommandsAll30Dispatch`, `TestFinanceCommandsRejectMissingRequiredFlags`), compiled CLI count verified (`164` total / `30` finance), and live read-only smoke (`workstream finance me earnings`, `bank-accounts list`, `banks`) passed against `https://workstream.flowresearch.tech` | Verified locally | Multi-platform CLI release proof runs on PR |
| MCP Server 30 Finance tools, flat schema checks, catalogue parity, lint & typecheck | `uv --directory mcp_server run --frozen pytest --ignore=tests/integration -q` (968 passed after assertion fix), `pytest tests/test_finance_tools.py tests/test_catalogue.py tests/test_schemas.py -q` (19 passed), `ruff check workstream_mcp tests` (0 errors), `mypy workstream_mcp` (33 files, 0 issues) | Verified locally | Hosted MCP container build runs in CI |
| Docs, links, stale wording & Commitrail checks | `check_markdown_links.py`, `check_stale_artifact_contracts.py`, `check_stale_authorization_docs.py`, `check_stale_review_contracts.py`, `check_stale_workstream_wording.py`, `check_commitrail_records.py --base-ref origin/main`, `test_lightweight_agent_gates.py` (31 passed) | Verified locally | None |
