# API contract consolidation — one understandable public workflow

- Initiative: None
- Durable disposition: Planned
- Intended merge outcome: Replace superseded public workflows with coherent task, guide and submission operations, accurate API contracts and actionable errors; adapt MCP and CLI only after the API is proven.

## Intent

The user reviewed the endpoint purposes and approved the decisions below. A PM,
contributor or operator should not need to guess fields, interpret opaque errors,
or coordinate implementation bookkeeping. Every public operation must serve a
current workflow. This is the implementation handoff, not evidence of completion.

Implementation starts from **PR #708's latest verified head on a separate
delivery branch**, as authorized by the user. Do not modify #708's branch.
Reconcile subsequent upstream changes and rebase onto main after #708 merges;
repeat affected verification on the reconciled tree. Work proceeds in order:
**API implementation and proof -> MCP adaptation and proof -> CLI adaptation and
proof**. Do not edit MCP or CLI while completing the API phase. Implementation
is authorized; the existing ordered steps and acceptance checklist govern scope.

Use one coordinated delivery branch and reviewable commits. Do not open additional
implementation PRs automatically. Keep any delivery PR draft while required
cross-surface checks remain incompatible. API phase completion is not permission
to merge a broken assembled product or deploy removed routes beneath old clients.
Subsequent client phases follow API proof and the user's agreed sequence.

## Current behavior and baseline

Discovery used #708 at `7a1cb659ae18dbc6042d594b934f2bffd7ec95e4`, then checked
its advance to `2942dd4e76b1c8a82a1d7a4070ceff79246f6732`: that delta affected
release-image tooling and its record, not API owners. The generated inventory
contained 137 method/path operations across 123 paths: 135 business operations
and two identical health aliases. This is a historical discovery baseline,
**not an assumption that #708's eventual merge has the same inventory**.

Source owners inspected include `backend/app/api/router.py`, public routers
under `backend/app/api/routes/`, AUTH/PROJECTS/TASK/CHECKERS/ART routers and
commands, `backend/app/core/api_controls.py`, and `backend/app/main.py`.
The current capability ledger is [the roadmap](../../docs/roadmap_status.md).
The new submission path is owned by #708, not by this repair.

At the inspected head, #708 replaces preparation plus admission-backed JSON
submission writes with one keyed ZIP submission and an exact operation read.
It also provides contributor assignment detail and preclaim guide reads.
Earlier findings about the removed mutation and lost PRE feedback must not be
copied forward without rechecking: #708 already repairs parts of that path.

## Bounded change

### Allowed

During API implementation, restrict changes to affected owners and direct
consumers of the approved changes:

- `backend/app/api/`, `backend/app/core/api_controls.py`, `backend/app/main.py`;
  affected schemas, commands, repositories and typed ports in
  `backend/app/modules/{actors,authorization,projects,tasks,artifacts,checkers,contributions,audit}/`
  and their existing composition adapters.
- Necessary SQL models and additive migrations under `backend/alembic/`, with
  affected migration/environment/fingerprint proof. No data reset as a shortcut.
- Existing backend tests and focused new regressions for changed contracts;
  applicable backend public-API/worker drills under `backend/scripts/` and
  `scripts/`. Inventory deletions must preserve distinct required behavior proof.
- Affected `contracts/`, OpenAPI generation and snapshots owned by the backend;
  scoped ownership/lane inventories updated without gate weakening.
- Health consumers in `deploy/` and backend/hosted checks where removal requires it.
  Do not turn this into deployment architecture work.
- Current README/specifications/runbooks/examples, relevant current planning
  entries and capability-ledger claims. Preserve immutable Commitrail archives.

For each implementation step, enumerate exact affected files before editing and
trace callers. This owner list is not authorization for unrelated cleanup.
MCP/CLI implementation paths become eligible only in their later phases.

### Not allowed

- No MCP/CLI code, tool definitions, command definitions, snapshots or tests
  changed during the API phase. Do not weaken their checks to conceal drift.
- No compatibility aliases, fallback routes or parallel old/new implementations.
- No deletion of retained product evidence, silent policy rebinding, fabricated
  Review/ContributionRecord, broadened permissions, or audit/replay bypass.
- No new identity system, frontend/TUI features, external integrations,
  infrastructure redesign, automatic claim expiry/skip or payment fulfillment.
- No project-specific checker logic or image catalogue in setup-agent inference.
- No claim of live human-review completion; retain default-true policy guards
  and prove the currently supported automated-acceptance branch separately.

## Design and decisions

### A. Remove superseded public surfaces

1. Keep `GET /api/v1/health`; remove `GET /health` and update consumers. The
   retained endpoint is a lightweight process-response check, not dependency health.
2. Remove these historical preparation read endpoints:
   - `GET /api/v1/projects/{project_id}/submission-bundle-preparations`
   - `GET /api/v1/tasks/{task_id}/submission-bundle-preparations`
   - `GET /api/v1/tasks/{task_id}/submission-bundle-preparations/{preparation_id}`
   Their current queries exclude new source-linked uploads. Preserve stored
   evidence; trace whether a required evidence fact must be exposed by an existing
   supported read before deleting the old route/port. Do not recreate the same
   interface under an archive alias. Operation, assignment, submission and checker
   reads are the supported current flow.
3. Remove `GET /api/v1/operator/artifacts/readiness`. It only reads configuration
   and always reports inactive. Do not build another readiness subsystem to
   justify retaining it or revive expiring database storage-proof dependencies.
4. Remove the always-empty `project_role_grants` field from self-profile output.
   Project membership and authorization-context reads own project-access facts.

Remove only unneeded implementation after tracing shared consumers. Update
current documents and required tests together; queue client removals for their
phases instead of modifying those clients early.

### B. One guide/configuration/activation workflow

**PM supplies guide and examples -> optionally requests setup suggestions ->
engineering implements external checkers -> PM selects and approves PRE/POST
configuration -> PM activates the guide.**

- Initial inference receives guide documents and task examples only, apart from
  trusted instructions. Explicit corrections may include PM feedback, not previous
  image selections or registry metadata. Suggestions do not select executable code.
- Preserve a complete manual route through configuration and activation without
  invoking an agent. Reuse the existing manager-requirements compilation path;
  do not introduce a second setup engine.
  The inspected provider-free input is a committed Markdown guide document with
  the `workstream.project_guide_rules.v1` JSON marker, alongside assigned originals
  and examples. `/requirements/compile` produces the canonical package through
  `manager_authored` execution. Human selection/PRE approval, durable POST
  derivation, separate POST approval and guide activation still follow. Document
  the exact existing structured-rules format; it is not a second setup inference.
  Changes to those immutable manual rules use a new guide version, not an agent
  correction call the manager-authored adapter cannot support.
- Remove standalone manual sufficiency-report creation/warning acknowledgement
  and manual submission-artifact-policy draft create/update workflows that sit
  outside canonical approval/activation. Transfer any necessary manual input into
  the canonical workflow first; do not delete the only working manual path.
- Retain document upload/verified reads, current status, proposal correction,
  exact PRE/POST approvals and activation readiness where they directly serve
  that workflow. Distinct PRE/POST approvals and their shared correction owner
  remain; no automatic approval or activation.
- Reconcile associated reads after tracing their use: remove reads that exist
  solely to support removed workflows; retain necessary exact policy/evidence
  inspection through the supported workflow without disposable-history assumptions.

### C. Simple single/bulk task creation, editing and publication

