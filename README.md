# Workstream

Workstream is a shared protocol for governed work and the software that
enforces it for humans, AI agents, or both. It turns project-defined tasks,
immutable submissions, policy-governed checks, and policy-governed acceptance
into trusted `ContributionRecord` facts.

A project sets the rules for its work. A contributor claims a task and submits
the result. Workstream checks the result against the project's locked rules.
When the work is accepted, Workstream creates a permanent `ContributionRecord`
establishing who completed what, under which locked rules, using which exact
artifact, and with what verified outcome. Applications, finance workflows, and
future reputation projections can consume those facts without controlling
Workstream lifecycle truth.

Workstream is two things:

- **A shared protocol.** The rules governing valid tasks, immutable
  submissions, checking, review, revision, and contribution records.
- **The software that applies those rules.** This repository contains the
  backend API, durable workers, external checker runtime, Go CLI, and MCP
  server implementing those rules.

A standalone versioned specification and independent conformance suite remain
future formalization work; do not treat v0.1 software as independent protocol
interoperability. See [Protocol And Implementation](docs/protocol-and-implementation.md).

## How Workstream works

Each piece of work goes through these steps:

1. **A project sets its rules.** A project manager uploads a project guide and
   runs guide setup (`assistant` or `manager_authored`). Authorized humans
   select registered pre-submission and post-submission checker images and
   approve each policy phase. Approved policies are locked so later edits do
   not alter work already in progress.
2. **A contributor claims a task.** An authorized Submitter claims a `ready`
   task, moving it directly to `in_progress` under the project's locked rules
   (or voluntarily skips it back to `ready` before submission).
3. **The contributor prepares one ZIP package.** Humans and AI agents work in
   their own tools and bundle the deliverable into a ZIP archive.
4. **Pre-submission checks (PRE) run before a Submission is created.**
   Workstream's default PRE intake and the project's selected PRE image verify
   package structure and basic rules. If PRE fails, the contributor receives
   actionable feedback and **no `Submission` is created**.
5. **Workstream commits an immutable `Submission`.** Once PRE passes, the
   submission artifact and lineage are stored permanently in object storage
   (`ArtifactStore`, backed by AWS S3 in hosted deployments and MinIO locally).
6. **Post-submission checks (POST) run asynchronously.** Durable Celery workers
   dispatch the project's selected POST image to the isolated Smol microVM
   checker runner to evaluate the work against locked project requirements.
7. **Policy-governed review or automatic acceptance decides the outcome:**
   - **Human review required (`human_review_required=true`, default):** Passing
     required POST checks admits the submission to the human review queue. An
     independent Reviewer claims a lease, inspects the bounded review packet,
     and records `accept`, `needs_revision`, or `reject`.
   - **Automatic acceptance (`human_review_required=false`):** Passing required
     POST checks invokes the same shared authorized `FinalAcceptance` operation
     used by human `accept`, without fabricating a `Review` or reviewer
     contribution.
   - **Failed required POST checks:** Route the task to `needs_revision` while
     revisions remain, or close the assignment and return the task to `ready`
     when revisions are exhausted. Infrastructure failures remain distinct and
     recoverable via Operator retry.
8. **Revision when requested.** On `needs_revision`, the contributor submits a
   corrected v2+ ZIP on the same assignment (with `finding_responses` for
   blocking human review findings) within the locked revision limit and
   deadline.
9. **Permanent records and conditional awards.** Every valid human review
   writes an immutable reviewer `ContributionRecord` (`completed_review`).
   `FinalAcceptance` atomically commits the submitter `ContributionRecord`
   (`accepted_submission`) and any frozen `CompensationAward` rows defined by
   the locked `ContributionPolicy`.

Workstream preserves full history—it never overwrites submissions, findings,
reviews, or contribution records.

### Key terms

| Term | Meaning |
|---|---|
| Project guide | The source document describing a project's deliverables and standards. |
| Policy | A versioned, locked set of rules approved from a project guide (PRE checks, POST checks, review, revision, and contribution rules). |
| Task | One unit of work claimed and completed by a contributor. |
| Submission | An immutable work package committed after passing pre-submission checks. |
| Pre-submission check (PRE) | Package intake check run before a `Submission` is created. |
| Post-submission check (POST) | Asynchronous work evaluation run on a committed `Submission`. |
| Review | An authorized human decision: `accept`, `needs_revision`, or `reject`. |
| `FinalAcceptance` | The single authorized acceptance record (from human `accept` or `human_review_required=false` policy) that atomically writes the submitter `ContributionRecord` and frozen `CompensationAward` rows. |
| `ContributionRecord` | A permanent record of accepted work or a valid human review. Cannot be forged or edited directly. |

See the [Glossary](docs/glossary.md) for all Workstream terms.

### What Workstream does not do

- **It does not perform the task.** Humans and AI agents use their own tools;
  Workstream governs rules, checks, review, and evidence.
