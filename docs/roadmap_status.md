# Workstream v0.1 Roadmap And Capability Status

This is the canonical capability ledger for Workstream v0.1 on `main`. It
distinguishes what is **implemented** (merged code, migrations, and tests),
what is **publicly exposed** (REST API, Go CLI, MCP), what is **deployed and
proven** on hosted infrastructure, and what **remains** before broad v0.1
release. It tracks capability milestones and evidence, not calendar promises.

Implementation claims require merged code, migrations, tests, and review
evidence. A plan or open pull request is not implemented behavior; GitHub open
pull requests are the transient view of active work.

## Product Goal

Workstream is governed contribution infrastructure for coordinating, verifying,
and recording work performed by humans, AI agents, or both. Version 0.1 delivers
the complete governed work lifecycle:

`Project Guide -> Locked Policies -> Task Creation & Claim -> Pre-Submission Checks -> Immutable Submission -> Post-Submission Checks -> Policy-Governed Review or Automatic Acceptance -> Revision -> FinalAcceptance & ContributionRecord -> Conditional Compensation Awards & Fulfillment`

Applications, finance systems, and future reputation projections consume
Workstream's immutable `ContributionRecord` facts without controlling lifecycle
truth. A standalone versioned protocol specification and independent
conformance suite remain future formalization work (see
[Protocol And Implementation](protocol-and-implementation.md)).

## Status Vocabulary

| Label | Meaning |
|---|---|
| **Deployed & Proven** | Merged on `main`, exposed on public APIs, deployed on hosted AWS via digest-pinned GHCR images, and exercised end-to-end against real PostgreSQL, S3, Celery, and Smol microVM infrastructure. |
| **Implemented & Exposed** | Merged on `main` with migrations, tests, and public API routes (and CLI/MCP where noted); hosted production qualification or live-mode cutover remains pending. |
| **Implemented (Test Mode / Partial Exposure)** | Merged on `main` with backend APIs and tests, but restricted to test mode or missing client/CLI/MCP exposure. |
| **Remaining v0.1 Gate** | Required before broad external v0.1 release. |
| **Deferred (Post-v0.1)** | Explicitly out of scope for v0.1 (for example, runtime reputation projection, marketplace, external source adapters, or blockchain settlement). |

## Executive Snapshot

Workstream v0.1 is **feature-complete and live in alpha testing on hosted AWS**
across its core backend, isolated checker runtime, Finance module, Go CLI, and
MCP Server (`181` FastAPI routes across `18` squashed v0.1 Alembic migrations,
validated by `25` Backend CI lanes, accompanied by `164` Go CLI commands and
`164` client-safe flattened MCP tools across `17` modules).

- **Both locked review-policy branches are implemented and proven live on hosted AWS:**
  - **`human_review_required=false`:** Passing required POST checks invokes the
    shared authorized `FinalAcceptance` operation, creating the immutable
    submitter `ContributionRecord` and applicable `CompensationAward` rows
    atomically without fabricating a `Review` or reviewer contribution (proven
    in hosted AWS drills).
  - **`human_review_required=true` (default):** Passing required POST checks
    admits the submission into the human review queue for leased packet
    inspection, `accept` / `needs_revision` / `reject` decisions, blocking
    findings, contributor resubmission with `finding_responses`, reviewer
    `completed_review` contributions, and shared `FinalAcceptance` on `accept`
    (proven in the `2026-12-05` hosted AWS two-actor drill at commit
    `35813bb549bf` recorded in
    [WS-REV-001/OVERVIEW.md](../.commitrail/initiatives/WS-REV-001/OVERVIEW.md),
    plus full local PostgreSQL tests covering `reject -> ready` and deadline
    expiry).
- **Single-request submission & MCP upload authorizations:** Raw-ZIP submission
  via API/CLI and 500 MiB single-use Workstream upload authorizations
  (`POST /api/v1/tasks/{task_id}/submission-upload-authorizations` returning a
  Workstream upload token and `/api/v1/tasks/{task_id}/submissions` endpoint;
  clients stream ZIP bytes to Workstream, which owns S3/MinIO storage) replace
  the removed two-step admission-backed preparation flow.
- **External checker execution:** A self-hosted Smol microVM runner executes
  pinned container images for Workstream default PRE intake plus project-owned
  PRE and POST images, with runner image discovery, fail-closed cache and
  `requirement_id` validation, and Operator recovery for terminal failures and
  uncertain deliveries.