- One-task creation and bulk JSON upload use the same task-item fields and rules.
  Use a closed bulk envelope with a `tasks` array; each item uses the single-create
  task-body contract. The project belongs in the URL, not duplicated per item.
  Replace rather than copy the current `TaskCreate` shape: its `source_type`,
  `source_ref`, `source_payload_hash` and batch identity are server-owned and must not be
  caller-settable in either path. Keep legitimate task content/metadata and any
  supported deadline with the same constraints in both paths. Caller fields are
  `title`, `description`, `task_type`, `difficulty`, `skill_tags`,
  `estimated_time_minutes`, `external_task_id`, `acceptance_criteria`,
  `rejection_criteria` and `deadline_at`. Define `deadline_at` as optional/null or
  an offset-qualified timestamp normalized to UTC in both inputs; reject ambiguous
  naive timestamps. Preserve its existing task-deadline meaning, not claim leases.
  `external_task_id` is optional in both paths.
  Missing/null means no external identifier; supplied identifiers retain exact
  project uniqueness and nonblank validation. Missing identifiers do not prevent
  distinct tasks: server UUIDs and stable batch item positions identify them.
  Reject duplicate supplied identifiers with item-specific errors, not silent
  replacement. Update the native import validator/SQL membership contract that
  currently requires external IDs; do not bypass it or fabricate client IDs.
  Freeze retained manifest/row hash verification to each persisted business schema
  version's explicit field set, including the original nine-field projection.
  Do not recompute historical hashes from a newly expanded DTO's model_fields.
  Versioned immutable evidence decoding is not a compatibility API implementation.
- The PM makes one keyed bulk-create request. No public declaration, hash,
  byte-count, source-ID allocation or second creation request. Compute necessary
  byte custody internally through existing artifact owners. Retain bounded
  uploads, existing size/item limits and exact source evidence where needed.
  Authenticate and bound the input, parse the closed payload, and validate its
  fields. Check fresh covering Project Manager authority for the exact project
  before every durable batch/source reservation. The semantic request digest covers the
  exact project, ordered items and owner-normalized defaults/nulls in canonical
  JSON; whitespace-only/JSON-object-key-order changes replay the same command.
  The original raw-file hash is separate source evidence. On replay retain the
  first accepted source bytes/receipt rather than overwriting or restaging them.
  Extend existing TASK batch/replay ownership so the actor/project/key reservation
  precedes new durable ART source effects; reserve its source identity once.
  Recheck authority and digest before returning any retained outcome. Concurrent
  identical requests share that operation; conflicting requests never stage a
  replacement source. Recover ambiguous storage/commit results through existing
  ART custody/resolver and TASK replay. Clean ephemeral scratch through its existing
  owner. Durable import originals already committed by ART remain immutable
  internal evidence with a failed/pending TASK outcome, not successful task creation;
  recover the same source on retry. No task-import durable deletion owner was found
  in discovery: do not imply that submission-only cleanup deletes these originals
  or invent such deletion as part of this repair. Keep existing admission limits
  and bound reservations so retry does not consume capacity for another copy.
  A process restart must not allocate a fresh source or duplicate batch.
- Bulk task creation is atomic: all task records or none. Provider staging may
  precede the transaction; staged bytes are not successful task creation. Use
  existing cleanup/recovery for failed staging; do not claim a distributed SQL/S3
  transaction. Unknown outcomes recover by the original request key.
- Add authorized draft editing for declared editable task fields. Reject attempts
  to edit published, assigned or otherwise locked work. Use an explicit concurrency
  precondition and shared create/edit field validation; reject stale edits without
  overwriting another manager's work. Never allow client edits to status, policy
  locks, source identity (including the creation external ID), assignment ownership
  or contribution facts. Editable fields are the caller content/metadata fields
  above except `external_task_id`; PATCH omission leaves a field unchanged and null
  clears only fields explicitly nullable in the canonical input contract.
  Editing an imported draft must not rewrite the original batch membership,
  source bytes or captured creation/replay receipt. Distinguish those original
  facts from the current editable task view.
- Replace public `screen` and `release` orchestration with one **publish** operation
  for one task and one batch. Publication internally validates task fields,
  resolves/locks the approved guide and all governed policy identities, verifies
  required executable configuration, records fresh authority/evidence and makes
  tasks `ready` in one transaction. Claim immediately starts work.
- Bulk publication is atomic: all selected tasks or none. Validate bounded input
  and report the affected item/task, field or rule and remedy. Collect safely
  evaluable authorized failures rather than forcing repeated one-error attempts.
  Authorization concealment takes precedence over per-task disclosure.
- Missing task-local acceptance criteria remain valid; title/description and
  mandatory guide-level requirements remain protected.
- Consolidate SQL transitions, AUTH actions, replay custody and batch membership
  around the existing TASK owner. Remove obsolete public screening states/names;
  preserve historical transition facts and existing policy locks. Migrate stored
  `screening` tasks to nonclaimable draft state while retaining their exact stamps
  and audit history; do not auto-publish or unlock them. They remain noneditable
  because they are already policy-locked. The ordinary publish owner uses retained
  context when stamps exist and current approved context when they do not; never
  silently rebind either case. If retained context cannot be validated, publication
  fails with an actionable reason. Expose edit eligibility honestly. Existing
  ready/claimed/submitted tasks are unchanged. Historical screen/release audit
  decoders remain for evidence, not executable compatibility commands. Update
  action/state/stamp SQL guards together rather than fabricate old transitions.
  Preserve the established lock sequence: batch membership/receipt, sorted tasks
  and relevant assignments, AUTH, then current/retained project context.
  Create/edit/publish replay returns the original operation receipt after fresh
  authorization even when the task later advances; current state comes from a
  separate read. Replace the existing state-equality replay check for these new
  commands rather than claiming it already implements that behavior. A new key
  cannot edit or republish a task that has advanced.

### D. Clear reads and authority boundaries

- Assignment detail exposes one authoritative next action using current intake
  and lifecycle facts. Remove its competing nested next action and superseded
  `prepare_submission` instruction. Lists/detail use consistent meanings;
  separate reads can naturally observe later states.
- Retain draft task detail separately from locked work context. Retain current
  preclaim guide reads separately from task-locked historical guide reads.
- Retain distinct contributor/manager/Operator/Audit views when scope or authority
  differs; reuse schemas/owner reads without merging permissions for matching JSON.
- Administrative grants remain distinct from Submitter/Reviewer participation.
  Project Manager is an administrative role, including when project-scoped.
  Scope-wide grant inventory and actor-specific history remain distinct.
- Actor lifecycle, identity-link lifecycle and grant revocation remain distinct;
  actor reactivation never restores separately revoked identity links or grants.
- Retain exact external image registration/inspection; checker run list/detail;
  known infrastructure retry versus uncertain-delivery reconciliation; and
  artifact binding/copy/receipt/job/recovery/audit/capacity diagnostics. Explain
  each operation's purpose without making diagnostic reads upload prerequisites.
- Model configuration, budget, effect inspection and eligible recovery remain
  optional Operator controls. A checker not using managed model access needs
  none of them. Uncertain paid effects must not be blindly repeated.

### E. Finance publication, PM selection, earned facts

- Finance creates/edits/publishes/retires contribution policies. Keep current,
  exact-version and historical policy reads for their distinct purposes.
- PM can discover and inspect the **eligible published policy for the exact
  project**, then select its immutable version during guide activation without
  another Finance action. Existing activation already binds the exact IDs;
  extend its existing read/composition owners rather than adding an attachment
  subsystem. Do not expose Finance drafts or grant PM Finance mutation authority.
  Project-scoped discovery returns allowlisted published terms/selection facts,
  not Finance draft graphs or private adapter-binding configuration. Use the
  existing PROJECTS-first then CON project/policy/version/rule-graph lock sequence.