- **It does not own user login or passwords.** An external identity provider
  verifies who a caller is (Flow Identity for v0.1); Workstream governs all
  product roles, project grants, and authorization decisions.
- **It is not tied to one application.** Any organization, product, or agent
  workflow can run on the same lifecycle and consume `ContributionRecord` facts.

## Current v0.1 status

Workstream is developing its unreleased **v0.1**. Core backend, execution, CLI,
and MCP capabilities are merged on `main` (`181` FastAPI routes, `18` squashed
Alembic migrations, `164` Go CLI commands, `164` MCP tools).

**Built and proven end-to-end on hosted AWS:**

- External Flow Identity OIDC verification, actor profiles, independent
  `submitter`/`reviewer` project grants, and scoped system roles.
- Project creation, guide upload authorizations, consolidated `/setup`
  (`manager_authored` AND live-AI `assistant` — proven `2026-12-15` on hosted
  AWS with 4 metered OpenRouter `openai/gpt-5.6-luna` calls via
  `workstream-model-proxy-1`), separate human PRE/POST image selection
  (`min=1, max=1`), policy locking, and runner-cache/`requirement_id`
  validation.
- Single and JSON bulk task creation, unified `publish`, immediate `claim`
  (`ready -> in_progress`), voluntary `skip`, and `assignment_id`-scoped status
  reads.
- Single-request raw-ZIP submission (API/CLI) and 500 MiB single-use Workstream
  upload authorizations (`POST /api/v1/tasks/{task_id}/submission-upload-authorizations`
  returning an upload token for `POST /api/v1/tasks/{task_id}/submissions`, with
  Workstream owning storage), 3-node KVM Smol microVM PRE/POST runner pool
  (balanced rendezvous placement + live 1-node outage failover proven
  `2026-12-15` on hosted AWS), OpenRouter model proxy POST evaluation, and
  Operator failure retry / uncertain-delivery reconciliation.
- **Both `ReviewPolicy` branches live and proven on hosted AWS:**
  `human_review_required=false` automatic acceptance AND
  `human_review_required=true` full human review (queue leasing, packet
  inspection, self-review block, `accept` / `needs_revision` / `reject`,
  blocking findings, inherited-finding checks, v2 resubmission with
  `finding_responses`, reviewer `completed_review` contributions, and
  `reject -> ready` re-claim). The `2026-12-05` two-actor hosted AWS drill at
  commit `35813bb549bf` (recorded in
  [WS-REV-001/OVERVIEW.md](.commitrail/initiatives/WS-REV-001/OVERVIEW.md))
  proved `needs_revision -> v2 resubmit -> inherited-finding 422 -> accept`
  (`2` reviews, `1` `FinalAcceptance`, `3` `ContributionRecord`s in PostgreSQL),
  while `reject -> ready` and deadline expiry are verified in local
  PostgreSQL/API/CLI/MCP tests.
- Atomic `FinalAcceptance`, immutable `ContributionRecord` facts, frozen
  `CompensationAward` rows, cursor-paginated JSON/CSV exports, and Audit
  Authority reads.
- Digest-pinned (`@sha256:`) GHCR hosted release deployment for `backend` and
  `mcp` services.

**Merged in backend, CLI, and MCP (Paystack test mode):**

- Finance & Paystack fulfillment (`35` `/api/v1/finance/*` routes, `4`
  `/api/v1/compensation/awards/*` routes, `compose.finance.yml` background
  worker overlay, plus all `30` user-facing Finance CLI commands under
  `workstream finance ...` and `30` flattened `workstream_finance_*` MCP tools)
  — currently qualified in Paystack `test` mode; live-mode payout cutover
  remains open.
- Optional Resend email notifications for role grants and revision/rejection
  feedback.

**Remaining before broad v0.1 release (v0.1 ships with REST API, Go CLI, and
MCP Server; web frontend is deferred beyond v0.1):**

- Live-mode Paystack payout qualification (Paystack stays in `test` mode until
  live payout cutover is approved).
- Independent human approval and public GitHub Releases binary publication for
  the Go CLI (`#562`).
- Sustained cold-capacity / load benchmarks under real customer guides.

See [v0.1 Roadmap And Capability Status](docs/roadmap_status.md) for the
complete capability scoreboard and release gates.

## Run Workstream on your computer

This quick start uses Docker. For native Linux setup, environment variables,
and troubleshooting, read [Developer Setup](docs/engineering/developer-setup.md).

You need Git, Docker Engine, and Docker Compose v2.

1. Copy the example configuration file and restrict permissions:

   ```bash
   cp .env.example .env
   chmod 600 .env
   ```

   (On Windows PowerShell, restrict `.env` to your user account before adding
   secrets.)

2. In `.env`, set a unique `COMPOSE_PROJECT_NAME`, choose unused host ports,
   and replace every `change-me` placeholder with your own secrets (see
   [local pilot runbook](docs/engineering/local-pilot.md)).