- **Finance & Paystack fulfillment:** `35` mounted `/api/v1/finance/*` routes,
  `4` `/api/v1/compensation/awards/*` fulfillment routes, optional
  `compose.finance.yml` background worker overlay, and all `30` user-facing
  Finance commands/tools (`workstream finance ...` in Go CLI and
  `workstream_finance_*` in MCP) are deployed on hosted AWS (`9` internal
  service/webhook routes remain excluded from user clients). Paystack currently
  operates in `test` mode until live-money payout cutover is enabled.
- **Hosted release discipline:** Deployments roll out digest-pinned (`@sha256:`)
  GHCR release images built from `main` by `.github/workflows/deploy-hosted.yml`
  using `deploy/hosted/rollout.py` and `deploy/hosted/compose.py`.
- **v0.1 client surfaces:** Version 0.1 ships with **REST API, Go CLI, and MCP
  Server**. A web frontend is explicitly deferred beyond v0.1.
- **Operational launch steps remaining for broad external v0.1 rollout:**
  No v0.1 product feature gaps remain. Only operational release switches remain:
  independent approval of the `cli-v0.1.2` GitHub Releases binary publication
  (`#562`), enabling Paystack `live` mode when real-money payouts are ready, and
  optional sustained load benchmarking under customer guides.

## Pre-Submission And Post-Submission Checking

Workstream strictly separates **pre-submission intake checks (PRE)** from
**post-submission work evaluation (POST)**:

| Dimension | Pre-Submission Checks (PRE) | Post-Submission Evaluation (POST) |
|---|---|---|
| **When it runs** | Before a `Submission` is created, during `POST /api/v1/tasks/{task_id}/submissions` (including ZIP uploads authenticated with a single-use token from `POST /api/v1/tasks/{task_id}/submission-upload-authorizations`; the authorization call itself issues only the upload token and path without running PRE). | Asynchronously on a durable Celery worker (the submission-evaluation service) after an immutable `Submission` is committed. |
| **Default vs project images** | Workstream's pinned default PRE intake runs first (ZIP safety, size bounds, structure), followed by **exactly one** (`min=1, max=1`) human-selected registered project PRE image. | **Exactly one** (`min=1, max=1`) human-selected registered project POST image, executing against the locked guide, task, and verified submission artifact. |
| **Failure outcome** | Returns actionable intake feedback; **no `Submission` is created**. Contributor fixes the package and retries on the same assignment. | Checker verdicts supply evidence for policy-governed routing—never checker-owned acceptance. Failed required checks move the task to `needs_revision` (or exhaust revisions and return the task to `ready`). Infrastructure failures leave the submission recoverable via Operator retry. |
| **Model-based judges** | PRE model selectors remain unsupported. | Supported through registered POST images using the trusted model proxy with per-project budgets, pinned callback authority, and replay-safe accounting. |
| **Validation gates** | Project image registration verifies immutable digests via `GET /api/v1/operations/external-checker-registry/runner-images`; guide proposal approval enforces fail-closed runner-cache presence and strict `requirement_id` matching. | Same digest-pinned runner-cache and `requirement_id` closure; Operator APIs expose bounded discovery/retry for terminal `infrastructure_failed` runs and reconciliation for finalized `UNKNOWN` deliveries. |

Guide setup uses a single consolidated route
(`POST /api/v1/projects/{project_id}/guides/{guide_id}/setup` with
`mode: "assistant" | "manager_authored"`). Setup inference reads only assigned
guide documents, task examples, and explicit manager feedback—never registry
metadata or prior image selections. An authorized human independently selects
registered PRE and POST images and approves each policy phase.

## End-To-End Capability Scoreboard

