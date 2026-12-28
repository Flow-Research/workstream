# AGENTS.md

This repository is for Workstream, governed contribution infrastructure for
coordinating, verifying, and recording work performed by humans, AI agents, or
both.

## Core Definition

Describe Workstream as governed contribution infrastructure. Do not call it a
shared protocol: a standalone versioned specification and conformance suite
remain future formalization work, and independent interoperability is not
delivered. `docs/protocol-and-implementation.md` owns that direction.

Workstream turns project-defined tasks, immutable submissions, policy-governed
checks, and policy-governed acceptance into trusted `ContributionRecord` facts. Those
facts establish who completed what, under which locked rules, using which exact
artifact, and with what verified outcome. Applications and economic systems may
consume the facts; they do not control Workstream lifecycle truth.

Flow Identity is the current v0.1 external authentication provider, not the
definition or ownership boundary of Workstream.

## Working Rules

- Workstream is developing its first, unreleased v0.1. Do not introduce
  backward-compatibility layers, compatibility aliases, parallel old/new
  implementations, or “legacy/modern” variants merely to preserve earlier
  development code. When changing a module, replace the superseded implementation
  and update its affected callers, tests, schemas and current documentation
  together. Remove obsolete code and tests that exist only to preserve obsolete
  behavior; retain or replace tests protecting required behavior. Renaming
  duplicate implementations is not cleanup.

  Perform this cleanup within the current work’s affected scope, not as a
  repository-wide prerequisite. Trace shared consumers before deleting shared
  code; identify any remaining dependency explicitly without adding another
  compatibility path. Preserve authorization, locked lineage, atomicity and
  immutable evidence. Business policy/submission versions and required external
  protocol identifiers are not backward-compatibility implementations. Code
  cleanup does not authorize deleting retained data.
- Keep wording consistent with `README.md`, `docs/glossary.md`, and `docs/architecture_lockdown.md`.
- Keep pre-submission intake quality checks distinct from post-submission work
  evaluation. Intake failures prevent Submission creation; post-submit results
  supply evidence for policy-governed routing, not checker-owned acceptance.
  The locked ReviewPolicy requires human review by default; when false, passing
  required checks invokes the same authorized final-acceptance operation used
  by human `accept`. Never fabricate a Review or reviewer contribution.
  Do not describe all checking as
  deterministic or confuse setup-agent policy proposals with runtime evaluators.
  Model-based judges require supported registered implementations; do not claim
  them live merely because setup uses an agent.
  Initial setup inference reads only the assigned guide documents and task examples,
  apart from trusted system instructions. An explicit manager correction may also
  supply the manager's written feedback, never previous image selections or
  registry metadata. It proposes source-cited PRE/POST check
  specifications, never executable images or available runtime choices. An
  authorized human selects exact registered project images and configuration for
  each phase during policy approval; the Workstream PRE default stays separate.
- Use the simple engineering loop:
  `Intent -> Plan -> Bounded Change -> Tests -> Review -> PR -> Human Merge`.
- Inspect existing owners, call paths, policies, contracts and tests before
  designing a change. Prefer extending the existing operation over adding a
  parallel subsystem. Different triggers for the same business outcome normally
  share one operation and transaction, with explicit trigger provenance.
  Add an abstraction, policy, state or workflow only for a concrete requirement
  the existing design cannot safely meet; explain that gap in the change record.
  Keep control flow and dependencies explicit. Prefer small, cohesive functions
  and the fewest concepts needed for current behavior; do not add frameworks,
  generic helpers, configuration knobs or indirection for hypothetical future use.
  Make required behavior testable through stable owner interfaces and focused
  fixtures. Tests should protect outcomes and failure boundaries rather than
  mirror implementation details. Use broad fixtures or mock graphs only when
  the integration risk requires them.
  Simplicity must preserve authorization, locked lineage and atomicity.
- Keep the engineering loop separate from the Workstream product lifecycle. Workstream product review decisions remain `accept`, `needs_revision`, and `reject`; internal engineering reviewer findings are process evidence, not product decisions.
- Shared repository skills live under `.agents/skills/` (discovered by both
  Codex and Antigravity/Gemini).
