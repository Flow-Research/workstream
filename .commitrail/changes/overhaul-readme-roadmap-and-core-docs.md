# overhaul-readme-roadmap-and-core-docs — Reconcile README, v0.1 roadmap ledger, and core docs with merged main

- Initiative: None
- Durable disposition: Complete
- Intended merge outcome: Reconcile `README.md`, `docs/roadmap_status.md`, `docs/README.md`, `.commitrail/INDEX.md`, `CONTRIBUTING.md`, client/deploy READMEs, and core architecture/operations docs with merged v0.1 behavior on `main` while repairing all broken relative links and anchors.

## Intent

`README.md`, `docs/roadmap_status.md`, and several core entry, client, deployment, and operations documents have accumulated severe drift relative to merged `main`: `docs/roadmap_status.md` grew into a 214 KB (`2,354`-line) append-only log of contradictory chunk notes, `README.md` still reports implemented and live-proven v0.1 capabilities (human review, reviewer contributions, Finance/Paystack backend) as missing, client/deploy READMEs cite removed endpoints and wrong counts, and several active docs contain broken links or pre-cutover state-machine/authorization statements.

This change restores a concise, internally consistent, evidence-backed v0.1 documentation set that accurately distinguishes implemented, publicly exposed, deployed, and deferred capabilities without inventing new product claims.

## Current behavior

On `main` (`19115ed4b623`):

- `docs/roadmap_status.md` is `2,354` lines (~214 KB), repeats PR/chunk notes verbatim across sections, cites retired migration numbers (`0034`, `0067`) and stale counts, and contradicts itself on human review, Finance/Paystack, and hosted proof.
- `README.md` still states that live human review and reviewer contribution records are "not complete yet" and "Payment delivery is planned, not available", omits MCP/TUI/headless CLI auth details, and references `deploy/` as containing Flow Identity.
- `docs/README.md` links to deleted `../deploy/identity/README.md`, repeats 4 links, and omits 13 active guides/specs including `cli_command_reference.md`, `operations_checker_setup_guide.md`, and `spec_submission_execution.md`.
- `.commitrail/INDEX.md` carries stale status/next-boundary rows across 10 initiatives (`WS-SUBMIT-001`, `WS-MCP-002`, `WS-CLI-001`, `WS-ARCH-001`, `WS-ART-001`, `WS-AUTH-001`, `WS-CON-001`, `WS-POL-003`, `WS-XINT-003`, `WS-ENG-009`).
- `mcp_server/README.md`, `cli/README.md`, and `deploy/hosted/README.md` contain outdated tool/command counts, removed command/endpoint names (`screen`/`release`, `/requirements/compile`, `preparations`), stale Flow Identity deployment references, and contradicted operational details.
- Core architecture and operations docs (`docs/workstream_reference.md`, `docs/architecture_lifecycle_state_machine.md`, `docs/architecture_lockdown.md`, `docs/architecture_system_architecture.md`, `docs/product_first_user_flows.md`, `docs/operations_reviewer_workflow.md`, `docs/operations_operator_workflow.md`, `docs/operations_roles_permissions.md`, `docs/operations_payment_reputation.md`, `docs/glossary.md`) still carry pre-cutover task statuses, removed admission-backed submission/compile flows, outdated Finance/human-review unavailability banners, or inaccurate permission claims.
- Multiple active docs contain broken relative links or anchors (`../deploy/identity/README.md`, `#atomic-json-to-draft-import-contract`, `#prepare-submit-and-inspect-contributor-work`).

## Bounded change

### Allowed

- Create this standalone Commitrail change record `.commitrail/changes/overhaul-readme-roadmap-and-core-docs.md`.
- Rewrite `docs/roadmap_status.md` into a concise, structured v0.1 capability ledger linking to `.commitrail/` records and canonical specs.
- Overhaul `README.md`, `docs/README.md`, `.commitrail/INDEX.md`, and `CONTRIBUTING.md`.
- Reconcile `mcp_server/README.md`, `cli/README.md`, `deploy/hosted/README.md`, `deploy/hosted/PUBLIC_ACCESS.md`, `external_checkers/README.md`, and `examples/README.md`.
- Reconcile `docs/workstream_reference.md`, `docs/architecture_lifecycle_state_machine.md`, `docs/architecture_lockdown.md`, `docs/architecture_system_architecture.md`, `docs/product_first_user_flows.md`, `docs/spec_review_lifecycle.md`, `docs/operations_reviewer_workflow.md`, `docs/operations_operator_workflow.md`, `docs/operations_roles_permissions.md`, `docs/operations_payment_reputation.md`, `docs/glossary.md`, broken link targets and stale CLI/setup examples in `docs/operations_authorization_service.md`, `docs/engineering/authorization_activation_custody.md`, `docs/spec_authorization_service.md`, and `docs/engineering/local-agent-loop.md`.

