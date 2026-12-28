# Workstream

Workstream is governed contribution infrastructure for coordinating, verifying,
and recording work performed by humans, AI agents, or both. It transforms
project-defined tasks, immutable submissions, deterministic checks, and
authorized review into trusted `ContributionRecord` facts that applications,
organizations, and economic systems can consume.

A project sets the rules for its work. A contributor claims a task and submits
the result. Workstream checks the result against the project's locked rules.
When work is accepted, Workstream writes a permanent `ContributionRecord`
establishing who completed what, under which locked rules, using which exact
artifact, and with what verified outcome. Finance workflows, applications, and
future reputation projections consume those facts without controlling
Workstream lifecycle truth.

Projects differ in how work is checked and accepted. Once work is submitted, a
project can use model-based checks alongside deterministic ones. Its review
policy decides whether a person must review the work or whether passing the
required checks is enough.

This repository contains the backend API, durable workers, isolated checker
runtime, Finance fulfillment module, Go CLI, and MCP server.

## How Workstream works

Each piece of work flows through one governed lifecycle:

1. **A project sets its rules.** A project manager uploads a project guide and
   runs guide setup (`assistant` or `manager_authored`). Authorized humans
   select registered pre-submission and post-submission checker images and
   approve each policy phase. Approved policies are locked so later publication
   does not alter work already in progress (revision preparation after
   `needs_revision` may rebase a continuing task and assignment to the current
   policy context).
2. **A contributor claims a task.** An authorized Submitter claims a `ready`
   task, moving it directly to `in_progress` under the project's locked rules
   (or voluntarily skips it back to `ready` before submission).
3. **The contributor prepares one ZIP package.** Humans and AI agents work in
   their own tools and bundle the deliverable into a ZIP archive.
4. **Pre-submission checks (PRE) run before a Submission is created.**
   Workstream's pinned default PRE intake and the project's selected PRE image
   verify package safety, size bounds, and basic structure. If PRE fails, the
   contributor receives actionable feedback and **no `Submission` is created**.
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
10. **Finance & payout fulfillment.** Downstream of accepted contributions,
    Workstream Finance admits frozen `CompensationAward` obligations, supports
    contributor NGN bank-account and earnings self-service, and gives Finance
    Authorities rule configuration, weekly or immediate payout-batch previews
    and releases, Paystack transfer execution, transient OTP finalization, and
    webhook reconciliation.

Workstream preserves full history—it never overwrites submissions, findings,
reviews, contribution records, or payout audit trails.

## What's in Workstream v0.1

Workstream **v0.1** delivers the complete end-to-end backend, isolated checker
runtime, Finance module, Go CLI, and MCP Server (a web frontend is intentionally
deferred beyond v0.1):

| Surface | Capabilities in v0.1 |
|---|---|
| **Backend API & Celery Workers (`backend/`)** | `181` FastAPI routes across PostgreSQL + Alembic (`18` migrations) and Celery workers covering external Flow Identity OIDC verification, project/guide setup (`assistant` & `manager_authored`), tasks, single-request ZIP submissions & 500 MiB upload authorizations, PRE/POST checking, both `ReviewPolicy` branches (`human_review_required=true` and `false`), `ContributionRecord` exports, Audit Authority reads, Operator recovery & lifecycle controls, and optional Resend email notifications. |
| **Isolated Checker Runtime (`external_checkers/`)** | Rust checker service running pinned OCI images inside self-hosted Smol microVMs, with multi-node mTLS placement and failover, strict runner-cache and `requirement_id` validation, and a metered OpenRouter model proxy for model-based POST evaluation and AI-assisted guide setup. |
| **Finance & Paystack Fulfillment (`backend/`, `cli/`, `mcp_server/`)** | `35` `/api/v1/finance/*` routes, `4` `/api/v1/compensation/awards/*` fulfillment routes, `compose.finance.yml` background worker overlay, `30` Go CLI commands (`workstream finance ...`), and `30` flattened MCP tools (`workstream_finance_*`). Covers contributor NGN bank accounts & earnings, Finance Authority source/binding/rule/payee/destination/arrangement management, obligation planning & authorization, weekly/immediate payout batches, and Paystack transfers (`test` mode live today; live payout mode configured per deployment). |
| **Go CLI & Terminal Workbench (`cli/`)** | `164` commands for humans and agents covering browser and headless device login (`workstream login --device --store file`), projects, guides, tasks, ZIP submission, human review, contribution exports, audit reads, operator controls, `workstream finance ...`, and an opt-in interactive `workstream tui`. |
| **MCP Server (`mcp_server/`)** | Authenticated Model Context Protocol adapter exposing `164` tools across `17` modules with flat, client-safe JSON input schemas, non-echoing validation errors, 500 MiB single-use submission upload authorizations, and full review, operator, and Finance tool coverage. |
| **Hosted Operations (`deploy/hosted/`)** | Digest-pinned (`@sha256:`) GHCR container releases for `backend` and `mcp`, atomic `rollout.py` + `compose.py` deployment orchestration, Caddy TLS ingress, and health/readiness probes. |