- Codex custom reviewer agents live under `.codex/agents/`; Antigravity/Gemini
  sessions use `.agents/rules/antigravity-reviewers.md` and
  `.agents/skills/antigravity-reviewer-dispatch/SKILL.md` to dispatch the same
  canonical reviewer tracks from `.ci/reviewer-evidence/REVIEWER_MATRIX.md`.
- For Codex sessions, the lead uses the repository's Astra default and
  delegated work uses Sol with high reasoning; `.codex/config.toml` and the
  custom agent files own Codex executable settings. Antigravity/Gemini sessions
  use the active session's selected Gemini model. Explicit user/session
  selections take precedence; do not silently escalate models or claim an
  existing session changed model after editing TOML.
- Durable engineering context uses the smallest applicable Commitrail record
  under `.commitrail/`. `.commitrail/INDEX.md` is durable navigation; GitHub
  open pull requests are the transient-work view. Review evidence is never an
  active-work queue or authorization source.
- `CONTRIBUTING.md` is the canonical human and agent entry path. GitHub
  permissions and branch protection govern contribution authority. Planning
  artifacts explain work; they do not authorize or block it.
- Distinct initiatives may proceed concurrently in separate branches or
  worktrees.
- Do not add Claude-specific files unless the user explicitly asks for cross-tool support.
- Do not use old names such as "task-production control plane" or "Garden roadmap".
- Spreadsheet exports live locally under ignored `sheets/`; do not commit them.
- Do not add extra sheets to local `sheets/workstream_roadmap.xlsx`; the workbook must contain one sheet only: `WorkStream RoadMap`.
- Treat local `sheets/workstream_roadmap.xlsx` as the primary spreadsheet export. The CSV is fallback only.
- If updating the roadmap, update both local XLSX and CSV exports.
- Do not import XLSX into Google Sheets with "replace spreadsheet"; use a temporary sheet and copy only the roadmap tab.
- Prefer evidence-backed docs over vague product claims.
- Treat `docs/roadmap_status.md` as the current capability ledger. Calendar
  plans, early chunk specifications, imported files under
  `docs/reference_specs/`, and internal reviews are historical evidence unless
  a current entry page explicitly adopts them. Canonical repository
  specifications remain normative. Do not use dates, weeks, or delivery
  windows as implementation authority.
- For workflow states, persisted tokens, API enum values, roles, and lifecycle names, prefer subsystem- or actor-specific names over vague labels. If the naming has product or security impact and the user is unavailable, run the required internal reviewer tracks before locking it.
- Keep v0.1 focused on project guide -> task -> pre-submission intake checks
  -> submission -> post-submission work evaluation -> review
  -> revision -> contribution records -> conditional compensation
  awards/fulfillment -> contribution evidence for a future reputation
  projection. The immediate delivery priority is the first complete backend
  journey: approved project guide and locked policies -> task creation -> claim
  (which immediately starts work) -> upload ZIP -> actionable pre-check feedback
  or verified immutable Submission -> automatic post-checking -> governed outcome.
  For a project with `human_review_required=false`, passing required checks must
  reach the shared
  authorized FinalAcceptance and submitter ContributionRecord, with applicable
  conditional awards committed atomically; never fabricate a Review or reviewer
  contribution. Failed checks and infrastructure failures need distinct,
  recoverable outcomes. Preserve the default-true human-review branch and its
  existing guards; prioritize live human review/revision after this first path.
  Before selecting each chunk, review the current plan against merged owners and
  identify the concrete gap it closes in this journey and its end-to-end proof.
  Take prerequisite work only when that path cannot safely proceed without it;
  do not expand foundations for hypothetical later use. Completion means a
  realistic drill through public backend APIs and durable workers, including
  failure/retry and exact contribution-record evidence, not hidden storage or
  individually passing module tests alone. External integrations, frontend
  expansion, contributor claim expiry/skip, runtime reputation and unrelated
  cleanup remain deferred unless the user explicitly changes this priority.
- Review decision stored values are only accept, needs_revision, or reject.
- Frontend is locked as React + Vite + TypeScript.
- Backend API is locked as Python with FastAPI.
- ORM, migrations, and API schemas are locked as SQLAlchemy 2.x async + Alembic + Pydantic schemas.
- Workstream verifies external Flow authentication tokens; do not add Workstream-owned login, signup, password reset, password storage, or primary auth sessions.
- v0.1 delivery is backend-contract-first. Do not add frontend behavior until
  the backing API contracts and lifecycle guards for that surface are stable
  and tested.