- Revalidate publication/currentness and project eligibility atomically at
  activation. Concurrent publication/retirement must produce an explicit conflict
  or the correct locked version, never silent substitution. Existing locked work
  retains its terms when Finance publishes or retires later versions.
- Keep self and authorized project contribution exports. Records and conditional
  awards are governed lifecycle results, not PM-authored records. Distinguish
  contribution, award and actual fulfillment; no new payout work in this plan.

### F. One accurate and understandable API contract

- For every retained method/path, verify purpose, audience, input sources,
  required/optional fields, omission/null/empty semantics, constraints, conditional
  rules, identifier provenance, success response and applicable failures.
- OpenAPI must describe runtime-required headers (including replay/preconditions),
  binary versus JSON bodies, status codes, response schemas and `Retry-After`
  where applicable. Provide examples using valid public shapes, not live secrets.
- Extend the existing canonical error envelope; do not add another error framework.
  Preserve stable code, plain-language message, correlation and retryability.
  Add bounded typed field/item violations and safe corrective guidance. Normalize
  known domain failures into that envelope instead of hiding useful codes in
  secondary `detail`. Remove redundant compatibility error fields after tracing
  backend consumers; later clients consume the canonical contract.
- Never reflect arbitrary input, credentials, provider/internal exception details,
  or foreign-resource existence. Distinguish safe request mistakes from intentional
  concealed authorization failures. Batch errors identify only authorized inputs.
- Explain rejected input, pending processing, infrastructure failure and uncertain
  outcome separately. An upload acknowledgement is not evaluation or acceptance.
- Same key/same semantic command recovers the original operation; changed inputs
  conflict. Specify canonical request-digest semantics in the owner before writing
  tests. Do not regenerate record IDs, repeat effects or recommend a new key for
  uncertain writes. Corrected commands following a known rejection follow the
  owner's documented key-consumption contract.
- Align pagination vocabulary, filters, defaults and continuation guidance where
  meanings match. Retain opaque scoped cursors and read authority on each page.
  Bound response sizes consistently with valid payloads; never call oversized
  valid JSON malformed. Do not add arbitrary global limits or unbounded reads.

## Implementation queue and exit conditions

Current checklist (API implementation only):
- [x] Incorporate #708 through `7330ad3cb`, including its hosted recovery evidence. This includes renewable POST lifetimes, the outbox inspection test and PRE qualification updates. The earlier raw-ZIP timeout/error proof covered `bbe144620`; the combined public HTTP journey still needs verification.
- [x] Implement health/preparation/readiness/profile removals and focused regressions.
- [x] Implement shared safe validation/error foundation and focused TASK/AUTH proofs.
- [x] Finish guide removals, canonical fixture/drill callers, inventories and docs.
- [ ] Finish PM selection proof. Published terms are exposed through activation context. Four PostgreSQL workflow/concurrency tests passed before reconciliation. A separate real PostgreSQL manager-read test verified the exact compensated submission and unpaid review terms of the Finance-published version. Full journey verification remains open.
- [x] Implement atomic single/bulk task creation, draft editing and publication, including real `0097_task_draft_edit -> 0098_task_publication -> head` PostgreSQL migration proof.
- [x] Reconcile remaining reads/status/contracts, test lane catalogue, behavior-ownership partition and current documentation.
- [ ] Complete public backend journey/failure/replay qualification and final reviews.

Each step is a reviewable commit group, not authorization for an additional PR.
Before each group, reconcile its exact owners and record the files and evidence
needed. Do not implement unrelated foundations while waiting for a dependency.

| Order | Work | Exit condition |
|---|---|---|
| 0 | Fetch #708’s current head, base the separate delivery branch on it, regenerate method/path inventory and compare changed owners; reconcile with main after merge | Every old finding rechecked; no already-fixed work repeated; all removals mapped to consumers |
| 1 | Remove duplicate health, preparation reads, false readiness and misleading self-profile field | No obsolete API route or output remains; supported evidence and health consumers work |
| 2 | Shared API input/error/OpenAPI contract, proven on representative read, mutation and bulk validation paths | Safe field/item explanations and accurate contract through actual HTTP requests |
| 3 | Canonical manual/assisted guide configuration, removal of parallel writes, PM published contribution-policy selection | Both no-agent and assisted guide activation succeed; Finance authority remains separate |
| 4 | Single/bulk creation contract and authorized draft editing | One bulk request; all-or-none creation; actionable indexed failures; stale/forbidden edits rejected |
| 5 | Single/bulk publish and state/AUTH/SQL reconciliation | Validation+policy locking+ready transition atomic, with real race/rollback proof |
| 6 | Remaining read/status, pagination and per-operation contract reconciliation | Every retained API row reviewed; one authoritative next action; no undocumented required input |
| 7 | API-only public journey and failure/recovery qualification | API acceptance matrix below passes; truthful report names remaining limits |
| 8 | Only after API proof: MCP adaptation | Remove retired tools; accurate schemas, feedback, bounds and safe recovery through real MCP calls |
| 9 | Only after MCP proof: CLI adaptation | Remove retired commands; matching fields/help/JSON diagnostics, sensible bounds and complete CLI journey |
| 10 | Combined regression/review and deployment reconciliation | Required checks pass, exact-head reviews resolved, user approves merge; deployed proof separately established |

API code can temporarily invalidate old client contracts during steps 1–7. Record
that incompatibility honestly; do not skip or weaken required checks, add aliases,
deploy it as the assembled release, or claim merge readiness. Steps 8–9 resolve
the mismatch only after the API is independently proven. If a safe delivery cannot
fit the agreed branch/sequence, explain the concrete dependency before changing it.
The inspected backend public harness (`backend/scripts/api_contract_e2e.py`) stops
at claim, while the connected submission journey is CLI-owned. Extend the backend
REST harness through ZIP intake, operation recovery, durable workers and earned
facts without invoking MCP or CLI. Freeze the API candidate, generated OpenAPI and
scoped backend proof results at step 7. The aggregate backend workflow depends on
client jobs, so it cannot be called green API-stage evidence while they are stale;
list those actual expected mismatches and resolve them only in steps 8–9.

## Acceptance criteria

All boxes are future proof requirements, not completed work.

