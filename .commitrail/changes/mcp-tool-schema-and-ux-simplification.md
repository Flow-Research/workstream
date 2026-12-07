# MCP Tool Schema Compatibility, Agent UX Simplification & CLI Command Reference

- Initiative: None
- Durable disposition: Complete
- Intended merge outcome: Client-safe flat advertised MCP `inputSchema` across all 132 tools while preserving strict runtime Draft 2020-12 validation, enriched non-echoing validation errors, clearer tool/property descriptions, optional empty `body` on contribution policy publish/retire, and complete CLI command & `--input` payload reference (`docs/cli_command_reference.md`).
- Risk Class: L2

## Intent

Live agent usage (the Garden agent attempting to call `workstream_project_grants_issue`) and a full 132-tool subagent audit exposed three concrete agent UX defects in Workstream's MCP server:

1. **Client-incompatible JSON Schema combinators in advertised `inputSchema`:** 6 MCP tools (`workstream_project_grants_issue`, `workstream_admin_grants_issue`, `workstream_contribution_policy_update`, `workstream_submission_operation_get`, `workstream_admin_grants_list`, `workstream_actor_admin_grants_list`) advertised `oneOf`, `allOf`, `if`/`then`/`else`, `not`, `contains`, or multi-variant `anyOf` directly in their MCP `input_schema`. MCP client schema renderers cannot flatten these combinators and silently drop all `properties`, exposing `{ [k: string]: unknown }` to agents.
2. **Opaque validation errors:** 6 tool handlers returned bare `adapter_failure("invalid_tool_input", status=400)` without field paths or explanations, and `errors.py` suppressed safe static schema metadata (`enum` values, `const` values, allowed `additionalProperties` keys, `oneOf` branch requirements, `not.required` forbidden fields).
3. **Missing calling instructions & awkward shapes:** Several tools omitted upstream read-tool pointers (`if_match` quoted sentinel `'"no-current-policy"'`, `target` provenance in `guide_lifecycle.py`, `queue_entry_id`/`lease_id`/`finding_id` in `reviews.py`), and `workstream_contribution_policy_publish`/`retire` required an empty `body: {}`.

Additionally, this PR adds the complete CLI command and `--input` payload reference (`docs/cli_command_reference.md`) covering all 133 `workstream` CLI commands with placeholders for required and optional fields.

## Bounded change

### Allowed Files

- `.commitrail/changes/mcp-tool-schema-and-ux-simplification.md`
- `mcp_server/workstream_mcp/schemas.py`
- `mcp_server/workstream_mcp/errors.py`
- `mcp_server/workstream_mcp/http_gateway.py`
- `mcp_server/workstream_mcp/tools/*.py`
- `mcp_server/tests/*.py`
- `docs/cli_command_reference.md`

### Prohibited Changes

- Do not weaken runtime `Draft202012Validator` validation, authorization checks, or backend API contracts.
- Do not modify `mcp_server/contracts/*.json` or `backend/`.
- Do not echo caller input values (`exc.instance`) or secret tokens in error messages or `TextContent`.

## Acceptance criteria

1. Zero of the 132 advertised MCP `list_tools()` `inputSchema` definitions contain `oneOf`, `allOf`, `if`, `then`, `else`, `not`, `contains`, `minContains`, `maxContains`, `$ref`, `$defs`, or multi-variant non-null `anyOf`.
2. Runtime `Draft202012Validator` validation still rejects every invalid cross-field combination before backend dispatch on all 6 affected tools.
3. `workstream_contribution_policy_publish` and `workstream_contribution_policy_retire` accept omitted `body` (as well as `body: {}`).
4. All 6 custom post-schema validation handlers return structured `SafeFailure` with exact field path and message; `errors.py` surfaces safe static schema metadata (`enum`, `const`, allowed keys, `oneOf` branches, `not.required`) without leaking `exc.instance`.
5. Tool and property descriptions clearly document `if_match` format/sentinel, mutually exclusive fields, conditional fields, and upstream read tools.
6. `docs/cli_command_reference.md` documents all 133 CLI commands and 27 `--input` payload schemas with required/optional placeholders.
7. Full `mcp_server` test suite passes, including a new permanent regression test over all 132 advertised MCP schemas.

## Evidence

- `cd mcp_server && uv run pytest`
- `cd mcp_server && uv run ruff check` (if configured)
- Stale wording & markdown link check on `docs/cli_command_reference.md`

## Risk and review routing

- **Reviewers:** `qa-review`, `security-review` (verify no secret/PII/`exc.instance` leakage in enriched validation errors or `TextContent`), `senior-engineer-review`
- **Human Review Focus:** Confirm `advertised_input_schema()` cleanly projects `contribution_policy_update` `rules.items` and the 5 other tools without altering runtime validation or contract parity.
