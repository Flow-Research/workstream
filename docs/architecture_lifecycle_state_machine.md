# Lifecycle State Machine

## Task States

Workstream v0.1 persists eight canonical PostgreSQL task statuses
(`backend/app/modules/tasks/models.py`). The locked `ReviewPolicy` selects the
post-check success path: `human_review_required=true` (default) admits passing
submissions into the human review queue (`review_pending`), while
`human_review_required=false` invokes the
[same shared acceptance operation](spec_review_lifecycle.md#finalacceptance)
after required post-submit checks pass. Both branches are implemented and proven
live on hosted AWS; see the [capability ledger](roadmap_status.md).

```text
draft
ready
in_progress
submitted
evaluation_pending
review_pending
needs_revision
accepted
```

Note: `SCREENING`, `CLAIMED`, `REJECTED`, and `CANCELLED` are **not** persisted
v0.1 task statuses:

- Unified `publish` validates locks and moves a task directly `draft -> ready`.
- `claim` starts work immediately (`ready -> in_progress`); voluntary `skip`
  returns an unsubmitted task `in_progress -> ready`.
- Human `reject` records `submissions.attempt_status = 'rejected'`, closes the
  assignment as `task_assignments.status = 'review_rejected'`, and returns the
  task to `ready` (`assigned_to = NULL`) so another eligible contributor can
  claim it.

Compensation projection state is separate from task status:

```text
delivery_status: pending_delivery | acknowledged_by_adapter
fulfillment_status: pending | failed | fulfilled
```

Explicitly unpaid contributions create no award and therefore no compensation
projection.

External adapter pipeline states such as `INGESTED`, `FILTERED`, `NORMALIZED`, and `ROUTED` are not v0.1 task lifecycle states. If source adapters are added later, they must normalize accepted external input into the canonical task lifecycle before contributors see it.

## State Definitions

### DRAFT

The task is being created or edited (`PATCH` with `If-Match`). It is not
available to contributors.

Required before leaving (`publish -> ready`):

- project selected and active approved guide present
- title and description present (task-local acceptance criteria are optional;
  the project guide supplies governed acceptance requirements)
- unified `publish` called by an authorized covered Project Manager with a
  nonblank decision reason, locking the active guide and policies atomically

### READY

The task is available for contributor claim.

Required before entering:

- task schema valid
- project guide active
- current GuideSourceSnapshot id/hash locked
- GuideSufficiencyReport passed or warnings acknowledged for that source snapshot
- SubmissionArtifactPolicy approved
- EffectiveProjectSubmissionArtifactPolicy hash persisted
- project PreSubmitCheckerPolicy persisted with a compiled bundle hash and locked to that effective project submission artifact policy hash
- task locked to GuideSourceSnapshot id/hash, EffectiveProjectSubmissionArtifactPolicy hash, and PreSubmitCheckerPolicy compiled bundle hash
- approved generated project PostSubmitCheckerPolicy with matching guide,
  source snapshot, effective project policy, and pre-submit checker provenance
  locked in the task context
- review policy present
- revision policy present
- guide version locked for this task
- `locked_contribution_policy_version_id` bound to the activated guide's
  same-project published, complete, binding-valid ContributionPolicyVersion
- source reference recorded when imported
- guide-defined acceptance requirements frozen and supplied task-local criteria
  retained; a controlled new guide/task context follows its
  owning policy/rebase path and never rewrites existing locked context

### IN_PROGRESS

An authorized Submitter claimed the `ready` task, atomically creating an active
`TaskAssignment` that inherits the task's immutable locked guide and
`locked_contribution_policy_version_id` (with explicit compensated or unpaid
rules). The contributor is actively working on the task and may either submit a
ZIP package or voluntarily `skip` the assignment back to `ready` before
submitting.

### SUBMITTED

The contributor submitted a packet.

Required before entering:

- submission summary
- package or output reference
- evidence items
- effective project submission artifact policy loaded
- generated project pre-submit checker policy executed
- no blocking pre-submit failures
- immutable submission version
- content hash for every uploaded artifact
- evidence references bound to submitted artifact hashes
- contributor attestation that the packet does not include prohibited or confidential material

Workstream assigns the immutable submission version server-side. The contributor does not provide submission version, evidence ids, checker results, checker run ids, or guide/policy versions.

### EVALUATION_PENDING

Automated checks are running inside the pre-review gate.

`pre_review_gate` is a checker phase and audit label, not a separate v0.1 task
status. The persisted task remains `evaluation_pending` until authorized routing
moves it to `review_pending` or, when another revision is permitted,
`needs_revision`. Final-attempt failure instead closes the exhausted assignment
and returns the Task to `ready`. Successful required checks under the locked
`human_review_required=false` policy reach `accepted` through the shared
acceptance operation. The current completion classifier cannot
emit `task_setup_blocked`; a manager-visible setup-fault hold remains future
safety work, as recorded in the [capability ledger](roadmap_status.md).

### REVIEW_PENDING

Automated checks passed or produced only non-blocking warnings. A human reviewer can now review the submission.

Required before entering:

- durable, final CheckerRun is current for the exact Submission version
- CheckerRun outcome is exactly `allow_review`
- CheckerRun references the same artifact hashes as the Submission packet
- no unresolved blocking checker failure is open under the locked post-submit
  checker policy

### NEEDS_REVISION

The contributor-facing state for fixable issues.

This state can be entered from:

- `EVALUATION_PENDING`, when automated checker results contain contributor-fixable blocking failures.
- `REVIEW_PENDING`, when a human reviewer records a `needs_revision` decision.

Required before entering:

- from `EVALUATION_PENDING`: checker run id, blocking checker results, contributor-visible messages, and suggested fixes
- from `REVIEW_PENDING`: immutable `needs_revision` Review, at least one
  unresolved blocking ReviewFinding, reviewer `completed_review` contribution,
  and any applicable reviewer award
- from `REVIEW_PENDING`: the same TaskAssignment remains `active`, with no
  FinalAcceptance or submitter contribution

In the planned human-Review path, before the contributor resumes, Workstream appends one
immutable Review-rooted RevisionContextPreparation in the same transaction that
enters `needs_revision`. It compares the complete prior stamped context with
the active applicable guide/source, submission/checker, review, revision,
task-execution, and submitter ContributionPolicy context. Exact component
matches keep; every changed valid component rebases together. Missing,
inconsistent, revoked, or unsafe context blocks the whole preparation for
Project Manager repair. Changed context atomically rebases the continuing Task
and TaskAssignment for the next submission attempt. The prior Submission,
completed Review, ReviewLease, contribution, and award do not change.
Checker-caused remediation uses a distinct TASK-owned `TaskRevisionPreparation`
rooted in its exact CheckerRun routing manifest. The same complete-context
comparison keeps, atomically rebases or blocks the next attempt. It creates no
Review, ReviewFinding, human-Review-rooted preparation, reviewer contribution,
or synthetic human actor. The corrected Submission links its immediate predecessor
and ART admission; ART evidence/admission and the TASK dispatch retain the exact
server-selected `checker_remediation_manifest_id` and AUTH receipts. That
manifest identifies the authorized predecessor CheckerRun. A later retry cannot
rewrite the committed cause or Submission lineage.

A revision context rebase never mutates the prior submitted attempt or
completed contribution/award. It prepares and stamps only the next attempt. The
contributor and reviewer must see prior and next versions and the complete
guide/policy change summary.

### ACCEPTED

The submission is accepted.

Required before entering:

- authorized human accept when the locked ReviewPolicy requires human review,
  otherwise authorized TASK routing of exact current required-check success
- no unresolved blocking checker failure under the locked post-submit checker policy
- evidence present
- reviewer cited evidence and no unresolved blocking prior ReviewFinding on
  the human branch; no unresolved requirement for human judgment on false
- applicable submitter compensation evaluated from the TaskAssignment-frozen
  contribution policy

Required side effects:

- reviewer `completed_review` contribution only when an actual Review exists
- one immutable FinalAcceptance with exclusive human Review or TASK routing
  manifest provenance, exact versioned Submission, task, submitter, originating
  AUTH actor/event and locked ReviewPolicy
- submitter `accepted_submission` contribution created from FinalAcceptance,
  the exact TaskAssignment, frozen policy lineage, and artifact hash; it is not
  inferred directly from Review.decision
- applicable awards created independently from the reviewer and submitter
  contribution records
- reputation projection remains deferred

Task `accepted`, assignment `completed`, acceptance, submitter contribution,
applicable awards, audit and outbox commit atomically for either trigger. False
creates no Review/ReviewLease or reviewer award and never enters REVIEW_PENDING.

### Human Rejection Outcome (Returns Task To `ready`)

When a human Reviewer records `reject`:

- a bounded human rejection reason is recorded on the immutable `Review`
- reviewer `completed_review` contribution and any applicable reviewer award are
  committed atomically
- `submissions.attempt_status` is recorded as `rejected`
- `task_assignments.status` is closed as `review_rejected`
- `workstream_tasks.status` returns to `ready` (`assigned_to = NULL`) so another
  eligible contributor can claim a fresh assignment
- no `FinalAcceptance` or submitter `accepted_submission` contribution is created

Revision exhaustion and revision-deadline expiry also retain immutable evidence,
close the assignment, and return the task to `ready` without fabricating a
`Review` or contribution.

## Allowed Transitions

```text
draft -> ready (unified publish with locked guide and policies)
ready -> in_progress (contributor claim)
in_progress -> ready (voluntary contributor skip before submission)
in_progress -> submitted (single-request ZIP / MCP upload auth after passing PRE)
submitted -> evaluation_pending (durable POST evaluation dispatch)
evaluation_pending -> review_pending (required POST passed; human_review_required=true)
evaluation_pending -> accepted (required POST passed; human_review_required=false shared FinalAcceptance)
evaluation_pending -> needs_revision (required POST failed; revisions remaining)
evaluation_pending -> ready (required POST failed; revisions exhausted)
review_pending -> accepted (human accept + shared FinalAcceptance)
review_pending -> needs_revision (human needs_revision + blocking finding)
review_pending -> ready (human reject: attempt_status=rejected, assignment=review_rejected)
needs_revision -> submitted (contributor v2+ resubmission passing PRE)
needs_revision -> ready (durable revision-deadline expiry and assignment release)
```

## Forbidden Transitions

No administrative or recovery grant authorizes these transitions:

- `EVALUATION_PENDING -> REVIEW_PENDING` without a durable, final, current CheckerRun
  whose outcome is exactly `allow_review`, whose Submission version is exact,
  and whose artifact binding is verified
- `REVIEW_PENDING -> ACCEPTED` without review decision
- `REVIEW_PENDING -> ACCEPTED` without Review, FinalAcceptance, and both required contribution-source checks
- `NEEDS_REVISION -> ACCEPTED` directly; a replacement Submission must pass
  checking and its locked policy's acceptance route
- `EVALUATION_PENDING -> ACCEPTED` with true policy, stale/incomplete check
  evidence, unavailable authority or missing shared acceptance/contribution effects
- `SUBMITTED -> ACCEPTED` directly
- `SUBMITTED -> NEEDS_REVISION` directly without the persisted
  `EVALUATION_PENDING` CheckerRun outcome
- any transition based on artifacts whose hashes differ from the checker run
- compensation projection `pending -> fulfilled` without an immutable payable
  award and fulfillment receipt
- compensation exposure without a contribution record and frozen policy
- adjudication, appeal, acceptance replacement, or reopen transition in v0.1
- fulfillment without an external reference

## Submission Versioning

Each task can have multiple submissions.

```text
submission v1 -> needs revision
submission v2 -> review pending
submission v2 -> accepted
```

Each resubmission must link to the prior submission it supersedes.

Each submitted version keeps its own stamped guide and policy context. A later
checker or human revision may rebase every changed valid component to the complete current
applicable context. The immutable preparation records that next-attempt context
and never rewrites an earlier Submission, Review, contribution, or award.

The task's locked project RevisionPolicy supplies the required cap N>=0. Each
assignment starts at round 0, with at most revisions 1 through N. Final-attempt
failure records exhaustion, closes the assignment and returns TASK to `READY`
immediately, without another window. A failure with a revision remaining freezes
its complete next context and a PostgreSQL-time allowance. Setup blocks pause
it and publish PM attention; repair resumes only the remainder. Only committed
immutable resubmission ends the opportunity. Timeout records a distinct rejection
and also releases the task to `READY`, atomically with AUTH/audit/outbox evidence.
Any eligible contributor, including the previous claimant, can start a new
assignment at round 0; no contributor-count limit applies. Neither rejection
creates economic facts. Human Review integration remains #554 work under the
same intended policy. Stale jobs cannot release newer work.

A checker coverage return (`needs_revision` with `checker_coverage_incomplete`,
used when no failed member exists and the locked ReviewPolicy does not require
human review) spends no round and never exhausts, so the next attempt keeps its
current round; under a true ReviewPolicy the same gap goes to `review_pending`
instead. A genuine failure accompanied by a coverage finding spends a round and
exhausts normally. A coverage return whose immediate predecessor was also a
coverage return keeps that first return's window.

## Revision Replay

After a human Review enters NEEDS_REVISION, the next submission must include one
immutable response for each unresolved blocking finding:

```text
ReviewFinding A -> SubmissionFindingResponse X -> evidence Y
ReviewFinding B -> SubmissionFindingResponse Z -> evidence W
```

The later Review appends one FindingResolution for each required prior finding:

- resolved
- unresolved
- not_applicable

## Audit Requirements

Every transition records:

- task id
- old state
- new state
- actor
- timestamp
- reason
- related submission or review
- related guide version
- related artifact hashes when the transition depends on submitted files
- matched permission/grant and authority-event id when a registered recovery
  operation participated

No lifecycle change happens silently.

Compensation-award and fulfillment transitions are recorded in their own
records and audit events, not as task lifecycle states.

## Anti-Bypass Rules

- Contributors cannot edit a submitted packet in place. They must create a new submission version.
- Reviewers cannot accept a submission whose checker run belongs to a different submission version.
- Registered recovery cannot erase failed checker results, rejected reviews, or
  prior submissions.
- Guide edits do not retroactively change active tasks; an owning policy/rebase
  path records affected tasks, context, actor authority, and reason.
- A task with disputed evidence, suspected copied material, or compensation conflict
  cannot be accepted until the issue is resolved through its owning review,
  rejection, revision, or compensation-dispute behavior. Authorization recovery does
  not create a product resolution.