- [ ] Rebased post-#708 inventory gives every endpoint a named purpose and caller.
- [ ] Removed routes are absent from routing and OpenAPI; no alias/fallback restores them.
- [ ] Retained historical records remain intact; required supported evidence reads work.
- [ ] Both assisted and no-agent guide flows activate with exact human-approved PRE/POST images.
- [ ] PM reads/selects eligible published contribution terms; PM cannot edit/publish Finance drafts.
- [ ] Wrong-project, retired/unpublished and concurrently superseded selections reject safely.
- [x] Single and bulk items follow the same field rules; invalid bulk creates zero tasks.
- [x] Duplicate request delivery recovers the exact original task/batch, never creates duplicates.
- [ ] Draft edits work; unauthorized, stale and locked-task edits change nothing.
- [x] Single publish locks exact policies and makes the task ready without a public screening call.
- [x] Failed bulk publish leaves all members unchanged; errors identify safely evaluable bad members.
- [ ] Publication/guide-change, publication/edit, revocation and claim races preserve lock order, lineage and authority.
- [ ] Existing locked work and historical transition evidence survive migration unchanged in meaning.
- [ ] Every retained operation has accurate required/optional/header/body/success/error OpenAPI metadata.
- [ ] Schema and known domain errors provide bounded field/item/rule details and corrective guidance.
- [ ] Error projections do not expose private input, credentials, foreign identities or raw exceptions.
- [ ] Current intake/evaluation status and next action are unambiguous; no old preparation instruction remains.
- [ ] A durable upload acknowledgement contains no fabricated formal Submission/evaluation IDs; operation read resolves pending finalization to the exact worker-created IDs. Same-key replay preserves the original acknowledgement.
- [ ] PRE refusal creates no Submission; the separate formal Submission is immutable once created.
- [ ] Valid maximum supported response shapes are usable within documented bounds; cursors retain filter/authority guarantees.
- [ ] Claim -> raw ZIP -> PRE refusal OR immutable Submission -> POST -> governed outcome works through public APIs and durable workers.
- [ ] Required POST failure, infrastructure failure, uncertain response and exact replay each exercise the appropriate distinct recovery.
- [ ] For human_review_required=false, success yields exactly one FinalAcceptance/submitter ContributionRecord and applicable awards atomically, with no fabricated Review/reviewer contribution.
- [ ] Default-true human-review guards remain: passing checks route supported work to review_pending without automatic FinalAcceptance/submitter award; no false claim of implemented live review completion.
- [ ] User/project contribution reads return exact retained records and distinguish awards from fulfillment.
- [ ] MCP is untouched until API proof; CLI is untouched until the MCP phase. Later adaptations remove superseded surfaces and retain actionable API facts.
- [ ] Current docs/roadmap and examples match intended merged behavior without calling unmerged work delivered.
- [ ] Required combined checks and affected internal reviews pass before ready-for-merge status.

## Verification strategy

Inspect existing tests first and retain their meaningful outcomes. Enumerate
new tests precisely when the owning commit group is prepared; names below are
proof scenarios, not claims that test functions already exist.

- Contract inventory: generate OpenAPI from the exact candidate; compare actual
  routing and real accepted/rejected requests, not only cached snapshots.
- HTTP errors: missing/extra/null/empty/invalid/conditional fields, duplicate
  headers, stale preconditions, scoped cursor failures and known domain conflicts.
  Negative probes must reach the intended guard with otherwise valid fixtures.
  Include arbitrary extra fields/map keys containing secret-looking values:
  bounded ASCII paths alone are not sufficient privacy protection. Render only
  known schema paths or a safe unknown-field location; never reflect such keys.
- PostgreSQL: mix a valid task with a bad member late in a batch and verify zero
  partial effects; use a valid all-pass control. Force a real write failure after
  earlier member staging and check TASK transaction-local task changes, locks,
  success audit evidence and completed replay receipts roll back together. An
  earlier committed pending reservation and immutable ART source evidence survive
  as pending/recoverable evidence, not successful task creation. Check same-key
  concurrent requests and independent-session
  edit/publish/guide-change/revocation races at intermediate lock waits.
  Inject a lost response or restart after ART durable source completion and after
  TASK batch commit independently. Each replay must recover the original source
  and batch; failed TASK transactions leave zero task rows or successful batch
  receipts, while retained ART evidence is neither overwritten nor called a task.
  For item-error proof, use one valid and two independently bad authorized members
  at different positions, verify both paths/codes, bounded truncation and zero
  task/publication effects. To reach publish guards use valid created drafts plus
  an authorized member advanced by another command, or a changed publication
  prerequisite; do not rely on an invalid draft the creation validator rejects.
  Use mixed locked/unlocked drafts and already published/claimed members as well
  as the all-pass control. Replay create after edit, edit after publish and publish
  after claim to distinguish receipt recovery from current-state inspection.
- Draft edit: obtain the advertised version/ETag from an ordinary authorized read,
  edit title and optional acceptance criteria, reread and publish the updated facts.
  Test stale preconditions, forbidden ownership/status fields and denied authority.
- Migration: upgrade the actual predecessor with retained drafts, screened tasks,
  locked/claimed work and immutable evidence. Verify preservation and the canonical
  successor operations; no empty-database-only proof or recreated database shortcut.
- Guide/Finance: a PM-only actor discovers published terms and activates without
  Finance reapproval; deny draft mutation and foreign/stale selectors. Cover both
  optional inference modes with real policy approval and valid controls.
  For no-agent proof upload a valid manager-rules Markdown document, disable or
  fail-on-use the inference provider, compile, inspect the proposal, select the
  required exact PRE/POST attachments, approve PRE, derive and approve POST, then
  activate. Assert zero inference allocations/invocations and stored manager-authored
  execution. Missing/malformed rules must reach compilation with otherwise valid
  guide/authority; corrected manual rules require a new guide version. Finance
  tests cover both orderings of policy publication/retirement versus activation,
  with an exact-project valid control and foreign/draft selector denials.
- Public drill: create project/guide, configure approved checkers and published
  terms, create/edit/publish one task and a bulk batch, claim, submit failing and
  passing ZIPs, run durable POST/routing and inspect exact contribution/award facts.
  Use existing real PostgreSQL and S3-compatible qualification; mock-only transport
  tests do not prove transaction/storage behavior. Hosted AWS claims need a separate
  authorized hosted run and its actual evidence, never inference from local success.
- Later client proof: real tools/list and callTool, then built CLI, for valid and
  invalid commands, PRE feedback, unknown outcome/replay, pagination and valid large
  read/mutation receipts. No blind retry of uncertain mutations.
- Run scoped lint/type/boundary/docs/ownership checks, then required complete CI.
  Do not add coverage quotas, weaken assertions, deselect failures or raise limits
  merely to make an observed test pass.

## Risk and review routing

- Risk class: L0 for the combined authority/lifecycle/data-boundary change; each
  bounded implementation group receives its own impact assessment before edits.
- Required reviewers: architecture/reuse and product-operations for the plan;
  security for scope/error/privacy/Finance/draft/publish authority; QA/test-delta
  for atomicity, replay, migration and outcome proofs; CI-integrity for any inventory
  or workflow impact; docs for current contracts and roadmap. Combine compatible
  tracks and use bounded Sol-high reviews; no ceremonial all-agent fanout.
- Human review focus: endpoint necessity, optional setup, Finance/PM separation,
  batch all-or-none semantics, draft-only edits, historical data preservation and
  the distinction between API phase proof and assembled/deployed readiness.

## Evidence

| Claim | Proof available during planning | Limit |
|---|---|---|
| Purpose coverage | Generated #708 OpenAPI mapped all 137 operations to source owners; family reviews reconciled purposes and overlap | Frozen discovery, to be regenerated after merge |
| User intent | Batch-by-batch approvals consolidated in sections A–F | Approval of design, not implementation results |
| Earlier usability defects | Local main-branch contract/HTTP/CLI/MCP probes informed discovery | Recheck on #708; some submission findings are already repaired |
| Target behavior | Acceptance and verification matrix above | No implementation or production proof yet |

## Review findings

Plan review required more precise bulk caller fields and historical hash decoding,
pre-storage replay reservation, retained-lock publication migration, post-advance
receipt recovery, provider-free activation, secret-key redaction and an independent
REST journey. Those requirements are incorporated above. Focused architecture/
security and product-operations/QA plan reviews found no remaining blocking plan
issue after correction. Runtime proof remains outstanding. Recheck affected plan
assumptions against the final #708 merge before implementation; this review does
not certify a later changed baseline.

## Reconciliation

- Current-source reconciliation: #708 is the explicit implementation prerequisite;
  reconcile its final merge plus other relevant main changes before code work.
- Next usable boundary: accurate, simplified and independently proven API flow;
  then sequential MCP and CLI translation.
