# Project Operating Manual

## Purpose

This manual defines how a project runs inside Workstream. It is the practical bridge between a project guide and daily work.
For the step-by-step Operator and Project Manager workflow to verify cached runner images, register PRE/POST checkers, bind `requirement_id` contracts, and pass readiness/activation gates, see the [Operator and Project Manager checker setup guide](operations_checker_setup_guide.md).

Every project has:

- active guide
- queue owner
- reviewer owner when human review is required
- guide source snapshot
- guide sufficiency report
- submission artifact policy
- effective project submission artifact policy hash
- generated project pre-submit checker policy
- post-submit checker policy
- review policy
- revision policy
- contribution policy and published versions
- review guard when human review is required
- lessons learned log

## Reading API errors

An unsuccessful request returns one `error` object with a stable `code`, a
plain-language `message`, `correlation_id`, `retryable`, and any operation-specific
`details`. Input mistakes also have bounded `violations`: each identifies a
`path`, a correction `code` and a `message`. For example,
`["body", "tasks", 2, "title"]` identifies the title of the third supplied task.
`violations_truncated=true` means correct the reported mistakes and validate again.
A path beginning with `task` identifies a stored draft field to edit; it is not
a field to add to the current transition request.
If a page reports an invalid cursor, repeat the first request without the cursor.
Continue with the cursor returned by that page and keep the filters, format and
limit the same. A contribution export date range includes `recorded_from` and
excludes `recorded_before`; the end must be later than the start.

Paths name declared fields and item positions. Unknown keys, arbitrary map keys,
input values and internal validator/provider messages are not echoed. An unknown
field is reported at its nearest declared container; compare that object with
the published request schema. Keep the correlation ID when asking an operator
for help. A concealed 404 does not distinguish a missing record from insufficient
authority. Retryability does not authorize repeating a write with a new key:
recover uncertain operations using their original idempotency key and supported
operation read.

## Project Setup Checklist

Target v0.1 checklist before releasing tasks. The
[capability ledger](roadmap_status.md) distinguishes delivered behavior from
remaining setup/activation work:

- project name and slug exist
- project guide metadata created with at least one ordinary-text task example and
  the complete PDF/DOCX/PPTX or UTF-8 Markdown (`.md`) document list
- every declared original uploaded to ArtifactStore/S3 using its returned document ID
- all declared originals have committed bytes, without triggering inference
- the exact-project Project Manager explicitly requests assistance through
  `POST /api/v1/projects/{project_id}/guides/{guide_id}/setup`, or submits uploaded
  manager rules through `POST /api/v1/projects/{project_id}/guides/{guide_id}/requirements/compile`
- project owner setup material captured
- latest project setup run visible through covered Project Manager or authorized
  Operator/Audit projection
- active ContributionPolicy configured with its current published version
- explicit `accepted_submission` and `completed_review` rules configured as
  compensated or unpaid
- allowed task types listed
- task source, description, acceptance, and rejection fields listed
- guide sufficiency report passed or warnings acknowledged by an authorized
  covered Project Manager
- complete unified proposal is available for Project Manager review and
  artifact/pre-submit approval; manual provenance cannot impersonate or edit
  agent-derived output
- effective project submission artifact policy hash persisted
- generated project pre-submit checker policy is created from the effective project submission artifact policy
- project pre-submit checker bundle hash persisted
- post-submit policy is projected from the same unified compilation after
  upstream approval; it triggers no second guide inference or work evaluation
- generated project post-submit checker policy compiled and all pre/post
  capability-gap dispositions resolved; explicit approved human-review
  requirements are valid non-gap classifications, not an automatic fallback
- compiled project post-submit checker policy attached with source/effective/pre-submit provenance
- current compiled project post-submit checker policy approved by an authorized
  covered Project Manager; a correction request supersedes and retains the
  compiled or already approved policy through a separate operation, preserving
  its evidence and requiring a new unified generation and separate reapproval
- review policy attached
- revision policy attached
- exact expected published, complete, binding-valid ContributionPolicyVersion
  validated against the active policy selector and bound atomically at guide
  activation
- reviewer pool assigned when locked `human_review_required=true`
- review guard created from the project guide when human review is required
- guide version marked active
- each task locks the guide snapshot, effective project submission artifact policy hash, and pre-submit checker bundle hash before entering `READY`

The existing versioned ReviewPolicy setting `human_review_required` defaults
true. False can activate with complete, explicitly approved PRE and POST image
attachments, including intentional empty lists, under the existing policy and
authority guards. Setup suggestions do not select review mode. The selected production
completion route uses the authorized FinalAcceptance/CON operation after passing
required checks; new economic effects require an Operator-authorized live REV
generation. Activation itself does not start REV or silently switch the setting
to true.
Make REV live before false-policy production completion. A known non-live refusal
before routing effects uses the shared OUTBOX bounded retry after rollback;
attempt exhaustion dead-letters and has no automatic reopening. Other uncertain
delivery failures remain UNKNOWN.

Guide creation freezes the declared document set internally; there is no separate
public source-snapshot creation step. The internal guide source snapshot freezes the declared document metadata and
the guide task-example hash/count commitment. While the guide is
still draft, an authorized covered Project Manager may attach or update review
and revision policy records after snapshot capture because those records are
activated as separate guide-policy context. Contribution policy is project-level
and independently published by its owning authority. Checker policy records are
generated by Workstream setup and exposed as generated setup output.

Publication never silently changes an active attempt. After a human
`needs_revision`, revision preparation compares the complete applicable active
guide and policy context and atomically rebases every changed valid component,
including the task-governing ContributionPolicyVersion, for the next attempt. The
completed ReviewLease and all prior history remain immutable.