- Execution is async-first; do not document synchronous-first checkers or jobs.
- FastAPI background tasks are acceptable for simple local v0.1 jobs; use Celery or equivalent durable workers when retries, scheduling, isolation, or distributed execution are needed.
- Postgres is the record database.
- Generate Workstream-owned surrogate record IDs with
  `app.core.identifiers.new_record_id()` (UUIDv7) and store their keys/references
  as native PostgreSQL UUID. Preserve owner-local string versus Python UUID
  representations at existing typed boundaries. Natural/composite keys,
  external identity subjects, caller request/idempotency tokens and content
  hashes retain their semantics. Recover stored record IDs through the owner's
  exact replay key; never derive row IDs from those tokens. UUID timestamps
  confer neither authority nor business/commit order.
- Local filesystem storage is acceptable only behind the provider-neutral
  `ArtifactStore`; AWS S3 is the v0.1 hosted provider and MinIO proves its
  protocol locally and in CI.
- Bounded private ephemeral processing scratch is not artifact storage. It may
  use local files only through the canonical `ArtifactScratchManager` with
  aggregate quotas, crash cleanup, and no durable product reference.
- Do not expand into blockchain settlement, marketplace, external source adapters,
  external task-routing systems or agent workspace until the internal loop is
  proven. Internal policy-governed post-check routing is part of that loop.
- External integrations must follow ADR 0014: extend the shared
  `ExternalServiceAdapter` convention through a typed capability port and use a
  typed `ExternalServiceAdapterFactory[TAdapter]` with explicit
  composition-root registration. Do not add ad hoc factories, runtime plugin
  discovery, generic service locators, concrete-adapter imports in product
  services, compatibility aliases, fallback constructors, or dual factory
  paths.
- Hosted deployments MUST deploy Workstream-built release images from merged
  `main` using the CI-built, digest-pinned GHCR images published by
  `.github/workflows/deploy-hosted.yml`
  (`ghcr.io/flow-research/workstream/backend@sha256:...` and
  `ghcr.io/flow-research/workstream/mcp@sha256:...`). Always pull `origin/main`
  (and verify the exact merged `main` commit SHA and its completed
  `Publish Hosted Release Images` workflow run), pull ONLY those immutable
  `@sha256:` GHCR digests on the server (never mutable tags), pin them in
  `/etc/workstream/release.env` via `deploy/hosted/rollout.py --backend-image ... --mcp-image ...`,
  take a pre-deploy backup, run
  `deploy/hosted/compose.py --env-file /etc/workstream/release.env migrate`,
  and roll out with
  `deploy/hosted/compose.py --env-file /etc/workstream/release.env up --detach --wait`.
  Never build production release images on a local workstation or tunnel/push
  them into a host-local registry (`127.0.0.1:5000`). Third-party dependency
  images required by the optional local-data profile (`WORKSTREAM_POSTGRES_IMAGE`
  and `WORKSTREAM_REDIS_IMAGE`) are exempt from the GHCR-only restriction, but
  MUST still use reviewed `@sha256:` digests from their official upstream
  registries.
- Every non-trivial task starts with the smallest useful Commitrail record: one
  combined change record for meaningful bounded work, plus one concise
  initiative overview only for multi-PR work.
- Standalone changes use `.commitrail/changes/<lowercase-kebab-slug>.md`, declare
  exactly one live `Initiative: None`, and need no initiative overview or index
  row. Existing initiatives keep their records.
  Editorial README/ordinary-doc corrections may use PR intent and scope only;
  `.commitrail/README.md` lists process-control paths that always need a record.
- Do not implement a bounded change until its allowed files, prohibited
  changes, acceptance criteria, risk class, verification, reviewers, and human
  review focus are explicit.
- One bounded implementation change equals one pull request. The same PR
  records its intended durable outcome. Update an initiative overview or index
  row only when its durable disposition or next usable boundary changes. Use
  only `Planned`, `Complete`, `Stopped`, or `Superseded`; never commit transient
  review, CI, approval, or merge state.
- Do not begin the next chunk automatically after finishing the current chunk.
- Use internal sub-agent review proportionate to risk. Security, authorization,
  payment, architecture, workflow, and broad product changes require focused
  review; small low-risk changes do not require ceremonial fanout.
