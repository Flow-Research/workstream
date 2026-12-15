# System Architecture

## Summary

Workstream is the governed lifecycle core between systems that request work and
systems that consume its outcome. It coordinates projects, tasks, immutable
submissions, policy-governed checks, authorized Reviews, revisions, and immutable
`ContributionRecord` facts. Compensation and future reputation consume those
facts without controlling lifecycle truth.

Pre-submission checks govern artifact intake before Submission creation;
post-submission checks evaluate immutable work and establish review eligibility.
They have separate policies and evidence boundaries. Deterministic policy
compilation does not imply every evaluator is deterministic; see the
[checker framework](architecture_checker_framework.md) for execution boundaries.

The review components below describe the human branch. The versioned
existing ReviewPolicy boolean `human_review_required` defaults true; false
permits separately authorized automated FinalAcceptance and submitter
contribution, with no human queue/lease/Review or reviewer contribution. This
does not make checker output acceptance authority. Selected production request
and completion handlers route the false branch through the shared acceptance
operation. New false/pass effects require an Operator-authorized live REV
generation; a typed pre-effect non-live refusal rolls back and uses bounded retry.
The separate ReviewPolicy field `requires_second_review` is fixed to `false` at
typed input, locked lineage, and database boundaries. Second-review and
adjudication behavior remain deferred.

The product contract is source-agnostic. Flow Identity is the current v0.1
external authentication adapter; manual task creation and inline JSON bulk
import (`1..500` tasks, with local CLI CSV-to-JSON conversion) are the current
source boundary. Neither choice defines Workstream's long-term product
ownership or limits its supported work domains.

Both locked `ReviewPolicy` branches (`human_review_required=false` automatic
acceptance and `human_review_required=true` human review and revision) are
implemented across the backend API, durable Celery workers, Go CLI (`133`
commands), and MCP server (`132` tools). Hosted AWS drills cover
`human_review_required=false`
([WS-SUBMIT-001/OVERVIEW.md](../.commitrail/initiatives/WS-SUBMIT-001/OVERVIEW.md))
and the `human_review_required=true` public API two-actor `needs_revision -> v2 -> accept`
path ([WS-REV-001/OVERVIEW.md](../.commitrail/initiatives/WS-REV-001/OVERVIEW.md),
commit `35813bb549bf`), while `reject -> ready`, deadline expiry, CLI, and MCP
review flows are verified in local PostgreSQL tests.
`docs/spec_review_lifecycle.md` is normative; see
[roadmap_status.md](roadmap_status.md) for current release gates.

The architecture stays modular enough to support different project types without becoming abstract to the point that no project can use it.

The visual architecture pack lives in
[Architecture Diagrams](diagrams/README.md). It separates the bounded v0.1
implementation from later adapter boundaries such as ERC-8004 agent identity
and reputation, ERC-8183 task contract and escrow, x402 payment requests,
OmniClaw settlement orchestration, and USDC settlement.

## High-Level Components

```text
Clients
  Go CLI (`cli/`, 133 commands + interactive `workstream tui`)
  MCP Server (`mcp_server/`, 132 flattened tools)
  Web Frontend (React + Vite + TypeScript — deferred beyond v0.1; v0.1 ships with API, CLI, and MCP)

Backend API (FastAPI, 179 routes)
  Actor & Authorization service
  Project & Guide setup service
  Task & inline batch-import service
  Single-request Submission & upload-authorization service
  Checker orchestration & Smol runner adapter
  Human Review & Revision service
  Contribution, Compensation & Finance/Paystack service
  Audit & Evidence service
  Reputation service (deferred)

Storage
  Postgres for records
  Object storage abstraction for files and evidence
  Append-only audit log for state transitions
  Hash-locked artifacts during successful submission creation

Execution
  External at first
  Async checker/background workers
  Optional future agent runtime
```

## Future Intelligent Orchestration Boundary