- Roadmap impact: this plan does not mark any capability delivered. Each affected
  implementation change must reconcile executive summary, capability rows,
  diagrams, remaining gates and relevant current initiative pointers. Update local
  XLSX/CSV together only if those exports exist and roadmap content changes.
- Remaining design work: exact post-merge API paths/schema forms, shared consumer
  removal inventory and safe migration of already-screened records must be resolved
  within the approved semantics before their implementation group. Seek user
  direction only if source reconciliation exposes a genuinely new product choice.

## First implementation group: health consolidation

Baseline: PR #708 at `5394c694c23e11ebbfe3822c712906fff2f499d3`.
The separate delivery branch incorporates that head; #708 remains untouched.

Allowed files for this low-risk group: `backend/app/api/router.py`,
`backend/app/api/routes/health.py`, `backend/app/core/api_controls.py`,
`backend/tests/test_app.py`, `backend/tests/test_api_controls.py`,
`backend/scripts/api_contract_e2e.py`, `docs/roadmap_status.md`,
`docs/engineering/external-api-drill.md`, and this record.
Remove only the duplicate health registration and its special OpenAPI handling;
retain `/api/v1/health` and its unauthenticated process-response semantics.
No dependency probes, authentication changes, or client changes. Hosted Compose
and developer instructions already use the canonical URL. HTTP tests must prove
the surviving response, removed-route 404 and OpenAPI absence; existing request
control tests retain their assertions using the canonical URL. Review focus is
consumer completeness and avoiding claims of dependency readiness. Consolidated
QA/docs review follows the bounded removal group before delivery readiness.

Expected later client adaptation: the MCP inventory test
`mcp_server/tests/test_task_operation_contract_drift.py` currently requires both
health aliases. It remains unchanged during this API phase; update it in the MCP
phase. This is not permission to skip that test or call assembled CI green.

Preparation-read removal discovery: the three obsolete routes are composed in
`api/routes/{contributor_reads,project_preparation_reads}.py` and corresponding
`api/deps/` modules. Their exclusive ART `preparation_reads.py` and CHECKERS
`selected_pre_submit_reads.py` adapters must be removed with their ports, current
AUTH catalogue entries and exclusive tests. Preserve retained SQL rows and
historical migration decoding. `public_pre_submission_results` is still used by
four current intake modules and must remain as the canonical PRE feedback
projection; do not delete its module blindly. Existing HTTP operation/assignment
reads are the supported replacement and must retain isolation/feedback proof.

Health group verification: the focused app/request-control run passed 61 tests;
its inventory test detected the expected route-count and digest change. After
updating only those inventory expectations for removal of `GET /health`, that
test passed separately. Authenticated route count/digest remain unchanged.
Markdown links, Commitrail validation, stale-review wording and whitespace checks
passed. This establishes the health edit only, not completion of the API plan.

## Preparation removal implementation boundary

Allowed: the two preparation routes and their dependency composition, contributor
read composition, ART preparation projection/DTOs and adapter, CHECKERS historical
list adapter/port, current AUTH action/resource mappings, affected backend tests,
scoped ownership/lane inventories and current documentation. No migrations or
stored-row deletion. Keep the existing PRE feedback projection (move it to
`artifacts/api/submission_feedback.py`) and retained CHECKERS row decoding: the
latter has explicit historical integrity proofs required by #708. Remove only
the exclusive pagination reader from that CHECKERS module, not the decoder.

Required proof: all three routes absent from HTTP/OpenAPI; current operation reads
retain feedback/ownership; retained decoding tests pass; no executable old AUTH
actions or unused projection remain. Remove tests of retired preparation lists
and projections; retain assignment snapshot, locked-term, submission concurrency,
PRE feedback, and historical custody checks. Security and QA/test-delta reviews
are required for this boundary before readiness. Client adaptations stay deferred.

The retained audit resource-type vocabulary deliberately still recognizes old
preparation evidence. Current ActionId entries, request types and dispatch maps
are removed, so these strings cannot authorize a new old-style read. They are
storage evidence identifiers, not compatibility APIs. Contributor foreign-owner
and revoked-grant HTTP assertions now target submission-operation reads, with
an owning-caller success control; they do not merely assert removed-route 404s.

Preparation removal review: focused security/architecture and QA/test-delta/CI
review independently confirmed exactly the four intended route removals,
unchanged retained-route authorization metadata and unchanged executable PRE
feedback projection. Hidden-route reintroduction probes detected every removed
route. Current-spec, permission-matrix and roadmap contradictions were repaired;
operation-read documentation now preserves both contributor and covering PM
authority. Focused API/checker/decoder tests passed (190); inventory/route/AUTH
checks passed (240 plus two exact inventory repairs replayed separately).
PostgreSQL isolation/revocation/migration execution remains pending, so this
boundary is not yet marked fully verified. Older POST-preparation paragraphs
in the linked operating manual, artifact spec, data model and ADR 0011 need
reconciliation in this delivery's canonical submission documentation pass.

## Self-profile field cleanup

Allowed files: `backend/app/modules/actors/schemas.py`,
`backend/tests/actors/test_self_api.py`,
`backend/tests/actors/test_issuer_profile.py`, `backend/tests/test_app.py`,
`docs/operations_roles_permissions.md`, `docs/roadmap_status.md` and this record.
Remove only the never-populated `project_role_grants` response field. Do not
change persisted grants, issuer email, editable display names, admin-role
projection, profile authorization or membership reads. Existing HTTP GET/PATCH
proof must assert absence; OpenAPI must omit the field. Project membership and
project-scoped authorization-context reads retain their existing truth. Risk is
low response-contract cleanup; QA/docs review joins the remaining removal batch.

## Configuration-only artifact readiness removal

Allowed: ART router/service/operator authority facts, AUTH artifact-operator
resource context/adapter, existing artifact authorization/API tests and signed
PostgreSQL operator tests, API inventory/removal tests, storage runbook/roadmap
and this record. Remove the static always-inactive readiness response, helper
and special selector. Retain the actual admission-usage read and its authority.
Current read facts require an exact UUID and project lineage; historical audit
identifiers remain retained. Move signed grant/revocation, late response rollback,
denial-audit failure and SQL permission-swap proofs to admission usage on an
existing project. Do not drop those proofs with the endpoint. No provider or
activation behavior changes. Verify HTTP absence, no static helper/fallback,
exact authority/audit and rollback through the surviving read. Security and
QA/test-delta review applies before readiness.

The first combined PostgreSQL attempt reached its unchanged 900-second bound
after 18 cases, with confirmed database cleanup. It is not a complete pass.
The command included three untouched source-cutover migration cases before the
two edited admission-history cases. Follow-up execution separates the affected
migration function from current contributor/Operator/profile HTTP proofs, with
the same bound, explicit verbose nodes and cleanup metadata. No test is skipped
and no CI timeout is changed. Readiness pure checks passed 32 cases; exact route
and protected-route fingerprints are updated only for that removed GET.


The two changed source-cutover PostgreSQL cases (ready and consumed) passed on
`a1a123cb9`; isolated database cleanup completed. They preserve retained row
facts and reject old admission consumption. The contributor read group is run
separately so untouched historical migration cases do not obscure its result.
The current operating manual's Submission Intake Checklist now describes the
raw-ZIP POST, durable 202 acknowledgement and exact operation read, rather than
the removed two-request preparation/admission workflow. Its wording is traced
to `artifact_submissions.py` and `SubmissionAcceptedResponse`/
`SubmissionOperationResponse`; it does not equate intake acceptance with final
contribution acceptance. Remaining deep storage/data-model chronology still
requires the planned reconciliation.