- Select reviewers through `.ci/reviewer-evidence/REVIEWER_MATRIX.md` and the
  current change's impact. The lead runs shared checks once, freezes a clean
  candidate, and supplies bounded context. Reviewers independently inspect their
  assigned risks and relevant unchanged owners. Batch valid repairs before
  asking affected reviewers to replay; do not push between each reviewer finding.
- Continue authorized work through fixes and verification. Repeated failure
  requires a diagnosis of the failing assumption and a discriminating check.
  Ask for direction only when a material decision or new authority is missing;
  a repair counter, planning artifact, or reviewer session error is not a new
  permission boundary.
- For architecture, CI/workflow, docs, or reuse-sensitive chunks, add the matching reviewer track from `.codex/agents/` (in Codex sessions) or via `.agents/skills/antigravity-reviewer-dispatch/SKILL.md` (in Antigravity/Gemini sessions).
- Do not report work complete while requested reviewer agents are still running. Wait for them, address valid findings, and close any open sub-agent sessions.
- CodeRabbit, CI, and GitHub review are external checks. They supplement internal reviewer agents; they do not replace them.
- Contributors may open a draft PR while work or review is ongoing. Do not mark
  it ready for merge until applicable internal reviewers have run and valid
  findings are addressed or documented.
- Do not merge a PR unless the user explicitly approves that specific PR for merge.
- Any push invalidates affected internal evidence and stale GitHub approval.
  Fetch the PR head again after all checks and reviews finish. The most recent
  reviewable push requires approval from an eligible human other than its
  pusher, and every review conversation must be resolved before merge.
- Test observable behavior and meaningful failure modes, not coverage percentages
  or test counts. Coverage is diagnostic only; do not introduce global, subsystem,
  per-file or branch percentage gates, or add tests merely to raise a score.
  This policy supersedes percentage requirements in earlier change records and
  behavior contracts; preserve those records as history, not current quotas.
- Keep focused tests for authorization, isolation, locked lineage, immutable
  evidence, rollback, concurrency and retries, alongside realistic public-API
  end-to-end drills. Use real PostgreSQL/S3 where their behavior is the claim;
  pure rules should not need infrastructure. A live-drill defect needs a focused
  regression that fails on the reproduced defect, not only a happy-path rerun.
- Before adding a test, inspect existing proof. Before removing or consolidating
  one, identify its behavior and retained proof, or explain why the requirement
  is obsolete. Remove duplicated assertions and implementation-only tests only
  when no distinct contract or failure mode is lost. Do not replace the suite
  with end-to-end-only tests, skip failures, or set a deletion quota. Full-suite
  completeness and real integration checks remain blocking.

## Done Criteria

Before reporting completion:

- run a stale wording scan
- check markdown links
- assess `docs/roadmap_status.md` in every PR before marking it ready. If the
  change affects a capability, its exposure, completed work, remaining scope,
  or next dependency, update the affected roadmap sections in that same PR to
  reflect its intended merged outcome. Reconcile again after incorporating
  relevant changes from `main`. If there is no roadmap impact, state why in
  the PR; do not make a no-op roadmap edit. Do not defer an affected roadmap
  update to a separate post-merge PR. Do not treat planned/open work as already
  delivered on `main`.
- Reconcile each affected capability across the roadmap's executive summary,
  scoreboard, dependency diagram, remaining gates and trace references, plus
  its current initiative overview/change record and index next boundary.
  Compare with merged owners, routes and tests: implemented, publicly exposed
  and deployed are different claims. Preserve every supported policy branch
  in summaries and diagrams; do not imply a new dependency by omitting one.
  Keep summaries short and link detailed evidence instead of repeating change
  histories. Update only affected claims in the same PR; this is a review
  responsibility, not a new gate, status file or post-merge reconciliation step.
- verify the local XLSX has one sheet only when local sheet exports are present
- verify the current Workstream definition appears in README and local sheet exports when local sheet exports are present
- update related docs/templates and local sheet exports together when the roadmap changes
- run applicable internal sub-agent reviewers and resolve or explicitly document every valid finding
- confirm no sub-agent sessions remain open
- update relevant plans, contracts, or review notes when they materially help
  future contributors; do not create process artifacts solely to satisfy a gate