3. Build and start the core backend stack (API, Celery worker, beat scheduler,
   PostgreSQL, Redis, and MinIO):

   ```bash
   docker compose --profile backend up --build --wait
   ```

   Optional Compose profiles (`submission-intake`, `model-proxy`, `finance`)
   can be layered when exercising those local services.

4. Verify liveness and readiness (replace `<WORKSTREAM_API_HOST_PORT>` with the
   port from `.env`):

   ```bash
   curl --fail http://127.0.0.1:<WORKSTREAM_API_HOST_PORT>/api/v1/health
   curl --fail http://127.0.0.1:<WORKSTREAM_API_HOST_PORT>/api/v1/ready
   ```

   `/api/v1/health` returns `{"status":"ok"}`.

5. Stop the local stack:

   ```bash
   docker compose --profile backend down
   ```

## CLI and MCP clients

- **Go CLI (`cli/`):** `164` commands covering project setup, tasks, ZIP
  submissions, human review, contribution exports, audit reads, operator
  diagnostics, and an opt-in interactive terminal workbench (`workstream tui`).
  Supports `WORKSTREAM_TOKEN`, browser login (`workstream login`), and headless
  device login with persistent refresh tokens (`workstream login --device --store file`).
  - See [CLI Guide](cli/README.md) (including
    [installation instructions](cli/README.md#install-a-released-binary) and the
    [contributor guide](cli/README.md#submit-and-inspect-contributor-work)) and
    the full [CLI Command Reference](docs/cli_command_reference.md).
  - Prebuilt binaries are built for Linux x86-64, Windows x86-64, Intel Mac,
    and Apple Silicon via GitHub Releases (public distribution requires
    independent release approval; see `#562`).
- **MCP Server (`mcp_server/`):** Authenticated Model Context Protocol adapter
  exposing `164` tools across 17 modules with client-safe flattened input
  schemas, enriched validation errors, 500 MiB single-use Workstream upload
  authorizations for ZIP submissions, and full human-review tool coverage.
  - See [MCP Server Guide](mcp_server/README.md).

## Repository layout

| Folder | Contents |
|---|---|
| `backend/` | Workstream API (FastAPI, SQLAlchemy 2.x async, Alembic, Pydantic) and Celery workers. |
| `cli/` | Go command-line client and interactive `workstream tui`. |
| `mcp_server/` | Authenticated MCP adapter (`164` tools) for AI agent clients. |
| `external_checkers/` | Rust checker runner service (Smol microVM engine) and checker SDK. |
| `contracts/` | Shared JSON/API data contracts. |
| `packages/` | Shared typed `ExternalServiceAdapter` contracts used by backend and MCP. |
| `docs/` | Product, architecture, specifications, operations runbooks, and CLI command reference. |
| `docker/` | Container builds for development and digest-pinned releases. |
| `deploy/` | Hosted AWS deployment orchestration, Compose overlays, and Caddy ingress (Flow Identity lives in `Flow-Research/flow-identity`). |
| `examples/` | Sample project guides, submissions, and project-owned checker images. |
| `scripts/` | Repository verification, stale-wording, link, and Commitrail gates. |
| `.ci/` and `.github/` | Reviewer matrix, validation inventories, and GitHub Actions CI/release workflows. |
| `.agents/` and `.codex/` | Shared repository skills and canonical internal reviewer definitions. |
| `.commitrail/` | Durable engineering change records and initiative index. |

## Learn more & contribute

| Topic | Document |
|---|---|
| Current v0.1 capability status & release gates | [v0.1 Roadmap And Capability Status](docs/roadmap_status.md) |
| Product vision & principles | [Product Brief](docs/product_brief.md), [Product Principles](docs/product_principles.md) |
| Lifecycle & technical deep dive | [Workstream Technical Reference](docs/workstream_reference.md), [Architecture Lockdown](docs/architecture_lockdown.md) |
| Project setup & checker authoring | [Project Operating Manual](docs/operations_project_operating_manual.md), [Checker Setup Guide](docs/operations_checker_setup_guide.md), [Checker Model Operations](docs/operations_checker_models.md) |
| CLI & MCP usage | [CLI Command Reference](docs/cli_command_reference.md), [CLI Guide](cli/README.md), [MCP Server Guide](mcp_server/README.md) |
| Local dev & hosted deployment | [Developer Setup](docs/engineering/developer-setup.md), [Hosted Deployment Runbook](deploy/hosted/README.md) |
| Terms & complete doc index | [Glossary](docs/glossary.md), [Documentation Index](docs/README.md) |

To contribute, read [CONTRIBUTING.md](CONTRIBUTING.md). Every change follows:

```text
Intent -> Plan -> Bounded Change -> Tests -> Review -> Pull Request -> Human Merge
```

## License

Workstream is licensed under the
[GNU Affero General Public License v3.0 only](LICENSE) (`AGPL-3.0-only`).

If you modify Workstream and let users interact with your modified version over
a network, AGPLv3 requires offering those users the corresponding source code
under the license terms. Third-party packages and included material remain under
their own licenses. See [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