Focused removal review found that two Operator HTTP tests could accept an early
503 without reaching the intended failure. The repaired tests observe the real
staged allow/denial audit event in the request transaction, assert their injection
was reached, then check independent-session absence after rollback. The denial
case exercises real restaging before injecting failure. Its claim is rollback
before commit, not a failed SQL INSERT. Real PostgreSQL replay is required.

## Next batch: canonical error contract

Existing owners are `backend/app/core/api_controls.py` and `backend/app/main.py`;
retain their envelope and request/correlation handling. No application or backend
drill-script consumer reads the redundant top-level `detail`; the trace found 64
lookups in 16 backend test files. Those assertions protect distinct authorization,
validation, and transaction outcomes and must be replaced, not deleted wholesale.
MCP/CLI consumers remain a subsequent explicitly tracked contract dependency.

Allowed files for this batch: those two core owners, affected API dependencies
and routers that raise public errors, their existing schema classes and focused
HTTP tests (including the 16 direct consumers), the API documentation and this
record. No authorization order, policy evaluation, persistence or transaction
change is justified by an error-message repair.

Use typed bounded violations on the existing canonical error object, each with
an input path, stable code and plain corrective message. Preserve domain details
for their existing closed public projections. Standard validation messages come
from trusted error classifications, not arbitrary validator exception strings.
Paths may identify declared fields and bounded item positions; dictionary keys,
unknown field names and union diagnostic labels are not automatically trusted
schema fields. Tests must cover hostile field names as well as values, validator
exception text, non-finite values, deeply nested/many errors and secret headers.
Conditional rules need explicit owner-authored safe explanations. Concealed
resource/authorization responses stay indistinguishable.

Remove the secondary `detail` output and its compatibility parameters together,
including the hand-built OpenAPI validation schema. Known domain failure codes
must be surfaced by their owner through the canonical classification before old
secondary detail is removed; do not globally turn arbitrary exception strings
into public messages. Keep header/status/retry semantics and same-key uncertainty
guidance intact. Validate representative real HTTP read, mutation and bulk inputs,
not helper serialization alone. Security/architecture plan review precedes this
shared change; QA/test-delta checks cover migrated assertions and adversarial
input privacy. This section records the next bounded implementation, not a claim
that the error contract is already repaired.

Plan review identified two concrete migration traps to cover in that batch:

- TASK import diagnostics currently live only in secondary `detail`. Project
  malformed stored JSON through the same safe violation formatter using TASK's
  actual import-item schema, not the HTTP source-selector schema. Preserve typed
  conflict row indexes without exposing raw validator messages or arbitrary keys.
  Replace existing indexed-error assertions with real malformed/duplicate input
  HTTP proofs and a valid control. Audit owner-authored `str(exc)` messages too;
  an already canonical field is not automatically privacy-safe.
- TASK locked-context OpenAPI currently has a `oneOf` with inline `{error}` and
  `HTTPValidationError`. A single canonical envelope makes those overlap, so
  replace that union with one canonical response reference. Rewrite only the
  framework's exact obsolete validation references, remove orphan components,
  and give explicitly documented raw-ZIP error responses the same schema without
  losing their status descriptions or request/auth/retry headers. Check ordinary,
  locked-context and raw-ZIP error schemas against actual responses.

The safe validation projection is factored into
`backend/app/core/api_validation.py`, shared by the HTTP validation handler and
TASK's stored import parser. It contains only the typed violation and declared
schema projection; it is not a registry or alternate error envelope. Core's
existing API owner registration and its focused test module cover the helper.


Removal verification now includes both changed historical admission cases and
all 16 contributor-read cases (14 completed before the combined timeout; the two
remaining summary cases completed separately), plus signed self-profile reads
and changes. The Operator/profile group passed 13 cases and exposed a test-only
mistake: AUTH keeps this read's resource scope in its exact context digest, not
in direct audit resource columns. The corrected assertion passed separately;
it still verifies both missing-grant and revoked-grant exact context digests.
All completed isolated runs confirmed database cleanup. The combined timed-out
run is not relabeled as a passing complete invocation.

The shared error implementation removes secondary output, adds bounded typed
violations, retains TASK import indexes, and replaces the overlapping validation
OpenAPI branch. Core HTTP plus authentication checks passed 61 cases. Two
mutation probes confirmed that reflecting unknown/map keys or validator exception
messages makes the privacy regressions fail. Exact ownership registration covers
only the new shared helper; its neighbor/deletion negative tests pass. Owner
error mapping and remaining backend consumer assertions still require migration;
this is not a full API or assembled-client readiness claim. New real-storage
malformed-import/duplicate-key controls remain to execute.


Implementation review repairs: variadic tuple inputs now preserve exact item
indexes and declared child fields (including real PRE/POST attachment schemas);
`violations` and its truncation flag are required in OpenAPI to match every
serialized response. The actor-registry unavailable adapter now supplies one
explicit safe canonical message; its migrated test no longer asserts two
incompatible messages. Exact-payload authentication/rate-limit assertions are
also migrated, preserving denial, retry and header checks.

The real import-storage attempt corrected a plan assumption: ART's source upload
already parses TASK's document before verified storage, so malformed rows and
duplicate JSON keys cannot normally become committed verified sources. Do not
bypass that guard to satisfy the earlier proposed test. The HTTP source ingress
now uses the same typed projection against `TaskImportDocument`; its tests prove
the real first parser is reached, no provider put or Task effects occur, and a
valid upload subsequently reaches atomic Task creation. Exact external-ID
conflict projection passed against PostgreSQL/MinIO. The corrected malformed
input tests and actor-registry failure test require replay; the earlier failed
run cleaned its database and object namespace completely.

The rate-unavailability fixture implicitly loaded a configured local rate secret,
contradicting its missing-secret premise and attempting a real database connection.
It now explicitly supplies no secret and disables dotenv loading for that case;
the same 503, private-body and retry assertions pass (four parameter cases).
No production failure mapping or CI gate was weakened to accommodate the fixture.

The first-parser malformed-row and duplicate-JSON-key tests and the repaired actor
registry test passed on PostgreSQL/MinIO (three cases), with isolated cleanup.
Review found that duplicate external task IDs lost their specific correction at
ART ingress. The allowed shared HTTP helper `backend/app/api/task_import.py`
projects TASK's existing document errors for both ART ingress and TASK import;
it contains no storage or business logic. Its exact ownership registration and
the existing duplicate-ID upload regression cover the repair. The regression
must assert the exact field, code and safe guidance without reflecting the ID.

The error batch also permits TASK's existing service exception declarations and
raising call sites to carry closed public messages and declared missing-field
names. This is diagnostic-only: transition predicates, ordering, locks, audit,
replay and storage remain unchanged. Unknown exception text stays private.
Concealment tests now compare the canonical message/code rather than removed
secondary detail; their missing/foreign/denied requests and status checks remain.

The first-parser repeated-ID regression, three concealed ineligible-target
variants and conditional admin-grant negative/positive control all passed against
PostgreSQL/MinIO (five cases), with database and object cleanup confirmed. The
query scope variants now also assert the exact correction and no reflected UUID.
TASK diagnostic changes still require their focused storage/HTTP replay before
this batch can be considered verified.

Single and batch TASK errors share the permitted TASK transport helper
`backend/app/modules/tasks/http_errors.py`. Missing stored draft title/description
uses an explicit `task` resource path and instructs draft editing; it must not
mislabel those fields as properties of a screening request. Missing transition
reason remains a `body` path. Both transports preserve the same correction.