See [v0.1 Roadmap And Capability Status](docs/roadmap_status.md) for the
detailed capability ledger, hosted deployment status, and post-v0.1 roadmap.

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
| `CompensationAward` & Finance | Conditional award rows—frozen for submitters at `FinalAcceptance` and for reviewers on eligible recorded human reviews (including paid `needs_revision` or `reject` reviews without `FinalAcceptance`)—fulfilled downstream through Finance obligations, payout rules, and Paystack transfers without altering Workstream lifecycle truth. |

See the [Glossary](docs/glossary.md) for all Workstream terms.

### What Workstream does not do

- **It does not perform the task.** Humans and AI agents use their own tools;
  Workstream governs rules, checks, review, and evidence.
- **It does not own user login or passwords.** An external identity provider
  verifies who a caller is (Flow Identity for v0.1); Workstream governs all
  product roles, project grants, and authorization decisions.
- **It is not tied to one application.** Any organization, product, or agent
  workflow can run on the same lifecycle and consume `ContributionRecord` facts.

## Try Workstream (Local or Hosted Demo)

Want to evaluate Workstream v0.1 independently without manual setup? Follow the
[Self-Service Demo & Evaluation Guide](docs/engineering/demo-and-evaluation.md):

- **Local zero-setup Docker sandbox (no LLM key or external accounts needed):**

  ```bash
  python3 scripts/demo_sandbox.py up
  python3 scripts/demo_sandbox.py walkthrough
  python3 scripts/demo_sandbox.py down --volumes --purge
  ```

  Spins up an isolated PostgreSQL + Redis + MinIO + API + durable Celery
  workers stack with `6` ready-to-use local personas (`.demo/tokens/*.env`),
  then runs real public API proof across project setup, deterministic
  `manager_authored` guide compilation, PRE/POST policy approval & guide
  activation for both `human_review_required=false` and `true` branches, and
  task publish/claim/skip/re-claim.

- **Hosted HTTPS evaluation (no Docker required; includes live Smol microVM checkers):**

  ```bash
  export WORKSTREAM_CREDENTIAL_STORE=file
  workstream login --api-url https://workstream.flowresearch.tech --device --store file
  workstream whoami && workstream me projects && workstream finance me earnings

  # Or run the non-destructive hosted evaluation script:
  python3 scripts/demo_sandbox.py hosted-walkthrough --read-only \
    --api-url https://workstream.flowresearch.tech
  ```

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
  controls, contributor & Finance Authority operations (`workstream finance ...`),
  and an opt-in interactive terminal workbench (`workstream tui`). Supports
  `WORKSTREAM_TOKEN`, browser login (`workstream login`), and headless device
  login with persistent refresh tokens (`workstream login --device --store file`).
  - See [CLI Guide](cli/README.md) (including
    [installation instructions](cli/README.md#install-a-released-binary) and the
    [contributor guide](cli/README.md#submit-and-inspect-contributor-work)) and
    the full [CLI Command Reference](docs/cli_command_reference.md).
  - Native release binaries target Linux x86-64, Windows x86-64, Intel Mac, and
    Apple Silicon via GitHub Releases.
- **MCP Server (`mcp_server/`):** Authenticated Model Context Protocol adapter
  exposing `164` tools across `17` modules with client-safe flattened input
  schemas, enriched non-echoing validation errors, 500 MiB single-use
  Workstream upload authorizations for ZIP submissions, and full human-review,
  operator, and Finance (`workstream_finance_*`) tool coverage.
  - See [MCP Server Guide](mcp_server/README.md).

## Repository layout

| Folder | Contents |
|---|---|
| `backend/` | Workstream API (FastAPI, SQLAlchemy 2.x async, Alembic, Pydantic), Finance module, and Celery workers. |
| `cli/` | Go command-line client (`164` commands) and interactive `workstream tui`. |
| `mcp_server/` | Authenticated MCP adapter (`164` tools across `17` modules) for AI agent clients. |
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
| Self-service local & hosted demo | [Self-Service Demo & Evaluation Guide](docs/engineering/demo-and-evaluation.md), [`scripts/demo_sandbox.py`](scripts/demo_sandbox.py) |
| Capability status & release ledger | [v0.1 Roadmap And Capability Status](docs/roadmap_status.md) |
| Product vision & principles | [Product Brief](docs/product_brief.md), [Product Principles](docs/product_principles.md) |
| Lifecycle rules & future direction | [Protocol And Implementation](docs/protocol-and-implementation.md) |
| Lifecycle & technical deep dive | [Workstream Technical Reference](docs/workstream_reference.md), [Architecture Lockdown](docs/architecture_lockdown.md) |
| Project setup & checker authoring | [Project Operating Manual](docs/operations_project_operating_manual.md), [Checker Setup Guide](docs/operations_checker_setup_guide.md), [Checker Model Operations](docs/operations_checker_models.md) |
| Finance & compensation operations | [Compensation And Reputation Operations](docs/operations_payment_reputation.md) |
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