Project setup operators inspect setup state through API endpoints, not direct
database queries. Project identity and the caller's self-authorization context
follow the exact local-grant rules below. The three setup-diagnostic and three
draft/effective-policy diagnostic GET endpoints are active under AUTH-11C1 and require a covered Project Manager,
scoped Audit Authority, or system Operator grant. They bind the exact project,
guide/version, child, and source snapshot. Issuer role claims and contributor
grants are non-authoritative for these reads:

- `GET /api/v1/projects/{project_id}` provides canonical project identity.
  Eligible administrative grants receive the full identity fields; an active
  exact-project Submitter or Reviewer grant receives only id,
  name, and status.
- `GET /api/v1/actors/me/authorization-context?project_id=...` reports only the
  caller's current local roles and active route-backed actions for that project.
- `GET /api/v1/projects/{project_id}/guides/{guide_id}/setup-runs/latest`
- `GET /api/v1/projects/{project_id}/guides/{guide_id}/sufficiency-reports`
- `GET /api/v1/projects/{project_id}/guides/{guide_id}/sufficiency-reports/{report_id}`
- `GET /api/v1/projects/{project_id}/guides/{guide_id}/submission-artifact-policies`
- `GET /api/v1/projects/{project_id}/guides/{guide_id}/submission-artifact-policies/{policy_id}`

The setup service creates the sufficiency report and draft artifact policy from
the requested guide compilation. The report identifies the document versions used.
The Project Manager can request suggestions or supply manager-authored rules
through the requirements compilation flow. In both cases the manager reviews
the proposal, selects the project checker images, and sends the proposal’s exact
warning hashes with PRE approval. POST approval and guide activation follow.

A ready compilation persists separate pre-submission and post-submission
suggestions and stops at a draft. Missing implementations do not block a
source-sufficient proposal or create a warning. Humans choose the external images
later during approval. An insufficient guide with an actual guide blocker or
blocking finding stops without draft policy projection.
Before an initial request reserves an attempt, the latest setup diagnostic
projects both `status` and `current_step` as `not_requested`. The guide-create
response and retained upload-custody row use `awaiting_documents`; that value
does not mean compilation is queued. Document readiness and compilation request
state are separate. Invalid task-example evidence can instead report
`setup_input_invalid`.
The latest setup diagnostic reflects durable invalid or unresolved provider
outcomes without rewriting setup evidence. An uncertain attempt is never
invoked again. Transport failures retry the same task and attempt. After bounded Celery retries
exhaust, Beat can reclaim stale queued deliveries with the same deterministic task
ID. Repair configuration or infrastructure, then allow that continuation to resume;
it cannot create a new provider attempt. Invalid, uncertain and finalized attempts
and retained attempts without runtime configuration are excluded from reclaim. Accepted
results resume persistence and projection without another model call.

POL-05B exposes complete-proposal review, pre-submission approval and setup-wide
correction using POL-05A operations and AUTH-12F4 Project Manager authority.
The manual artifact-policy approval route is removed. Warning acknowledgement
and correction creation do not invoke inference; explicit correction dispatch
starts the async successor. Operators must not invoke projectors directly or
rewrite retained attempt evidence.

AUTH-11C2 separately exposes current active-guide configuration through the
following endpoints:

- `GET /api/v1/projects/{project_id}/guides/{guide_id}/effective-submission-artifact-policy`
- `GET /api/v1/projects/{project_id}/guides/{guide_id}/pre-submit-checker-policy`
- `GET /api/v1/projects/{project_id}/active-guide`

They require covered Project Manager/Audit
Authority or system Operator authority. Finance, Access Administrator,
contributors, and services receive concealed denial. The active-guide response
excludes retired compensation configuration; contributor guide requirements
remain task-scoped through work-context and submission-requirements APIs.

The two collection routes return the newest 100 canonical rows. Use the exact
single-record route for an older retained report or policy identifier.

The active review/revision policy setup endpoints are:

- `PUT /api/v1/projects/{project_id}/guides/{guide_id}/review-policy`
- `PUT /api/v1/projects/{project_id}/guides/{guide_id}/revision-policy`

The latest setup run exposes bounded diagnostics and `finalized_compilation_id`.
Use that exact ID to read the complete source-cited PRE and POST suggestions
and findings through the manager flow below. POL-06B exposes separate
post-submit policy inspection, approval and correction with AUTH-12G authority.

The two policy `PUT` routes require a UUID `Idempotency-Key` and a quoted
`If-Match` value. Use `"no-current-policy"` for the first version and the quoted
opaque selector constructed from the returned policy ID, generation, and
canonical digest for a replacement. Remove the digest's `sha256:` prefix and
send `"<id>.<generation>.<policy_hash_without_sha256_prefix>"`. An authorized Project
Manager may attach review and revision policies in either order while the guide
is draft; activation remains blocked until both are complete.

Finance Authority administers the separate ContributionPolicy through these public
project-scoped routes under `/api/v1/projects/{project_id}/contribution-policies`:

| Operation | Route suffix |
|---|---|
| Recover current published/open draft selectors | `GET /current` |
| Read an exact policy, optionally selecting `version_id` | `GET /{policy_id}` |
| Create a draft with `name` | `POST /drafts` |
| Replace both contribution rules | `PUT /{policy_id}/versions/{version_id}` |
| Publish the complete draft | `POST /{policy_id}/versions/{version_id}/publication` |
| Retire the current publication | `POST /{policy_id}/versions/{version_id}/retirement` |