The TASK/AUTH focused storage replay passed eleven cases, including invalid
fields, active-guide refusal, single release reason, cursor rejection, corrupted
evidence privacy, query scope corrections and whole-batch rollback/recovery.
Review then distinguished stored-draft corrections from transition inputs and
found batch reason diagnostics were omitted. The shared TASK projection fixes
both; the strengthened affected cases need rerun. Generic missing-resource
classification is preserved, and replay conflict guidance now distinguishes
external-ID collision, changed inputs, pending operation and changed task state.
Four real HTTP projection cases verify those distinct instructions.

The strengthened TASK assertions passed five focused PostgreSQL cases, including
stored draft field paths, bulk reason correction with rollback/recovery, the
foreign-project lock regression and structured route errors; cleanup confirmed.
Focused source review found no remaining substantive TASK diagnostic finding.

The delivery branch was reconciled with #708 head
`bbe1446200cac1dba4db0731b613d97a76eb8938` while that PR remains open. Its changes
settle expired upload/PRE ownership, return a distinct durable PRE-timeout outcome,
and preserve source cleanup custody. The conflict resolution keeps both its new
deadline imports and the moved canonical PRE feedback decoder. Incoming MCP/CLI
changes belong to #708; this API repair still changes neither client relative to
that base. Earlier tests retain their original tree identity. The combined
raw-ZIP timeout/error path needs fresh verification before claiming reconciliation.

Fresh verification on the reconciled tree passed 64 cases: the actual raw-ZIP
PRE-timeout HTTP/replay/operation-read regression plus the shared API controls,
error-schema/privacy and TASK conflict instructions. PostgreSQL and MinIO cleanup
were confirmed. This verifies the affected intake/error composition, not the
remaining guide, Finance-selection, bulk publication or full journey work.

## Guide consolidation: manual-path proof before removals

Allowed first proof change: extend the existing manager-authored live-worker
case in `backend/tests/projects/guide_compilation/test_live_cutover_postgresql.py`
to request compilation and perform PRE approval, POST derivation/approval and
activation through existing public routes. Reuse existing real AUTH, image
registration and Finance publication fixtures. Preserve the malformed-rules
negative case. Document access and broker delivery remain explicitly controlled
in this focused test; the full API journey later must supply real artifact I/O.
This verifies that deleting standalone manual sufficiency/policy writes will not
remove the provider-free approval path. No lifecycle or authorization guard is
relaxed to obtain this proof.

The manager-authored public compilation/approval/activation proof passed both
valid and malformed cases on PostgreSQL, with controlled document/broker ports.
Guide removal allowed files: PROJECTS router, guide_mutation_router, schemas,
sufficiency_mutation_service/repository, submission_policy_mutation_service;
AUTH catalogue/action definitions/runtime/prepared action bindings; their exact
ownership/lane inventories and affected route, authorization and fixture tests.
Current guide docs and the backend API drill must follow the canonical path.
Keep the report-create DTO used by live worker projection, all retained report,
policy and receipt row models, and submission_policy_mutation_repository: PRE
approval shares its reservation namespace and must still conflict with old keys.
Remove four live action IDs only; keep RUN/DERIVE/APPROVE worker/manager actions
and historical audit/SQL vocabulary. Shared report/policy repository locks stay.

The removal also covers exact obsolete AUTH resource/parser branches in
`domain/prepared_submission_policy.py`, `domain/prepared_service.py`,
`domain/action_groups.py`, `domain/audit_targets.py`,
`domain/guide_manager_resources.py`, `domain/project_setup_finalization.py`,
`domain/guide_compilation_projections.py` and kernel matching. Canonical projection
RUN/DERIVE requests must carry their typed binding before authority locks; final
consumption and replay retain exact project/component/attempt/evidence checks.
Historical audit strings and the live PRE-approval resource identity remain.

On the in-progress removal working tree, eleven HTTP/guide PostgreSQL cases
passed, including method-aware absence of all four removed writes and valid/
malformed manager-authored activation; database cleanup confirmed. Fifty focused
projection tests passed after tightening the preparation marker guard. These
working-tree checks are provisional, not frozen-head or full-suite evidence.
Old manual-writer fixture/test reconciliation and inventory/docs remain pending;
shared replay storage tests must be retained under canonical approval inputs.

Retired manual report/create/update/ACK tests are removed only with those removed
writers. Their live replacements are canonical projection authority tests,
proposal approval/replay tests and the public manager-authored PostgreSQL proof.
The shared submission-policy replay repository tests remain, now using canonical
PRE approval facts; all 26 selected repository/catalogue cases passed. Exact
lane and ownership entries are updated, not replaced by broad exceptions.

The backend drill now obtains PRE and POST approval through the public manager
routes. The removed manual writer scenarios are replaced by denied approval
attempts and exact PRE receipt replay. The drill runs its scratch and model
session files under a private temporary directory. During verification an empty
image selection correctly returned indexed request-field errors before authority
evaluation. The drill now selects registered PRE and POST fixture images.

PM published-term discovery extends the existing CON published-selection read,
PROJECTS activation-context response and composition adapter. The repository
uses its existing exact project/version compensation reader to return the two
participant-visible rule summaries. Activation takes only the policy and version
IDs and revalidates them through the existing locked validation port. Tests
exercise publication, display, activation, retirement and replay across separate
Finance and manager sessions. A public HTTP run verified that Finance published ten FLOW points per accepted submission and unpaid reviews, the PM selected that version, and the contributor saw the locked terms after claim. Verification of award creation at acceptance remains pending.

Single-create source fields now come exclusively from the server. Historical
manual creation digests retain their original source defaults and v1 import
membership uses its fixed nine-field instruction projection. Individual creation
and the import parser share task instruction validation. Forty focused input and
schema tests passed, including explicit source-field rejection and UTC deadline
validation. Bulk upload now accepts a JSON object containing only the tasks array. A server-owned reservation and verified source feed the existing atomic draft creation. All 45 focused schema/input tests passed. Ten PostgreSQL/MinIO cases passed with cleanup, covering late transaction rollback, semantic conflicts before provider effects, exact file recovery with optional IDs and deadlines, unauthorized replay, concealed foreign reads and indexed validation. Concurrent requests and recovery after a lost provider acknowledgement remain under verification. The public guide-to-claim drill passed on the prior working tree. ZIP through final acceptance and contribution remains pending.

Draft editing now shares validated field types with creation and import. The
manager read advertises edit eligibility and an ETag. PATCH binds the edit and
precondition to the current manager decision and command receipt. Verification
caught a PostgreSQL constraint replacement that grouped two actions as a record:
a valid manual creation failed before the draft edit could run. The revised
migration extends the array with two scalar actions. The HTTP regression covers
creation as its control, editing, stale rejection and original receipt recovery.

The full source-storage group passed 15 of 16 cases on its first run, including
lost acknowledgement and byte integrity. A concurrent duplicate upload observed
another worker's unfinished verification and returned a retryable 503. The repair
waits briefly for committed progress without resending bytes. A fresh PostgreSQL/MinIO run passed the concurrent duplicate upload, indexed conflict, cross-manager collision, and draft edit/replay cases with cleanup confirmed.

PR #708 now supplies renewable POST lifetimes before the TASK bulk-input, draft-edit and publication migrations. Alembic resolves one head. A fresh PostgreSQL database upgraded through publication. Four PostgreSQL/MinIO HTTP cases passed with cleanup: single publication locks the approved context, both single and bulk retain optional criteria and exact replay, and a missing active guide leaves the entire batch unchanged. Eight receipt and response privacy cases passed. Four further PostgreSQL/MinIO tests passed with cleanup: invalid member indices preserve the entire batch, a late failure rolls back staged writes, exact publication replay survives a later claim under fresh authority, revocation denies replay, and concurrent identical requests serialize to one success. The shared request and manager contract suite passed 81 tests. Full public journey verification remains pending.