### Not allowed

- No production code, schema, migration, CI workflow, or test changes.
- No claiming unreleased v0.2 features, independent protocol interoperability, live-mode Paystack payouts, published CLI binaries, or a built frontend.
- No removing required heading anchors linked by other repository documents or scripts (`docs/roadmap_status.md#pre-submission-and-post-submission-checking`, `README.md#run-workstream-on-your-computer`, `deploy/hosted/README.md` referenced anchors and `deploy/hosted/compose.py`).
- No editing historical archives (`docs/reference_specs/`, closed initiative records, or historical reports).

## Design and decisions

- **Single capability ledger instead of append-only log:** `docs/roadmap_status.md` keeps the canonical Workstream definition, status vocabulary, concise executive snapshot, pre/post-check summary, end-to-end capability scoreboard, Mermaid lifecycle dependency map preserving both `human_review_required=false` and `human_review_required=true` branches, remaining v0.1 release gates, and trace links to `.commitrail/` and canonical specs. Detailed chunk history lives in `.commitrail/`.
- **Strict claim separation:** Every capability explicitly distinguishes `Implemented` (merged code/migrations/tests), `Publicly exposed` (REST API / Go CLI / MCP), and `Deployed / Proven` (hosted AWS proof vs test-mode or pending qualification).
- **Verified ground truth:** All counts and behaviors match merged `origin/main` (`179` backend routes including `11` human-review, `35` `/api/v1/finance/*` + `4` compensation fulfillment, and `8` artifact-operator routes; `18` Alembic migrations; `25` backend CI lanes; `133` CLI commands; `132` flattened MCP tools; `min_length=1, max_length=1` PRE/POST image attachments; both `PROJECT_MANAGER` and `FINANCE_AUTHORITY` on ContributionPolicy lifecycle; actual 8 PostgreSQL task statuses).

## Acceptance criteria

- [x] `docs/roadmap_status.md` is concise, internally consistent, preserves `#pre-submission-and-post-submission-checking`, accurately documents both `human_review_required=false` and `human_review_required=true`, and reflects merged v0.1 reality on `main`.
- [x] `README.md` accurately presents v0.1 built/proven vs remaining/deferred capabilities, preserves `#run-workstream-on-your-computer`, documents CLI/TUI/MCP entry points, and contains no false "not complete" statements for delivered v0.1 surfaces.
- [x] `docs/README.md`, `.commitrail/INDEX.md`, and `CONTRIBUTING.md` have accurate navigation, zero broken links, and reconciled initiative dispositions.
- [x] `mcp_server/README.md`, `cli/README.md`, `deploy/hosted/README.md`, and core architecture/operations docs reflect merged routes, schemas, permissions, and deployment topology.
- [x] All repository doc/wording/link/Commitrail/hosted-config gates pass cleanly with zero broken relative links or anchors across the repository.

## Risk and review routing

- Risk class: L2
- Required reviewers: `documentation`, `product_ops`
- Human review focus: Confirm that `README.md` and `docs/roadmap_status.md` accurately state v0.1 delivered vs remaining release gates without overclaiming hosted/live-mode readiness or omitting any supported policy branch.

## Evidence