Intelligent orchestration is a research hypothesis for a later provider-neutral
adapter around the stable Workstream lifecycle. It is not part of the current
v0.1 release boundary. The canonical hypothesis and proposed experiment live in
the [Product Brief](product_brief.md#future-research-hypothesis-accountable-orchestration).

```text
Requester / Source Application
  Authorized outcome, acceptance evidence, optional commercial constraints

Possible Future Orchestration Adapter
  Proposed task/dependency inputs
  Contributor candidate shortlist and rationale

Workstream Core
  Versioned tasks and assignments
  Immutable submissions and artifacts
  Policy-governed checks and supported evaluators
  Authorized Reviews and revisions
  ContributionRecords and conditional compensation evidence

Source Application / External Execution Host
  Human and agent workspaces
  Tools, repositories, models, machines, and connectors

Downstream Projections
  Separately governed reputation/economic interpretation
  Outcome, cost, quality, and orchestration research
```

### Boundary rules

- The orchestration adapter may propose; Workstream services enforce lifecycle
  and authorization.
- Proposed dependency and assignment inputs cannot mutate released tasks,
  submissions, Reviews, FinalAcceptance, or contribution records.
- Deterministic policy gates precede probabilistic matching.
- The matcher receives the minimum task-specific capability evidence needed and
  returns a shortlist with reasons, uncertainty, alternatives, and conflicts.
- Workstream remains the system of record for task, assignment, artifact,
  check, Review, revision, and contribution truth.
- A source application such as Garden or another external host remains the
  execution and integration environment. Workstream does not become an agent
  runtime, IDE, chat system, or machine controller.
- Every agent resolves to an accountable principal and receives scoped,
  expiring authority. Delegation cannot exceed the parent grant.
- Every valid human Review creates the reviewer contribution. FinalAcceptance
  comes only from an `accept` Review or, where the locked ReviewPolicy sets
  `human_review_required: false`, an authorized automated acceptance decision.
  Only FinalAcceptance can source the submitter accepted contribution.
  Orchestration output cannot create these facts.
- Material adverse consequences and appeals remain human-authorized.
- Missing orchestration services degrade to manual queueing and review rather
  than corrupting the canonical lifecycle.

Any later adapter must reuse Task screening, Authorization, TaskAssignment,
Submission, Checker, Review, FinalAcceptance, ContributionRecord, audit,
outbox, reputation-projection, and ExternalServiceAdapter boundaries. It cannot
introduce a parallel task graph or contribution-truth path. No adapter becomes
an implementation commitment until a separately approved initiative defines
its consumer, contract, allowed files, gates, threat model, privacy assessment,
and rollback behavior.

## v0.1 Stack

The v0.1 stack is locked for implementation.

Approved stack:

- Client surfaces: v0.1 ships with **REST API, Go CLI, and MCP Server**. React + Vite + TypeScript is locked by ADR 0004 as the future web frontend stack (deferred beyond v0.1).
- Backend API: Python with FastAPI
- ORM, migrations, and API schemas: SQLAlchemy 2.x async + Alembic + Pydantic schemas
- Database: Postgres
- Artifact storage: product services use ART v2 typed, provider-neutral
  capabilities; local development may use the filesystem provider, AWS S3 is
  the v0.1 hosted provider, and MinIO is the local/CI protocol proof
- Auth: external Flow authentication token verification through an auth interface/adapter; Workstream does not own login, signup, password reset, password storage, or primary auth sessions
- Jobs: async-first background execution through Celery-backed workers for product lifecycle jobs

Async policy:

- API handlers use async FastAPI patterns where I/O is involved.
- Database access, file storage, checker execution orchestration, notifications, and audit writes use non-blocking boundaries.
- Long-running setup and checker work must not block request/response paths.
- Project setup automation runs through Celery. Canonical durable post-submit
  checker execution has hidden request/lease/result custody through ARCH-04C.
  ARCH-04D2 supplies exact input/execute/finalize service authority;
  ARCH-04E connects delivery through the existing shared outbox delivery process.
- FastAPI background tasks are not used for Workstream product lifecycle jobs.
- A different durable queue can replace Celery later only with an ADR-level reason.

Rust, TypeScript, or another language can be introduced later for a specific layer only with a clear reason, such as high-throughput checker execution, execution-process isolation, frontend integration, or a specialized SDK/runtime requirement. They do not replace the Python/FastAPI API by default.

Frontend policy (deferred beyond v0.1; stack locked by ADR 0004 for future UI work):

- v0.1 ships exclusively with REST API, Go CLI, and MCP Server; no `frontend/` web app is part of v0.1 release scope.
- When built post-v0.1, React + Vite + TypeScript owns the internal operations UI and talks to FastAPI through explicit API contracts.
- The future UI stays dashboard/form/workflow focused, not a marketing site.
- Next.js is deferred unless server rendering, public pages, or full-stack React routing becomes a real requirement.

The architecture avoids framework coupling in the domain model. Project, task,
submission, checker, review, revision, contribution, compensation, reputation,
and audit behavior remain portable; reputation behavior remains deferred.

Auth policy:

- Workstream verifies Flow-issued tokens through an `AuthVerifier` interface.
- Production auth uses a Flow token verifier adapter.
- Local development may use a mock verifier only outside production.
- Verified tokens establish issuer/subject identity, subject kind, audience,
  time validity, and coarse scope; token roles are not product authority.
- `ActorProfile` and `ActorIdentityLink` provide the local actor root and
  revocable issuer/subject binding.
- `AdminRoleGrant` and exact-project `ProjectRoleGrant` records supply candidate
  permissions. Actor/resource/lifecycle guards decide the final result.
- Application services load canonical resources and call the single
  authorization service; routers do not evaluate grants or infer scope.
- Sensitive mutations revalidate actor/link/grant state in the same
  `AsyncSession` transaction that writes state and append-only authority
  evidence.
- Internal system workers use fixed system principals and explicit system permissions,
  never fabricated human roles.
- Audit records preserve bounded actor, issuer, matched grant/permission,
  resource, request/correlation, and decision context without raw tokens or
  full claims.

## Component Responsibilities

### Project Service

Owns:

- project metadata
- guide
- project setup run ledger
- submission artifact policy
- generated project pre-submit checker policy
- post-submit checker policy
- review policy
- revision policy
- skill taxonomy

Project setup visibility APIs expose the latest setup run, sufficiency reports,
submission artifact policies, the current effective project policy, and the
compiled project pre-submit checker policy summary through covered Project
Manager or authorized Operator/Audit projections. These reads replace operator database reads for setup
drills, but they do not make `ProjectSetupRun` a policy source of truth.

### Source/Import Service

Owns:

- manual intake metadata
- markdown import metadata
- CSV import metadata
- source payload hashes
- import batch ids
- internal screening rejection records

External origin onboarding, source adapters, and webhook drop notifications are later extensions. v0.1 keeps intake controlled and manual-first.

### Task Service

Owns:

- task creation
- task assignment
- task status
- task requirements
- task acceptance criteria
- queue views
- contributor-safe task work context
- contributor-safe submission requirements derived from locked effective project policy
- permission-scoped locked task provenance for covered Project Managers and
  authorized Operator/Audit projections

### Submission Service

Owns:

- submitted output
- submission packet
- attached evidence
- package metadata
- submission versioning

### Checker Service

Owns:

- checker registry
- checker execution
- checker results
- severity handling
- review gate enforcement

### Review Service

Owns:

- server-selected ReviewQueueEntry routing and ReviewLeases
- immutable ReviewPacketManifest and lease-bounded Review Context
- immutable Reviews, ReviewFindings, FindingResolutions, and FinalAcceptance
- decision orchestration, task effects, audit, and shared-outbox staging
- reviewer history and bounded authorized chain metadata

### Revision Service

Owns:

- immutable RevisionContextPreparation chains
- SubmissionFindingResponse and FindingResolution lineage
- complete Project Guide/policy context keep/forward/backward/block
  classification, including prior/next submitter ContributionPolicyVersion
- resubmission and preferred-return linkage

### Artifact Service Boundary

Owns:

- ART v2 immutable content, binding, verification, candidate/finalize, and recovery
- narrow active-lease packet read
- REV-owned packet membership and finding/response evidence semantics
- no provider or raw byte-only ArtifactStore import in review services

### Contribution And Compensation Service

Owns:

- immutable reviewer `completed_review` sourced from Review/ReviewLease
- immutable submitter `accepted_submission` sourced only from FinalAcceptance
- project ContributionPolicy and immutable published versions
- task-locked policy-version lineage copied to TaskAssignment, stamped on each
  immutable Submission, and copied from that Submission to ReviewLease
- immutable CompensationAwards for payable contribution rules only
- immutable fulfillment receipts and rebuildable status projections
- contribution and compensation outbox events

### Reputation Service (Deferred)

Owns:

- contributor performance
- reviewer performance
- skill-level score
- revision and rejection rates
- task-difficulty weighting

### Audit Event Service

Owns:

- state transition events
- checker run events
- review decision events
- revision submission events
- compensation-award and fulfillment events
- manual overrides
- guide and policy version references

## First Database Choice

Use Postgres for records.

Use ART v2 provider-neutral capabilities for large files and evidence. During
local development, the implementation can store files on the local filesystem;
hosted v0.1 uses AWS S3 and local/CI integration uses MinIO without changing
submission or evidence semantics.

Submission artifacts are hash-locked during successful submission creation.
Selected request/completion handlers are registered for durable post-submit
execution and governed outcomes under exact service authority. The bounded local
public API and Celery service drill starts from public guide inputs with recorded
inference; the removed alternate
checker worker is not dispatched. Any changed artifact requires a new
submission version instead of mutating the old one.

Every important lifecycle action creates an append-only audit event. State is readable from current records, and audit history explains how the system got there.

## API Style

Use explicit domain APIs rather than generic CRUD-only endpoints.

All public APIs follow the `/api/v1` prefix (`179` mounted FastAPI routes,
including `11` human-review routes and `35` `/api/v1/finance/*` + `4`
`/api/v1/compensation/awards/*` routes). Representative endpoints:

```text
POST /api/v1/projects
POST /api/v1/projects/:id/tasks
POST /api/v1/projects/:id/tasks/:task_id/publish
POST /api/v1/tasks/:id/claim
POST /api/v1/tasks/:id/skip
POST /api/v1/tasks/:id/submissions
POST /api/v1/tasks/:id/submission-upload-authorizations
GET  /api/v1/reviews/current
POST /api/v1/reviews/claim
POST /api/v1/reviews/leases/:lease_id/decision
GET  /api/v1/projects/:id/contributions/export
POST /api/v1/compensation/awards/:award_id/fulfillment-reports
```

## v0.1 Gates

Workstream has three v0.1 quality gates:

- project activation gate
- task publish gate (locking active guide and approved policies)
- submission quality gate (PRE intake + POST evaluation)

The proposal's origin qualification and task ingestion gates are future adapter
concepts. In v0.1, manual task creation and inline JSON bulk import (`1..500`
tasks, with optional local CLI CSV-to-JSON conversion) normalize into the same
task contract and pass through project activation plus unified task publish
before work reaches contributors.

## Audit Log

Workstream needs an append-only audit log from v0.1.

Audit events cover:

- task status transitions
- assignment changes
- submission creation and finalization
- checker runs
- review decisions
- immutable revision responses and later finding resolutions
- compensation award, delivery, and fulfillment transitions
- reputation events only after separate implementation
- admin overrides

## Future Extension Points

Source adapters:

- import tasks from external systems
- map external schema to WorkstreamTask
- submit accepted outputs back to external systems

Agent runtime:

- assign work to human-agent pairs
- track agent execution logs
- preserve owner review gate

Settlement adapters:

- manual payout
- Stripe or bank ledger
- stablecoin payout
- ERC-8183 job settlement
- x402 micropayment support

Reputation adapters:

- internal reputation
- portable on-chain identity
- external reviewer score integration

## Anti-Overbuild Boundary

Do not build source adapters, agent runtime, marketplace discovery, or blockchain settlement until the internal lifecycle works with real pilot tasks.