| Capability Area | Status | Surface / Implementation | Hosted Proof & Remaining Gap |
|---|---|---|---|
| **Identity & Authorization (`AUTH`)** | **Deployed & Proven** | External Flow Identity OIDC verification (no Workstream-owned passwords/sessions), actor profiles, issuer-owned email observation, independent `submitter` / `reviewer` project grants, scoped system roles (`project_manager`, `finance_authority`, `operator`, `access_administrator`, `audit_authority`), and immutable authorization decisions. | Proven on hosted AWS with live Flow Identity and CLI/MCP/API clients. No remaining core auth blocker for v0.1. |
| **Projects, Guides & Setup (`POL`)** | **Deployed & Proven** | Project CRUD, direct guide-document upload authorizations, consolidated `/setup` (`assistant` / `manager_authored`), separate human PRE & POST image selection (`min=1, max=1`), policy locking, activation readiness checks, and strict runner-cache / `requirement_id` gates. | Both `manager_authored` and live-AI `mode: "assistant"` guide setup proven live on hosted AWS: `2026-12-15` drill (`live-ai-assistant-drill-4`, compilation `01a27a80-d7e8-71ef-bb8f-32b1eab69675`) executed 4 metered OpenRouter `openai/gpt-5.6-luna` calls via `workstream-model-proxy-1` (`$0.0135` settled across 4 `model_usage_effects`), persisted `draft_ready` PRE/POST specs, and completed `approve-pre` -> derived `post_submit_policy` -> `approve-post`. |
| **Tasks, Claim, Skip & Publish (`TASK`)** | **Deployed & Proven** | Single and inline JSON bulk task draft creation, unified `publish` (for tasks and import batches), immediate `claim` (`ready -> in_progress`), voluntary contributor `skip` (`in_progress -> ready`), locked policy snapshot per assignment, and `assignment_id`-scoped status/feedback reads. | Proven live on hosted AWS across API, CLI, and MCP. Contributor claim timeout/expiry remains deferred unless prioritized. |
| **Artifact Storage & Custody (`ART`)** | **Deployed & Proven** | Provider-neutral `ArtifactStore` (AWS S3 hosted, MinIO local/CI), bounded ephemeral `ArtifactScratchManager`, immutable SHA-256 receipts, `8` Operator artifact diagnostic/retry routes, and age-eligible S3 source cleanup Celery worker. | Proven on hosted AWS S3 (versioned custody, accepted-version retention, rejected-version cleanup, lost-ack recovery). Retired `operations artifact readiness` CLI subcommand removed. |
| **Single-Request Submission & PRE (`SUBMIT`)** | **Deployed & Proven** | Raw-ZIP `POST /api/v1/tasks/{task_id}/submissions` (API/CLI) and 500 MiB single-use Workstream upload authorizations (`POST .../submission-upload-authorizations` issuing an upload token for `POST .../submissions`, with Workstream owning storage), one-session default + project PRE, atomic intake acceptance (`202`), and durable T5 finalization. | Proven live on hosted AWS with PRE rejection, same-assignment correction, and exact replay. Cold capacity/latency stress qualification remains pending. |
| **External Checker Runtime (`EXEC`)** | **Deployed & Proven** | Rust `external_checkers/` service with self-hosted Smol microVM engine, pinned rootfs/OCI image cache, runner image discovery endpoint, multi-node mTLS placement for `1..8` nodes (`WORKSTREAM_EXTERNAL_RUNNER_ENDPOINTS`), trusted OpenRouter model proxy, and Operator retry / uncertain-delivery reconciliation APIs. | Proven live on hosted AWS on `2026-12-15` with a **3-node KVM `m7i.large` SmolVM runner pool** (`healthy_runners: 3`, 4 cached images, balanced rendezvous placement across all 3 nodes) and live 1-node outage failover (`healthy_runners: 3 -> 2 -> 3` with automatic rerouting from `runner-3` to `runner-2`), plus prior 12s outage Celery retry recovery, concurrency lock (`409`), backpressure (`503`), and live OpenRouter POST proxy run. |
| **Automatic Acceptance (`human_review_required=false`)** | **Deployed & Proven** | Passing required POST checks triggers the shared authorized `FinalAcceptance` operation, creating the submitter `ContributionRecord` and applicable `CompensationAward` rows atomically with zero fabricated `Review`. | Proven live on hosted AWS end-to-end with PostgreSQL ground-truth verification and exact replay safety. Public system-Operator `joint_lifecycle_release_control` API, CLI, and MCP (`#580`) deployed and verified live on hosted AWS (`18a4b5272219`). |
| **Human Review & Revision (`REV`)** | **Deployed & Proven** | `13` review & operator review-lifecycle REST routes (`11` human-review + `2` `#580` release-control), `13` CLI review/review-lifecycle commands, `10` MCP tools, bounded packet inspection, self-review block, `accept` / `needs_revision` / `reject` decisions, blocking findings, inherited-finding validation, `finding_responses` resubmission, reviewer `completed_review` contributions, `reject -> ready` re-claim, and periodic revision-deadline expiry. | Proven live on hosted AWS in the `2026-12-05` two-actor drill (`35813bb549bf`, recorded in [WS-REV-001/OVERVIEW.md](../.commitrail/initiatives/WS-REV-001/OVERVIEW.md)): `needs_revision` -> v2 resubmit -> inherited-finding `422` guard -> `accept` -> `2` reviews, `1` `FinalAcceptance`, `3` `ContributionRecord`s in PostgreSQL; `#580` Operator lifecycle API/CLI/MCP verified live on hosted AWS (`18a4b5272219`). `reject -> ready` and deadline expiry are verified in local PostgreSQL/API/CLI/MCP tests. |
| **Contribution Records & Exports (`CON`)** | **Deployed & Proven** | Immutable submitter (`accepted_submission`) and reviewer (`completed_review`) `ContributionRecord` rows, frozen `CompensationAward` generation, bounded cursor-paginated JSON/CSV exports, and Audit Authority task-audit reads. | Proven live on hosted AWS across REST API, CLI, and MCP. |
| **Finance & Paystack Fulfillment (`FIN`)** | **Deployed & Proven** (Paystack `test` mode) | `35` mounted `/api/v1/finance/*` routes, `4` `/api/v1/compensation/awards/*` routes, optional `compose.finance.yml` background worker, `30` Go CLI commands (`workstream finance ...`), and `30` flattened MCP tools (`workstream_finance_*`). | Backend routes and all `30` `workstream_finance_*` MCP tools are live on hosted AWS (`e0ee8800c`, `workstream-mcp-1`) with Paystack in `test` mode; read-only `workstream finance me` CLI verified live against AWS (`9` internal/webhook routes excluded). Switching Paystack from `test` to `live` mode is a deployment configuration cutover when ready for real payouts. |
| **Notifications (Resend Email)** | **Implemented & Exposed** | Optional branded HTML + plaintext Resend emails for project/admin role grants, reviewer grants, and `needs_revision` / rejection feedback (`assignment_id`-only privacy) via `compose.submission-feedback-email.yml`. | Verified in automated tests and hosted configuration; requires production domain/key configuration per deployment. |
| **Go CLI & Terminal Workbench (`CLI`)** | **Implemented & Exposed** | `164` commands documented in [CLI Command Reference](cli_command_reference.md), including `login --device --store file`, offline session refresh, full contributor/manager/reviewer/operator/finance flows (including `operations review lifecycle status` / `transition` and `workstream finance ...`), and opt-in interactive `workstream tui`. | Verified against live hosted API (`e0ee8800c`, including read-only `workstream finance me` smoke). Public GitHub Releases binary publication (`cli-v0.1.2`, `#562`) awaiting independent approval. |
| **MCP Server (`MCP`)** | **Deployed & Proven** | `164` tools across `17` modules with client-safe flattened `inputSchema` (zero top-level `oneOf`/`allOf`/`if`/`then`/`else`/`not` combinators), enriched non-echoing validation errors, 500 MiB upload authorizations, `10` review/review-lifecycle tools, and `30` Finance tools. | All `164` tools (`134` core/review/lifecycle + `30` `workstream_finance_*`) deployed and verified live on hosted AWS via `@sha256:` GHCR image (`e0ee8800c`, `workstream-mcp-1`). |
| **Hosted Deployment & Observability (`OPS`)** | **Deployed & Proven** | Digest-pinned GHCR images (`backend`, `mcp`), unified backend release image, `4` purpose-named Celery workers, `GET /api/v1/health` + `GET /api/v1/ready`, `deploy/hosted/rollout.py` + `compose.py`, Caddy TLS ingress, and `systemd` runner coupling. | Live on hosted AWS. Automated multi-node runner scaling and full disaster-recovery rehearsal remain operational improvements. |