| Claim | Command or proof | Result | Remaining uncertainty |
|---|---|---|---|
| Stale wording & contract gates pass | `python3 scripts/check_stale_workstream_wording.py && python3 scripts/check_stale_artifact_contracts.py && python3 scripts/check_stale_authorization_docs.py && python3 scripts/check_stale_review_contracts.py` | Verified on committed candidate | None |
| Markdown links and Commitrail gate pass | `python3 scripts/check_markdown_links.py && python3 scripts/check_commitrail_records.py --base-ref origin/main` | Verified on committed candidate | External URLs checked structurally, not live HTTP |
| Hosted release config and agent-gate unit tests pass | `python3 -m unittest scripts/test_lightweight_agent_gates.py scripts/test_hosted_release_config.py` | Verified on committed candidate | None |
| Codebase ground-truth numbers match `main` | Direct inspection of routes, migrations, CLI commands, MCP tools, and CI lanes at `19115ed4b623` | Verified | Future PRs must keep affected roadmap rows updated per `AGENTS.md` |

## Review findings

Internal `documentation` and `product_ops` reviewers inspected candidate `b7f2c8eb7` and identified valid findings, all batched and resolved in the follow-up candidate:

- **`PO-001` / `DOC-001` (High, resolved):** Removed lower-file contradictions stating human `reject` sets Task status `rejected`; reconciled `docs/operations_reviewer_workflow.md`, `docs/operations_operator_workflow.md`, and `docs/product_first_user_flows.md` to match `backend/app/modules/reviews/decision/service.py` (`submissions.attempt_status='rejected'`, `task_assignments.status='review_rejected'`, `workstream_tasks.status='ready'`).
- **`PO-002` (High, resolved):** Corrected `docs/operations_roles_permissions.md` prose to state `GET /api/v1/projects/{project_id}/contribution-policies` admits both covering `Project Manager` and `Finance Authority` grants (matching `management_reads.py`).
- **`PO-003` / `DOC-003` (High, resolved):** Removed remaining stale `planned / REV-13 / #554 / not mounted` human-review and contribution-recognition statements in `docs/operations_roles_permissions.md`, `docs/architecture_system_architecture.md`, `docs/operations_operator_workflow.md`, `docs/operations_reviewer_workflow.md`, `docs/product_first_user_flows.md`, `docs/architecture_lifecycle_state_machine.md`, `docs/glossary.md`, and `cli/README.md`.
- **`DOC-002` (High, resolved):** Fixed CLI subcommand names in `cli/README.md` (`project guide setup-start` and `project task edit`).
- **`PO-004` / `PO-005` (Medium, resolved):** Documented live human `needs_revision` preparation/expiry (`human_revision.py`), added `review_pending -> ready` on human revision-cap exhaustion, and clarified v2+ PRE failure retains current task state in `docs/roadmap_status.md` Mermaid diagram.
- **`DOC-004` / `DOC-005` / `DOC-006` (Medium, resolved/disposed):** Replaced leftover two-step ZIP preparation phrasing in `docs/architecture_lockdown.md` and `docs/glossary.md`, fixed `local-agent-loop.md` `contribution-policy` JSON and `task submit` CLI examples, and replaced `/requirements/compile` in `docs/operations_authorization_service.md`; broader historical AUTH spec wording (`spec_authorization_service.md` / `authorization_activation_custody.md`) remains intentionally out of scope for this PR.
- **`PO-006` / `DOC-007` / `DOC-008` (Low/Info, resolved):** Aligned `MCP Server (MCP)` status label to `Deployed & Proven`, corrected CLI human-review command count from `12` to `11`, added review command summary row in `cli/README.md`, and fixed minor wording nits.

## Reconciliation

- Current-source reconciliation: Reconciled directly against merged `origin/main` (`19115ed4b623e799439a032e5738bc9914b0e87d`), including human review (`WS-REV-001-HR02`), Finance/Paystack backend, single-request submission + MCP upload auth, unified `publish`, PR #747 (`/api/v1/ready`), PR #748 (runner image discovery & strict checker validation), and PR #749 (132 flattened MCP schemas + `docs/cli_command_reference.md`).
- Next usable boundary: Remaining v0.1 release gates documented in `docs/roadmap_status.md` (Paystack live-mode payout cutover & Finance CLI/MCP exposure, public `joint_lifecycle_release_control` API `#580`, CLI release publication `#562`, runner horizontal scaling, React/Vite/TS frontend, hosted live-AI setup & customer pilot qualification).
- Remaining risks: None beyond normal ongoing documentation hygiene enforced by `AGENTS.md`.