The exact assignment detail now owns the contributor's next action. Assignment
collection rows retain the assignment ID and status. Subsequent MCP/CLI work
must read detail before offering a submission or revision action. A PostgreSQL
HTTP regression verifies that a real failed first POST attempt routed to
remediation exposes `revise`. A synthetic successor without retry custody was
rejected by the reader during verification. Competing edits to an imported
draft also preserved the original batch receipt. The OpenAPI contract now
contains a validated project-manager grant example, and raw upload header
errors identify the specific header and correction without returning its value.

The HTTP drill on the reconciled branch passed through claim and assignment
detail with PostgreSQL/MinIO cleanup confirmed. The shared downstream artifact
fixture now calls atomic publication. Three PostgreSQL paused/exhausted revision
cases that previously stopped at the retired screening method passed after this
repair. The remote runner answered the application's authenticated, pinned
placement probe. The REST incident-summary drill uses the original upload key
for recovery and checks the accepted ZIP hash and exact awards against the
assignment terms. Its full run against the API candidate remains outstanding.

A real PostgreSQL edit/publication race passed in both lock orders. When the edit
wins, publication retains the edited title. When publication wins, the edit
returns a fresh authority denial with safe instructions; the task stays ready
with its original title. Concurrent identical publications also passed in the
same run. PostgreSQL and MinIO cleanup completed.

The HTTP journey verified missing-file PRE feedback, absence of a Submission,
and the ability to submit again. The next ZIP finalized. POST materialization
then failed, automatic retries ran, and the operation read reported
`operationally_stalled` with `post_submission_material_unavailable`. This
exercises the infrastructure-failure branch. Contributor remediation, accepted
contribution and default human-review routing still require independent HTTP
proof. The drill's database and object namespace were cleaned up.

The generated API inventory contains 125 operations. All declared a success
response and the shared request-error envelope. Twenty-eight lacked a purpose
description, including administrative grant issuance. Their owner routes now
explain when to use them; the OpenAPI inventory regression checks each route.

Operator artifact lists validate the UUID portion of a page cursor before
building the database predicate, after the authorized resource lookup. Malformed
cursors return a correction at `query.cursor`. The five Operator HTTP tests
passed, including valid continuations, invalid UUIDs, concealment and recovery.
The contribution export tests verify that changed filters, scopes, callers and
expired or malformed cursors retain their existing failure boundary. Invalid
date intervals now identify `query.recorded_before`. Two real PostgreSQL HTTP
tests for these filter and authorization cases passed.

Forward migration `0098_task_publication` is now proved against real PostgreSQL
in `backend/tests/migrations/test_task_publication.py` (`0097_task_draft_edit ->
0098_task_publication -> head`): a stored `screening` task migrates to
nonclaimable `draft` with all 18 locked context fields intact, `ready` tasks
and historical `project.task.screen` / `project.task.release` receipts and audit
evidence survive unchanged, post-0098 SQL guards reject `screening` status and
retained lock mutations against a real successor `v2` guide, manager detail
reports `can_edit=False`, `PATCH` returns `409`, submitter claim returns
concealed `403 permission_not_granted`, `/publish` preserves retained `v1`
stamps on the migrated task while binding an unlocked draft to `v2` with
`TaskPublished` audit custody, and the published task becomes claimable. The remaining retired `/screen` and `/release`
callers in `backend/tests/authorization/task_reads/` and
`backend/tests/tasks/test_task_import_batches.py` now use `/publish` and pass
against isolated PostgreSQL/MinIO (72 cases). The CI lane catalogue (61 tests),
behavior-ownership partition (`task_input.py` and
`incident_submission_api_drill.py`), module boundaries, and all deterministic
Agent Gates pass. Antigravity/Gemini dual-runtime rules and cost-tiered
impact-routed reviewer dispatch live under `.agents/rules/` and
`.agents/skills/antigravity-reviewer-dispatch/` without modifying `.codex/`.

### Coordinated delivery completion on `codex/api-contract-plan`

- **Guide setup consolidation & API contract hardening:** Consolidated `POST /api/v1/projects/{project_id}/guides/{guide_id}/setup` (`mode: "assistant" | "manager_authored"`) and removed `/requirements/compile`. Fixed `412`/`413`/`415` error envelopes, `TypedDict`/`@dataclass` validation path descent, `Idempotency-Key` enforcement on `POST /projects`, `ETag`/`If-Match` preconditions on policy mutations, `project_id: UUID` validation, structured `invalid_page_cursor` errors, optional policy decision payloads, and tightened schema bounds.
- **PR #724 single-use upload authorizations & MCP raw-ZIP cutover:** Added `POST /api/v1/tasks/{task_id}/submission-upload-authorizations` (`ActionId.SUBMISSION_UPLOAD_AUTHORIZE`), discriminated `Bearer` vs `SubmissionUpload` auth with atomic T1 single-use consumption and streamed byte/SHA-256 enforcement on `POST /api/v1/tasks/{task_id}/submissions`, and AUTH public contracts under `backend/app/modules/authorization/api/submission_upload_authorization.py`. Replaced MCP Base64 submission upload with `workstream_submission_upload_authorize` (`spec_mcp_submission_upload.md`).
- **CLI & MCP alignment:** Aligned `cli/` (fixed `whoami`, `violations`/`violations_truncated` rendering, strict-decoder updates, retired commands removed, added draft edit with `If-Match`, single/batch publish, and `guide setup-start --mode`) and `mcp_server/` (15 retired tools removed, `violations` propagation, draft edit/publish/batch publish added, `read_only_hint=True` on read tools, `max_response_bytes=524_288`, all contract snapshots and `canonical_sha256` hashes refreshed).
- **Runtime configuration cleanup & v0.1 migration squash:** Removed 8 dead config variables, collapsed duplicate auth/HTTP/S3/email toggles, and defaulted internal runtime profiles/budgets. Squashed 100 pre-launch migrations into `0001_v01_baseline` (dropping 6 dead pre-launch tables and 11 dead triggers; 136 -> 130 tables) followed linearly by `0002_submission_upload_auth`.
- **Optional Resend email notifications:** Added branded HTML + plaintext Resend templates for post-submission revision/rejection feedback (preserving strict `assignment_id`-only privacy), project role grants (`submitter`/`reviewer`), and admin role grants (`project_manager`, `finance_authority`, `operator`, `access_administrator`), wired through durable outbox / post-commit hooks and verified via live Resend delivery.
- **Verification on `codex/api-contract-plan`:** `behavior_ownership validate`, `module_boundaries validate`, `check_markdown_links`, `check_stale_workstream_wording`, `check_stale_authorization_docs`, `check_stale_artifact_contracts`, `reviewer_contracts`, `check_stale_review_contracts`, `ruff check`, `test_ci_lane_catalogue.py` + `test_api_controls.py` (129 passed), isolated real-Postgres `test_public_submission_upload_authorization.py` on `0001_v01_baseline -> 0002_submission_upload_auth` (4 passed), full `mcp_server` suite including live OpenAPI drift (935 passed), and full `cli` Go test suite all passed. Live microVM (`13.60.210.21`) and live OpenRouter setup-agent drills remain separate qualification tracks and are not claimed as part of this unit/integration gate.