## Current Product Lifecycle Dependency Map

Both locked `ReviewPolicy` branches share the same intake, immutable
`Submission`, POST evaluation, `FinalAcceptance`, and `ContributionRecord`
owners. Neither branch fabricates a `Review` when human review is disabled, and
neither bypasses authorization or locked policy lineage.

```mermaid
flowchart LR
    Guide["Approved Guide & Locked Policies"] --> Task["Published Task (ready)"]
    Task -->|"claim"| Work["Active Assignment (in_progress)"]
    Work -->|"skip (voluntary)"| Task
    Work -->|"ZIP upload / MCP auth + PRE"| Pre{"PRE Checks Pass?"}
    Pre -->|"No: intake feedback (stays in current state)"| PreRetry["Contributor Fixes ZIP & Retries"]
    PreRetry -.->|"v1 (in_progress) or v2+ (needs_revision)"| Pre
    Pre -->|"Yes: commit immutable Submission"| Post["Durable POST Evaluation (evaluation_pending)"]
    Post -->|"Infra failure"| OpsRetry["Operator Retry / Reconciliation"]
    OpsRetry --> Post
    Post -->|"Required check failed (revisions left)"| NeedsRev["needs_revision"]
    Post -->|"Required check failed (revisions exhausted)"| Task
    Post -->|"Required checks pass"| Branch{"Locked ReviewPolicy"}

    Branch -->|"human_review_required = false"| AutoAccept["Shared FinalAcceptance (no Review row)"]
    Branch -->|"human_review_required = true (default)"| Queue["Human Review Queue (review_pending)"]

    Queue -->|"claim lease + inspect packet"| Decision{"Human Review Decision"}
    Decision -->|"needs_revision (revisions left) + reviewer ContributionRecord"| NeedsRev
    Decision -->|"needs_revision (cap exhausted) or reject + reviewer ContributionRecord"| Task
    Decision -->|"accept + reviewer ContributionRecord"| HumanAccept["Shared FinalAcceptance"]

    NeedsRev -->|"v2+ resubmit (+ finding_responses)"| Pre
    NeedsRev -->|"revision deadline expired"| Task

    AutoAccept --> SubCon["Submitter ContributionRecord + Frozen CompensationAward"]
    HumanAccept --> SubCon
    SubCon -->|"if awardable"| Finance["Finance / Paystack Fulfillment (test mode)"]
```