Each mutation takes exactly one UUID `Idempotency-Key`; publication and retirement
use an empty JSON object. Update supplies `rules`, with one `accepted_submission`
and one `completed_review` rule. Each rule explicitly chooses `unpaid` with no
definitions, or `compensated` with valid unit/binding definitions. An unpaid policy
requires no adapter binding. A compensated `project_points` definition needs
the project's active points unit and its active `project_points` adapter
binding. Neither has a public route: Finance Authority creates both through
internal commands (`contribution.compensation_unit.create` and
`compensation.adapter_binding.create`). The authenticated operator entrypoint
`backend/scripts/provision_project_points.py` supports configured Flow
authentication in local and hosted environments. Supply a private Finance token
file and an adapter actor already provisioned through the public Access
Administrator route. Each committed step and exact replay requires current
Finance authority; no caller-supplied actor UUID confers that authority. See
[the local agent loop guide](engineering/local-agent-loop.md#enable-project-points).
Public unit and binding administration remain pending, and money units cannot
be created yet.
The create command initializes the name for a new policy aggregate; a successor
draft retains that aggregate's name. Current discovery lets another Finance actor resume a saved draft without the
creator's receipt. Retired policies remain available through exact authorized
reads. Replay rechecks live authority and returns the original receipt; a changed
command under the same key conflicts. Manager checker approvals are separate and
do not confer Finance powers or publish this policy.

Complete guide activation now has one internal transaction that binds the exact
separate approvals, review/revision inputs and selected published contribution
policy. It supersedes the selected prior guide and activates a draft Project
atomically. AUTH-12H now supplies live authorization for an active Project Manager
with a grant scoped to that exact project. System-scoped managers, other roles and
services cannot activate. Replay requires current authority and returns the original
receipt. Managers read `activation_context` in the draft post-policy review package,
then POST those exact selections to `/api/v1/projects/{project_id}/guides/{guide_id}/activate`
with one UUID `Idempotency-Key`. Finance separately publishes ContributionPolicy;
the manager context shows the published version and its terms for accepted submissions
and completed reviews. Each rule shows unpaid status or the award instrument,
unit and quantity. Submit the two policy IDs when activating the guide. Missing selections remain
explicit and the read does not guarantee readiness. Retain the submitted body and
key for replay after activation or supersession; the draft read is not a replay
endpoint. Validation and serialization occur before effects and AUTH evidence commit.
An active-guide read requires
the committed binding; historical rows without that binding are unavailable.

Internal task/intake integrations now resolve that complete binding through one
PROJECTS context port. New work selects the active guide; frozen work keeps its
exact guide and approved policy identities after a successor is activated.
Retiring a contribution policy does not silently replace that binding. This is
an internal contract, not a new manager API. Screening now records that exact
contribution-policy version; claim and public admission-backed Submission creation retain it through
the assignment. Screening and release check that the installed pre/post policies
are supported; historical reads do not rerun availability. No superseded economic configuration is
required. Task display now comes from detached values supplied by PROJECTS,
including the exact historical guide after a successor activates. Draft task
creation still works before guide configuration. The public project task queues use separate authority and fixed fields:

- `GET /api/v1/projects/{project_id}/tasks/ready`: active exact-project Submitters
  discover unassigned ready work in an active project.
- `GET /api/v1/projects/{project_id}/tasks`: covering Project Managers inspect
  planning summaries in any retained project state.
- `GET /api/v1/operations/projects/{project_id}/tasks`: system Operators inspect
  only task/project IDs, status and timestamps.

Each page accepts `limit` 1–100 (default 50) and the returned opaque `cursor`.
Reuse the same project, route and limit for continuation. Every page rechecks
current authority; a cursor neither reserves work nor authorizes claim. Live
pages may lose a task when someone claims it. Unauthorized and absent projects
are concealed alike. Well-shaped invalid or forged cursors return 422 after
authorization and do not commit a successful queue decision. Request-shape
validation rejects cursors over 512 characters before endpoint authorization.
Contributors read task instructions at `GET /api/v1/tasks/{task_id}` and locked
requirements at `GET /api/v1/tasks/{task_id}/submission-requirements`. They need
an active same-project Submitter grant and ready unassigned work or their own
active assignment. Managers use `GET /api/v1/projects/{project_id}/tasks/{task_id}`
and its `/submission-requirements` route with a covering Manager grant.
Detail responses use `task_id`; neither detail response exposes policy/payment
bodies. Managers can inspect drafts, but requirements without locked policy
context return 422. Token roles and creator attribution supply no product authority.
ARCH-03B6 supplies distinct management, operational and
audit locked-context projections through one historical resolver. ARCH-03C6 exposes the three projections with distinct current grants. ARCH-03B7 supplies immutable contributor and manager
requirements from the original locked effective policy. Its separate manager read
and Contributor read are public through ARCH-03C5; both use the original locked
policy even after a newer guide is activated. ARCH-03B8 supplies the bounded Audit
Authority evidence projection, exposed publicly under exact authority by ARCH-03C7.
ARCH-03B9 supplies hidden exact-assignment invalidation,
AUTH-OUTBOX-02 supplies shared delivery, and ARCH-03C1 supplies exact reconciler
authority and decision-bound receipts. ARCH-03C2 delivers atomic producer
publication and first handler registration with enforced prefork topology.
Public manager activation and ARCH-03D hidden approved-guide intake are delivered.
Hidden exact post-submit input (ARCH-04B) is delivered with exact ARCH-04D2 service
authority. Hidden ARCH-04B2 output storage, recovery and verified binding are
delivered. ARCH-04C adds hidden durable execution and exact zero-slot reservations.
ARCH-04D2 supplies exact execution/finalization authority and durable receipts.
Output-file authority remains unavailable. B7 supplies hidden request delivery and
04E2-B supplies complete hidden authorized outcomes. B8 supplies hidden completion
delivery; PILOT-04 registers the selected request and completion handlers in
production composition. ARCH-02I-B exposes public ZIP preparation and admission-backed
initial/checker-remediation Submission creation. The bounded local public API
and Celery service drill starts from public guide inputs with recorded inference.
ARCH-04F4 supplies hidden reason-bound Operator retry of an exact terminal
checker infrastructure failure; it has no public retry route.

The intended unified flow uses one compilation result for sufficiency and
artifact/pre-submit/post-submit proposals. Once finalized, its `ProjectSetupRun`,
receipt, timestamps and output references are immutable. Approval cannot resume
that run, rewrite its result or invoke a second post-submit derivation agent.
Policy truth remains in the canonical versioned policy rows, not the setup
ledger. POL-04B owns live unified wiring; POL-05A/05B and POL-06A/06B own separate
append-only approval/projection/correction operations linked to that receipt.
Pre-submission approval is public through POL-05B; separate post-submit policy
approval is public through POL-06B.

An authorized Project Manager reviews the complete bounded proposal before
approval. Effective intake combines mandatory platform defaults with approved
project rules using the canonical CHECKERS compiler. Post-submit policy is a
separate deterministic projection of the approved human-selected POST
attachments. No contributor-work evaluator runs during setup or approval.

Inference drafts a private structured candidate, then checks coverage against the
originals in a fresh model context. Every draft, review and correction must pass
strict schema, canonical, owner-context and source validation. Every phase must
initially read every assigned original, including for blocked proposals; searches
alone do not establish that observation. At most two known-invalid-output
corrections per phase share the original attempt limits. Only the validated final review
can become a retained proposal; failed review never publishes the private draft.
This does not replace the PM's review of source coverage and the proposed checks'
observable evidence.

For every new PRE or POST suggestion, review `suggestion_id`, source citations
and `classification_rationale`. Its typed `check_specification` describes a
proposed evaluation method, inputs, ordered steps, pass conditions, coded work
findings, positive and negative examples, implementation needs and conditions
where no trustworthy evaluation is possible. PRE is intake work before
Submission creation. Background work and model evaluation belong to POST.
Automation by itself does not select POST.

| Specification field | Manager and engineering review question |
| --- | --- |
| `evaluation_method`, `classification_rationale` | Is the proposed way to observe the outcome suitable for its PRE or POST stage? |
| `inputs` | Are all required materials named and source-supported? Does engineering know which inputs its implementation must supply? |
| `check_steps`, `pass_conditions` | Can an implementer build the ordered evaluation and tell unambiguously when it passes? |
| `failure_findings` | Does each work failure have a stable code, level, condition and contributor-safe message? |
| `positive_tests`, `negative_tests` | Do representative successes and plausible failures discriminate the intended behavior, with negative cases tied to exact finding codes and verdicts? |
| `implementation_needs`, `inability_to_evaluate` | Are implementation needs explicit without claiming available infrastructure? Are non-work failures kept outside contributor verdicts? |

The proposal does not select an implementation or claim runtime availability.
PM and engineering decide which checks to implement. Engineering publishes
tested external images to ECR and registers their exact identities. During
approval, an authorized Project Manager supplies explicit
`pre_submit_attachments` and `post_submit_attachments` lists with non-secret
configuration. These phase choices need not correspond one-to-one to
suggestion IDs. Both lists must be present; explicit empty lists express valid
human intent. Suggestions impose no image-membership requirement. Workstream's
default covers only bounded ZIP safety, received-byte/manifest identity,
high-confidence secret detection and unchanged-work detection. Required files,
layout, project metadata and project-specific content rules still need project
checks even when the artifact policy records those rules.

The public exact-compilation review-package operation uses
`project.guide_compilation.review_package.read` (AUTH-12F4), requiring
`project.guide.manage` from a covered Project Manager. Operator/Audit diagnostic
authority does not grant access to the complete proposal. The separate implemented
`project.guide_compilation.correction.request` permits only the covered Project
Manager to correct the exact known terminal result. These are new object-scoped
contracts with AUTH-12F4 authorization; status-only setup reads do not
provide them. POL-05B supplies public wiring. AUTH-12G authorizes the separate exact
post-policy draft read exposed by POL-06B.

POL-06A implements deterministic post-submit projection, an exact complete draft
read, separate approval and correction custody. It uses the approved locked
POST attachments and saved result provenance without document access or inference.
POL-06B connects those operations to public manager APIs and a fixed-service
worker. Committed pre-submit approval schedules deterministic derivation. Only
the fixed setup service derives; an exact-project Project Manager reads, approves
or corrects. The current unified
proposal package displays proposed post-submit checks for manager inspection,
but does not approve a post-submit policy. The latest setup read exposes bounded
status and lineage pointers; it does not substitute for the authorized package.
A manager correction preserves finalized history and creates a successor setup
generation with bounded feedback. It never reopens a finalized run or activates
the guide. The successor's pre-submission proposal requires its own approval.
The initial prompt contains only assigned guide documents and task examples,
apart from trusted system instructions. On an explicit correction, both inference
phases additionally receive the PM's bounded written feedback and recheck the
originals. Correction custody verifies the exact predecessor and request but does
not send the predecessor body, registry metadata or image selections to the model.
Same-run output repair may receive bounded validation errors.
Write self-contained correction feedback: describe the requested change or quote
the relevant suggestion, rather than relying on a suggestion ID alone. The prior
proposal is not sent to the model.

Timeout or unknown provider acceptance is not a correctable finalized result.
It remains blocked without another call until the adapter supports verified
retrieval/resume/idempotent recovery of that same operation. A stored local
idempotency UUID does not establish provider support.

### Manager-authored guide rules

After uploading every declared original, the exact-project Project Manager calls
`POST /api/v1/projects/{project_id}/guides/{guide_id}/requirements/compile` to
select provider-free `manager_authored` compilation. This requires no global
runtime toggle. The Project Manager supplies the compilation result in a rules
document uploaded with the guide. Ordinary Markdown prose is not a rules object;
the complete original body must use the JSON format below.
The rules can come from a person, a deterministic generator or any AI tool
outside Workstream. Workstream treats them exactly like model output.
The rules document is an ordinary guide original, so every reader of the
locked guide, including contributors, can open it; keep internal notes out of
it. Manager-authored compilation makes no inference call and requires no provider
credentials for that attempt. All document reads
use the same isolated parser and exact source-access custody.

The runtime identifies the rules document by content, because guide manifests
carry no source filenames and JSON is not an admitted guide media type:

- Declare it as `text/markdown`. A label such as `manager-rules.md` helps people
  find it; the format is identified by its JSON content.
- Its whole UTF-8 body must be one JSON object whose `format` is
  `workstream.project_guide_rules.v1`.
- Exactly one guide document may match. None, two, or an invalid body ends the
  attempt as invalid output with failure code `schema_invalid` (or
  `unsafe_text` when prose fails the shared safe-text rule). Fix the rules and
  create a new guide version; the failed attempt is not retried.

The [Garden rules fixture](../examples/garden/manager-rules.md) accompanies the
[Garden guide](../examples/garden/guide.md). Retain the complete uploaded
original; changed rules require a new guide version, rather than inference
correction feedback. Both compilation paths retain current manager authority,
validation, separate phase approvals and activation.

Besides `format`, the object has exactly the result fields `status`,
`findings`, `submission_artifact_policy`, `requirements` and `setup_notes`.
Manager-authored and inferred output share this specification-only contract;
neither classifies human-review or project-management requirements. The
runtime adds `agent_name`, `agent_version` and `schema_version`. Each evidence
reference names a document by `"document"`: either its `sha256:` digest or its
manifest filename (`<source_item_id>.<extension>`), plus optional `start_page`,
`end_page` and `section`. The runtime resolves it to the exact source item and
document version, and also cites the rules document itself on every finding
and suggestion, so each item may carry at most 19 authored
references. A ready result must cite every other guide document at least once.

```json
{
  "format": "workstream.project_guide_rules.v1",
  "status": "draft_ready",
  "findings": [
    {
      "severity": "info",
      "code": "guide.ready",
      "message": "The guide states the deliverable and its review criteria.",
      "evidence_refs": [
        {"document": "sha256:<64 lowercase hex of guide.pdf>", "start_page": 1, "end_page": 2}
      ]
    }
  ],
  "submission_artifact_policy": {
    "maximum_file_size_bytes": 1000000,
    "maximum_package_size_bytes": 10000000,
    "required_artifacts": ["report.md"]
  },
  "requirements": [
    {
      "suggestion_id": "report_present",
      "statement": "The submitted package includes a root report file.",
      "stage": "pre_submit",
      "classification_rationale": "File presence is an intake check.",
      "check_specification": {
        "evaluation_method": "Inspect the submitted package structure.",
        "inputs": [{"input_id": "report", "kind": "relative_file", "relative_path": "report.md", "purpose": "Supplies the report."}],
        "check_steps": ["Require the root report to be a regular file."],
        "pass_conditions": ["The root report is a regular file."],
        "failure_findings": [{"code": "report_missing", "level": "error", "condition": "The root report is absent or not a regular file.", "message": "Provide the required report."}],
        "positive_tests": ["A root regular report passes."],
        "negative_tests": [{"name": "missing_report", "scenario": "The report is absent.", "expected_verdict": "failed", "expected_finding_codes": ["report_missing"]}],
        "implementation_needs": ["An implementation that can inspect submitted file type and location."],
        "inability_to_evaluate": [{"code": "material_unavailable", "condition": "The submitted file cannot be opened for inspection."}]
      },
      "evidence_refs": [{"document": "sha256:<64 lowercase hex of guide.pdf>", "section": "Report"}]
    }
  ],
  "setup_notes": []
}
```

New manager-authored results follow the same completeness rules as inferred
results: every source-cited PRE or POST suggestion has a `suggestion_id`, stage,
reason and complete `check_specification`. A missing implementation alone does
not create a guide blocker or warning. PM and engineering decide what to
implement; engineering pushes and registers exact external images. The
authorized Project Manager supplies explicit `pre_submit_attachments` and
`post_submit_attachments` lists with non-secret configuration during approval.
The attachment lists are independent of suggestion IDs. Empty lists are valid
human intent; the Workstream PRE default remains separate. Approval locks exact
image digest and configuration, and registration after proposal does not change
the proposal hash. Omitted or null phase lists reject; explicit empty lists are
complete human choices and suggestions impose no image-membership requirement.

Historical results remain byte- and hash-stable. Private retained-evidence readers
verify their original fields and hashes for existing locked policies without
synthesizing specifications. Current proposal reads and approvals accept the
current specification contract only; historical results cannot enter that path.

The runtime opens every assigned original once through the attempt's exact
document grant and records each read. It allocates no provider container or
file, so each read is recorded without a provider attachment; the database
accepts such a record only for an attempt whose stored provider is `none`, and
refuses provider allocations for such an attempt. The stored attempt
configuration shows `manager_authored` and `none`.

A correction request on a manager-authored proposal is refused with
`correction_unsupported` (409), because a correction reason cannot change rules
taken verbatim from the document. Upload revised rules in a new guide version
instead. A transient read, timeout or storage failure is not an uncertain
provider outcome for this runtime: the attempt returns from
`compilation_provider_uncertain` to `compilation_reserved` and the next delivery
retries it. Cancellation reopens the attempt before it propagates. A fence left
by a crashed process reopens on a later delivery once the run deadline
(`timeout_seconds` plus `cleanup_timeout_seconds`) has passed, and setup
continuation keeps such attempts eligible for redelivery. A retried run reuses
the read records of the failed run. The database allows the return only for an
attempt whose stored provider is `none`; hosted attempts keep the one-way
fence. The hosted prompt-size limit (`maximum_manifest_bytes`) does not apply,
because no prompt is built. Only the first
matching rules document stays parsed in memory; later matches are recorded as
duplicates without their bodies.

## v0.1 Quality Gates

### Project Activation Gate

A project cannot become active unless guide, immutable guide-source snapshot,
passed or acknowledged guide sufficiency report, approved submission artifact
policy, persisted effective project submission artifact policy hash, project
pre-submit checker bundle hash, approved project post-submit checker policy,
review policy, revision policy, and the current published version of the active
`ContributionPolicy`, with exactly one explicit compensated/unpaid rule
for each of `accepted_submission` and `completed_review` are present. Guide
policy activation and contribution-policy publication remain independently governed,
but project activation requires both. Compiled
post-submit setup output carries exact source/effective/pre-submit provenance,
but activation remains blocked until the current compiled policy is approved
through the separate approval operation (AUTH-12G authority and POL-06B public API). A correction request can supersede either a compiled or an
already approved policy while its setup is current. It preserves the original
body and receipts and requires a new unified generation and separate reapproval;
it does not satisfy activation. A task cannot enter `READY` until it also locks the guide
source snapshot id/hash, effective project submission artifact policy hash,
project pre-submit checker bundle hash, and approved provenance-matched project
post-submit checker policy reference.

### Task Screening Gate

The existing create, screen and release APIs use exact Project Manager authority.
Send one UUID `Idempotency-Key` for each command and retain it for lost-response
retries. Creating a draft does not require an active guide. Screening locks the
approved active guide; release validates those frozen policies and requires a
nonblank decision reason. A receipt does not preserve authority after revocation.
Task-state changes prevent stale replay; a newer guide does not replace the
policies already locked onto the task.

CP08 enforces the guide-bound ContributionPolicyVersion lock before `READY`
and carries it through TaskAssignment and Submission. ReviewLease propagation
remains planned. See [the capability ledger](roadmap_status.md) for delivered
boundaries and remaining work.

A task cannot move to `READY` until the task contract is complete, the guide
version is locked, submission artifact requirements are clear,
checker/review/revision policy versions and the guide-bound
ContributionPolicyVersion are locked, and a release decision is recorded. A
task cannot become `READY` without that policy lock. TaskAssignment and
Submission later carry it for the exact attempt. When canonical review admission
is delivered, ReviewLease must copy the immutable Submission stamp without
current-policy lookup.

After screening and release, contributors use
`GET /api/v1/tasks/{task_id}/work-context` for the locked guide and lifecycle
context and `GET /api/v1/tasks/{task_id}/submission-requirements` for the exact
artifact, evidence, storage, packaging, hash, and attestation requirements.
Covered Project Managers use
`GET /api/v1/projects/{project_id}/tasks/{task_id}/work-context` for their
canonical exact-project projection. Work context now returns separate contributor
and manager task facts, the exact historical guide, review/revision references
(`policy_id`, `generation`, `policy_hash`), and the locked
`contribution_policy_version_id`. It omits obsolete payment amounts and
submission/precheck flags. Contributor `lifecycle.next_actions` contains only
currently applicable claim hints; management has no contributor lifecycle.

Task detail and the embedded work-context task include
`pending_submission_operation`: either null or the authorized operation's
`operation_id` and `processing_stage`. This identifies work still receiving,
running PRE, awaiting finalization, or explicitly stalled during finalization.
While a revision awaits finalization, its predecessor remains in submission
history; it is not the pending revision. Finalization clears the pending field.
Task visibility and operation-read authority continue to govern these reads.
Executing a hint always rechecks authority. Locked policy provenance uses three
separate reads (all prefixed by `/api/v1`):

- Project Manager: `GET /projects/{project_id}/tasks/{task_id}/locked-context`,
  requiring a covering project/system Project Manager grant.
- Operator: `GET /operations/projects/{project_id}/tasks/{task_id}/locked-context`,
  requiring a system Operator grant.
- Audit Authority: `GET /audit/projects/{project_id}/tasks/{task_id}/locked-context`,
  requiring a covering project/system Audit Authority grant.

Management returns exact guide/policy references and the bounded post-submit
checker summary. Operator and Audit Authority return references only. All three
validate the task's original activation custody, including after guide replacement.
They require complete valid locked context in every task state; incomplete or
corrupt context returns 422. Missing, foreign-project and unauthorized reads
return the same 404. Caller token claims and task creation history do not
authorize these reads.
The old task-only locked-context route is removed.

### Bounded task history

`GET /audit/projects/{project_id}/tasks/{task_id}/evidence` requires a current
covering project/system Audit Authority grant. Project Manager, Operator, Finance
Authority, Access Administrator and Submitter roles alone cannot use it, even
where their permission catalogue contains `audit.read`.

The page contains only stored event identity/type, status transition, actor ID,
timestamp and validated assignment/authorization-decision references. Private
payloads, reasons, claims, external identities and policy bodies are excluded.
All task states, including an unbound draft, are inspectable. `limit` defaults to
50 (maximum 100). To continue, JSON-encode the returned `next_cursor` object into
the `cursor` query parameter. Each page checks current authority again; the
cursor is a position, not permission or an export snapshot. Wrong-project,
missing and unauthorized requests return 404; malformed cursors or invalid
stored evidence return sanitized 422. The old `/tasks/{task_id}/audit-events`
route is removed. Submission recovery retains its separate internal evidence reader.

### Submission Quality Gate — Current Boundary

Hidden durable post-submit execution and unfinished-attempt recovery use exact
input, execute and finalize authority. PILOT-04 registers selected production
request and completion delivery. Required checks run against the exact Submission
version and artifact hashes before a passing result routes to `review_pending`
under a true ReviewPolicy or the shared authorized FinalAcceptance under a false
ReviewPolicy. Contributor-correctable failures retain the exact remediation cause.
ARCH-04F4 provides a hidden, reason-bound `operations.checker.retry` command for
an exact current terminal `infrastructure_failed` run; it creates a new CHECKERS
generation through the existing request handler without changing the failed run.
There is no public checker-retry route. Infrastructure failure does not move a
Submission directly to human review.

External origin qualification and webhook drop notifications are future adapter concerns, not v0.1 gates.

## Task Release Checklist

This is the target release checklist, not an inventory of current runtime guards.
The contribution-policy lock described above is already enforced. Task-local
acceptance/rejection criteria are optional supplementary text; SCREEN and
RELEASE accept omission/null while retaining required title/description, guide
custody and policy locks.

Before moving a task to `READY`:

- task belongs to project
- active guide version attached
- nonblank task title and description exist
- acceptance requirements are defined by the project guide
- required output is explicit
- submission artifact requirements are clear
- the task has locked the guide-bound ContributionPolicyVersion, containing
  explicit submitter and reviewer rules, before entering `READY`
- deadline or review SLA is set
- skill tags are set
- screening/readiness gate passed
- task status snapshot created
- task creator has run the project ready gate

## Ready Gate

The complete gate below is the target v0.1 contract. Its contribution-policy
lock is already enforced, as noted in Task Screening Gate.

A task cannot move to `READY` just because it has text.

The ready gate confirms:

- guide version is active
- task fits project scope
- the guide-defined acceptance requirements are objective enough to review
- submission artifact requirements are clear
- the task has locked the guide-bound, complete, binding-valid
  `ContributionPolicyVersion`; either role rule may be explicitly unpaid
- known project failure modes have been checked
- task does not depend on private or prohibited source material

If the ready gate fails, the task remains `DRAFT`.

## Submission Intake Checklist

A contributor uploads the ZIP directly to
`POST /api/v1/tasks/{task_id}/submissions` with `Content-Type: application/zip`,
a UUID `Idempotency-Key` and the exact `X-Task-Assignment-Id`. Optional project
feedback uses `X-Submission-Feedback`. There is no preparation POST or subsequent
client-side admission-consumption step.

The request performs bounded intake and required PRE checks. A failed required
check returns HTTP 422 `pre_submission_checker_failed`, with ordered bounded
results in `error.details.results`; no Submission is created. Archive, capacity
and infrastructure failures have distinct error codes. A checker-remediation
replacement must satisfy the assignment's exact governed predecessor and terms;
live human-review revision remains a separate capability.

HTTP 202 acknowledges durable intake acceptance. Its `operation_id` and
`processing_stage_at_acceptance=finalization_pending` do **not** claim that POST
has passed or that the task has reached FinalAcceptance. The immutable Submission
and evaluation identifiers appear after durable finalization. Read
`GET /api/v1/tasks/{task_id}/submission-operations?operation_id=...` for current
progress, retained PRE feedback, identifiers and the governed outcome. The
alternative `idempotency_key` selector is scoped to the authenticated requester;
supply exactly one selector. An exact operation-ID read also supports a covering
Project Manager under fresh authority.

Before submitting:

- the task must be assigned to the caller under current project authority;
- the ZIP must satisfy the task's locked artifact requirements and archive limits;
- every project-required output/evidence file belongs inside that ZIP;
- Workstream default intake checks and the selected project PRE image must pass;
- an uncertain response must be reconciled through the original operation or an
  exact same-key retry, not a fresh submission that could duplicate effects.

Durable workers finalize accepted intake and dispatch POST against the exact
stored bytes and locked policy. POST findings provide evidence for governed
routing. Passing required checks reaches shared FinalAcceptance when the locked
policy does not require human review; otherwise the task waits for review.
Neither the upload acknowledgement nor an external checker owns that decision.
The removed standalone JSON precheck, manual checker-run dispatch and Submission
finalize-repair routes are not recovery interfaces.

Retained submission/checker inspection is available independently of execution.
The original contributor needs a current exact-project Submitter grant. A manager
uses the corresponding `/projects/{project_id}` route with a covering Project
Manager grant. Lists use `limit` (default25, maximum100) and `cursor`, returning
`items` and `next_cursor`; each page rechecks authority. Reassignment or a READY
task does not transfer somebody else's history. Management reads exclude artifact
locations, raw result metadata, identity claims and obsolete economic fields.

## Reviewer Simulation Gate

Before high-value or first-of-kind tasks are released, run a reviewer simulation:

- inspect task as if rejecting it
- identify likely blocker findings
- check whether acceptance criteria are atomic
- check whether evidence requirements are sufficient
- check whether the task can be reviewed without private explanation

The output is one of:

- ready
- needs revision before release
- reject-risk

## Review Checklist

Before review decision:

- read the Project Guide identity/version/activation sequence stamped on the
  exact leased Submission; no guide rebase occurs during review
- read locked guide acceptance requirements and any supplied task-local criteria
- inspect checker results
- inspect evidence
- inspect prior findings if resubmission
- write structured findings if not accepting

## Compensation Fulfillment Checklist

Before recording fulfillment:

- compensation award exists for a payable contribution
- contribution, beneficiary, frozen policy, instrument, unit, and quantity match
- explicit unpaid rules have no award and cannot be marked fulfilled
- external fulfillment reference is recorded
- fulfilled quantity matches the immutable award

## Lessons Learned Loop

Every repeated failure becomes one of:

- guide update
- checker update
- template update
- reviewer training note
- contribution policy update
- revision policy update
- task creator checklist update

Do not let repeated mistakes remain tribal knowledge.

If a lesson changes acceptance, review, revision, compensation, evidence, or
checker expectations, it must become the applicable guide, policy, template,
or checker update before it is enforced. Chat and Slack messages can announce
the change, but they are not the source of truth.

For human-review revision, Workstream compares the prior Submission's complete
stamped context with every applicable current guide and policy selector. Exact
component matches keep; every changed valid component rebases together; unsafe
context blocks. Task Context returns the frozen preparation, and the contributor
sees prior/next versions, direction, and change summary before resubmitting.

The planned review/revision surface remains unavailable until its owning REV
chunks, exact AUTH activations, and REV-13 joint release. Every valid decision
appends an immutable Review and reviewer contribution. Accept additionally
creates FinalAcceptance, which alone sources the submitter contribution.

Each lesson must have an action owner and one target:

- guide update
- checker update
- template update
- reviewer policy update
- revision policy update
- contribution policy update
- project manager training note

## Weekly Project Review

Review:

- task counts by status
- accepted work
- rejected work
- needs-revision reasons
- checker failures
- reviewer quality
- compensation pending fulfillment
- fulfilled compensation total
- lessons learned

Output:

- policy changes
- checker backlog
- guide amendments
- revision policy amendments
- contribution policy amendments
- project manager training notes


## Review, approve or correct a guide proposal

First upload every declared original. Upload stores custody only. Then call one
initial operation as a current human exact-project Project Manager, with a UUID
`Idempotency-Key` and no request body:

- `POST /api/v1/projects/{project_id}/guides/{guide_id}/setup` requests optional
  inference assistance using deployment-owned runtime settings.
- `POST /api/v1/projects/{project_id}/guides/{guide_id}/requirements/compile`
  compiles the uploaded manager-authored rules without a provider.

Both return 202 with `operation_id`, `setup_run_id`, `setup_generation` and
`status`. Preserve the key for replay; substituting another mode under the same
key conflicts. Neither route accepts model settings or a model catalogue.
Recovery republishes only committed explicit requests; it cannot create one
from upload readiness. PM feedback enters only an explicit inference correction.

Poll the existing guide setup status until `finalized_compilation_id` is present.
An invalid or uncertain provider outcome has no finalized proposal to approve or
correct; it cannot be restarted through correction. For a ready or blocked
finalized result, use this prefix:
`/api/v1/projects/{project_id}/guides/{guide_id}/compilations/{compilation_id}`.

| Method and suffix | Purpose |
|---|---|
| `GET /proposal` | Read both proposals, findings, suggestions and the exact target |
| `POST /pre-submission-approval` | Approve the displayed pre-submission target and warning acknowledgements |
| `POST /corrections` | Record feedback and allocate one successor without invoking the agent |
| `POST /corrections/{correction_operation_id}/dispatch` | Explicitly run that successor asynchronously |
| `GET /post-submission-policies/{policy_id}` | Inspect the complete derived policy, lineage and saved correction |
| `POST /post-submission-policies/{policy_id}/approval` | Separately approve that displayed policy |
| `POST /post-submission-policies/{policy_id}/corrections` | Request a unified successor from that policy |

All these operations require a current human Project Manager grant for the exact project.
Audit/Operator authority and a system-scoped manager grant do not grant proposal
access. The source pointer is not permission to read another project's proposal.

Approval and correction require exactly one UUID `Idempotency-Key` header.
Duplicate occurrences are rejected with 422, even when their values match. Copy the exact
`target` from the package into the request body; do not construct it from status
summaries. Pre-submission approval supplies explicit
`pre_submit_attachments` and `post_submit_attachments` lists selected by the
authorized manager, plus `acknowledged_warning_hashes` from that package and,
when replacing a prior approval, both prior approval identifiers. Correction
supplies a meaningful `reason`. The body has no second idempotency key. Dispatch
uses the committed correction operation ID for stable replay identity.

If the correction creation response is lost, an authorized replacement manager
can read `/api/v1/projects/{project_id}/guides/{guide_id}/setup-runs/latest`.
For a correction successor, that response supplies `correction_operation_id` and
`predecessor_compilation_id` together. Use the predecessor as `{compilation_id}`
in the dispatch prefix above, and the correction ID in its dispatch suffix.
A `correction_requested` successor waits for this explicit dispatch. Both pointers
remain available after dispatch and finalization; neither grants proposal access
or bypasses current Project Manager authority. Initial setups have neither pointer.

After pre-submission approval, poll `GET /proposal` for `post_submit_policy_id`.
A null ID means derivation has not produced a policy for that exact compilation.
The fixed setup worker derives from the approved locked POST attachments
without another model call.
Every 60 seconds, Beat scans committed approvals missing a derivation; bounded
pages progress past unavailable candidates. Broker failure leaves approval
committed and recoverable. No public derive endpoint or extra manager action is
needed. Current authority and exact upstream approval and attachment custody
are rechecked on every delivery. Stale custody requires a new approved
generation; recovery cannot relabel it.

Use the discovered policy ID with the three post-submission-policy suffixes.
Copy that read's `target` into the separate approval or correction body;
correction also includes `reason`. Both require exactly one UUID header key.
The read includes the complete canonical `policy`, `lifecycle_status`, `current`,
its approval operation ID and any canonical correction receipt. Dispatch uses
the shared predecessor-compilation route above, including after manager handoff.

Pre-submission approval atomically persists the existing artifact/effective/pre-submit chain.
It does not approve the post-submit policy or activate the guide, and makes no
model call. Correction leaves finalized history immutable. Dispatch commits its
request and queue intent before broker publication; failed publication remains
recoverable through the existing continuation scan. Repeating dispatch cannot
create another attempt or bypass the one-shot provider fence. Poll setup status
for completion; dispatch returns only the correction/setup identity and status.

Authority or selector failures are concealed as 404; stale targets, blocked
approval and conflicting replay are 409; malformed requests are 422; storage
unavailability is 503. Refresh the exact proposal before resolving a conflict.
