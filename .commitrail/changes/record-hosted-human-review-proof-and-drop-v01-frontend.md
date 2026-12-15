# record-hosted-human-review-proof-and-drop-v01-frontend — Record hosted AWS human-review drill evidence and scope v0.1 to API, CLI, and MCP

- Initiative: None
- Durable disposition: Complete
- Intended merge outcome: Record the redacted 2026-12-05 hosted AWS `human_review_required=true` drill evidence in `WS-REV-001/OVERVIEW.md`, restore `Deployed & Proven` status for human review across `README.md`, `docs/roadmap_status.md`, `.commitrail/INDEX.md`, and core docs, and remove the web frontend from v0.1 release gates (v0.1 ships with REST API, Go CLI, and MCP Server).

## Intent

1. During PR #751, hosted AWS human-review proof was downgraded because the live 2026-12-05 hosted AWS two-actor drill (run at commit `35813bb549bf` on `https://workstream.flowresearch.tech`) had not been recorded inside `.commitrail/initiatives/WS-REV-001/OVERVIEW.md`. Recording the redacted drill facts in `WS-REV-001/OVERVIEW.md` restores accurate evidence-backed `Deployed & Proven` status across all entry and operational docs.
2. Product ownership explicitly confirmed that v0.1 ships exclusively with **REST API + Go CLI + MCP Server** — removing the web frontend from v0.1 release gates and moving any web UI to post-v0.1 deferred scope.

## Current behavior

On `main` (`a9df59133`):

- `.commitrail/initiatives/WS-REV-001/OVERVIEW.md` lists only local PostgreSQL drills and leaves hosted AWS qualification as the next boundary, causing `README.md`, `docs/roadmap_status.md`, `.commitrail/INDEX.md`, and core docs to understate already-proven hosted human review.
- `README.md`, `docs/roadmap_status.md`, and `docs/architecture_system_architecture.md` still list a React + Vite + TypeScript web frontend as a remaining v0.1 release gate.

## Bounded change

### Allowed

- Create this standalone Commitrail change record `.commitrail/changes/record-hosted-human-review-proof-and-drop-v01-frontend.md`.
- Record the redacted 2026-12-05 hosted AWS two-actor human-review drill (`35813bb549bf`) in `.commitrail/initiatives/WS-REV-001/OVERVIEW.md`.
- Update `README.md`, `docs/roadmap_status.md`, `.commitrail/INDEX.md`, `docs/workstream_reference.md`, `docs/architecture_lockdown.md`, `docs/architecture_system_architecture.md`, `docs/product_first_user_flows.md`, `docs/spec_review_lifecycle.md`, `docs/operations_reviewer_workflow.md`, and `docs/operations_payment_reputation.md` to reflect hosted AWS human-review proof and API/CLI/MCP-only v0.1 scope (frontend deferred post-v0.1).

### Not allowed

- No code, migration, schema, CI workflow, or test changes.
- No personal emails, tokens, credentials, private IPs, or SSH key paths in any committed document.
- No claiming live-mode Paystack payouts, published CLI binaries (`#562`), or hosted live-AI `mode: "assistant"` setup qualification.

## Design and decisions

- **Redacted hosted evidence in the owning initiative:** Store the exact date (`2026-12-05`), deployed commit SHA (`35813bb549bf`), guide version (`terminal-systems-mvp-9`), task/submission/review/final-acceptance/contribution UUIDs, and observed HTTP/PostgreSQL invariants directly in `.commitrail/initiatives/WS-REV-001/OVERVIEW.md`, with zero personal emails, tokens, or infrastructure secrets.
- **Explicit v0.1 client boundary:** State clearly that v0.1 ships with **REST API, Go CLI, and MCP Server**; a web frontend is deferred post-v0.1 and is not a v0.1 release gate.

## Acceptance criteria

- [x] `.commitrail/initiatives/WS-REV-001/OVERVIEW.md` records the redacted 2026-12-05 hosted AWS `human_review_required=true` drill evidence at commit `35813bb549bf`.
- [x] `README.md`, `docs/roadmap_status.md`, `.commitrail/INDEX.md`, and core docs consistently cite `WS-REV-001/OVERVIEW.md` and report human review as `Deployed & Proven` on hosted AWS.
- [x] Web frontend is removed from v0.1 release gates across `README.md`, `docs/roadmap_status.md`, `docs/workstream_reference.md`, and `docs/architecture_system_architecture.md` (moved to post-v0.1 deferred scope).
- [x] All 6 repository doc/wording/link/Commitrail gates and 92 gate/release-config unit tests pass cleanly.

## Risk and review routing

- Risk class: L2
- Required reviewers: `documentation`
- Human review focus: Verify the recorded hosted human-review drill summary contains zero personal/secret data and confirm v0.1 API/CLI/MCP-only client scope.

## Evidence

| Claim | Command or proof | Result | Remaining uncertainty |
|---|---|---|---|
| Hosted AWS `human_review_required=true` two-actor drill passed | 2026-12-05 live drill at commit `35813bb549bf` on `https://workstream.flowresearch.tech` (2 reviews, 1 `FinalAcceptance`, 3 `ContributionRecord`s in PostgreSQL; recorded in `WS-REV-001/OVERVIEW.md`) | Verified | Human `reject` and deadline-expiry paths remain proven by local PostgreSQL/API/CLI/MCP tests rather than that specific 2-round drill |
| Stale wording, contract, link, and Commitrail gates pass | `check_stale_workstream_wording.py`, `check_stale_artifact_contracts.py`, `check_stale_authorization_docs.py`, `check_stale_review_contracts.py`, `check_markdown_links.py`, `check_commitrail_records.py --base-ref origin/main`, and 92 unit tests | Verified on committed candidate | None |

## Review findings

Reconciled against PR #751 CodeRabbit feedback (ensuring every hosted proof claim cites a committed repository record with exact commit SHA).

## Reconciliation

- Current-source reconciliation: Reconciled against `origin/main` (`a9df59133`).
- Next usable boundary: Remaining v0.1 release gates listed in `docs/roadmap_status.md` (Paystack live-mode cutover & Finance CLI/MCP exposure, public `joint_lifecycle_release_control` API `#580`, CLI release publication `#562`, hosted live-AI `mode: "assistant"` setup qualification, multi-node runner scaling, and dead CLI `artifact readiness` cleanup).
- Remaining risks: None.