## Operational Launch Steps (Post-Alpha Cutover)

All v0.1 product surfaces (REST API, durable Celery workers, Smol microVM
checker runtime, Finance, Go CLI, and MCP Server) are built and live in alpha
testing on hosted AWS. Only operational cutover steps remain before broad
external rollout:

| Step | What Is Needed | Tracking / Reference |
|---|---|---|
| **CLI GitHub Release approval** | Complete independent human release approval on the `cli-release` environment to publish the four-platform `cli-v0.1.2` binaries on GitHub Releases. | GitHub `#562`, `docs/engineering/cli-release.md` |
| **Paystack `live` mode cutover** | Switch Paystack configuration from `test` mode to `live` mode and verify one live payout + webhook reconciliation when real-money disbursement is enabled. | `docs/operations_payment_reputation.md`, `deploy/hosted/compose.finance.yml` |
| **Sustained load qualification (optional)** | Run sustained cold-capacity load benchmarks under real customer guides (3-node KVM runner scaling/failover and live OpenRouter `mode: "assistant"` guide setup are already proven on hosted AWS). | `docs/operations_checker_models.md`, `deploy/hosted/README.md` |

### Explicitly Deferred Beyond v0.1

- Web frontend UI (v0.1 ships with **REST API, Go CLI, and MCP Server**; React + Vite + TypeScript web UI is deferred post-v0.1).

- Standalone versioned protocol specification and independent conformance suite.
- Runtime reputation projection / scoring engine (v0.1 emits immutable contribution facts as inputs only).
- External source adapters (GitHub/Linear/Jira sync), external task-routing marketplaces, and agent workspace hosting.
- Contributor claim timeout/expiry policies (voluntary `skip` is implemented; automatic claim expiry remains deferred).
- Blockchain settlement or non-Paystack payout rails.

## Trace References

Detailed chunk histories, architectural proofs, and historical drill logs live
outside this ledger so this document stays concise and accurate:

- **Durable initiative navigation:** [Commitrail Engineering Index](../.commitrail/INDEX.md)
- **Key specifications:**
  - [Workstream Technical Reference](workstream_reference.md)
  - [Architecture Lockdown](architecture_lockdown.md) & [Lifecycle State Machine](architecture_lifecycle_state_machine.md)
  - [Single-Request Submission Execution](spec_submission_execution.md) & [MCP Submission Upload](spec_mcp_submission_upload.md)
  - [Review Lifecycle Specification](spec_review_lifecycle.md)
  - [Authorization Service Specification](spec_authorization_service.md)
  - [Contribution & Compensation Specification](spec_contribution_compensation.md)
- **Operational guides & references:**
  - [CLI Command Reference](cli_command_reference.md) (`164` commands) & [CLI Guide](../cli/README.md)
  - [MCP Server Guide](../mcp_server/README.md) (`164` flattened tools)
  - [Hosted Deployment Runbook](../deploy/hosted/README.md) & [Operations Runbook](../deploy/hosted/OPERATIONS_RUNBOOK.md)
  - [External Checkers Guide](../external_checkers/README.md) & [Checker Setup Guide](operations_checker_setup_guide.md)
- **Historical archives:** [Historical Planning Index](historical_planning.md) and `.commitrail/initiatives/`
