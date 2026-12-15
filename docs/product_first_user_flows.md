# First User Flows

## Status

Both locked `ReviewPolicy` branches (`human_review_required=true` default human
review and `human_review_required=false` automatic acceptance) are implemented
across the backend API, durable Celery workers, Go CLI, and MCP server. Hosted
AWS drills cover `human_review_required=false`
([WS-SUBMIT-001/OVERVIEW.md](../.commitrail/initiatives/WS-SUBMIT-001/OVERVIEW.md))
and the `human_review_required=true` public API two-actor `needs_revision -> v2 -> accept`
flow ([WS-REV-001/OVERVIEW.md](../.commitrail/initiatives/WS-REV-001/OVERVIEW.md),
commit `35813bb549bf`); `reject -> ready`, deadline expiry, CLI, and MCP review
paths are verified in local PostgreSQL tests. Use the
[capability ledger](roadmap_status.md) for current delivered capabilities and
remaining v0.1 release gates.

The detailed review flow below describes `human_review_required=true`. When a
project configures `human_review_required=false`, passing required post-submit
checks invokes the same
[shared acceptance contract](spec_review_lifecycle.md#finalacceptance) directly,
without human queues, leases, `Review` rows, or reviewer contributions.

The first user flows prove that Workstream can run real work from intake to acceptance. These flows come before any advanced routing or settlement.

## Flow 1: Project Manager Creates A Project

A Project Manager runs guide setup (`mode: "assistant"` or
`mode: "manager_authored"`), reviews/approves the pre-submission and
post-submission proposals with exact registered project image bindings
(`min=1, max=1` per phase), configures review/revision policies, ensures a
published `ContributionPolicyVersion` exists, and activates the guide:

1. A system-scoped Project Manager creates the project.
2. Project owner provides open-ended guide material and business terms.
3. An authorized covered Project Manager adds guide metadata with at least one
   ordinary-text task example in PostgreSQL and uploads the assigned
   PDF/DOCX/PPTX or UTF-8 Markdown (`.md`) guide originals to ArtifactStore/S3.
4. Once ART commits every assigned original guide document, the exact-project
   Project Manager explicitly calls
   `POST /api/v1/projects/{project_id}/guides/{guide_id}/setup` with
   `mode: "assistant"` (for configured model assistance) or
   `mode: "manager_authored"` (for uploaded manager-authored rules without model
   inference). Upload alone invokes no inference.
5. One unified compilation assesses sufficiency and proposes artifact,
   pre-submission and post-submission policy components from the exact guide
   and task examples, or validates the uploaded manager rules without inference.
   Runtime/provider profiles belong to deployment composition, not public input.
6. Blocking sufficiency gaps stop the setup pipeline and create clarification requests for the project owner.
7. An authorized covered Project Manager acknowledges non-blocking sufficiency warnings.
8. Workstream finalizes the exact compilation and its permitted projections.
   The finalized setup run and receipt remain immutable; no second derivation
   agent runs to fill the post-submit component.
9. An authorized covered Project Manager reviews and approves the derived submission artifact policy.
10. Workstream persists the effective project submission artifact policy hash.
11. Workstream compiles, persists, and locks the project `PreSubmitCheckerPolicy`.
12. A separate operation deterministically projects and compiles the post-submit
    component from that same unified result; it does not execute a checker.
13. An authorized covered Project Manager approves the current compiled
    post-submit checker policy.
14. A manager may correct a compiled or already approved policy while its setup
    remains current. Workstream supersedes it and preserves its body/hash and
    immutable attributed receipts. Correction creates the existing unified
    successor with bounded feedback; it never resumes the finalized run or
    retries an uncertain provider operation. The successor needs fresh upstream
    approval, deterministic post-policy projection and separate approval. Its
    canonical policy hash may be unchanged; its generation and approval custody
    are new. Correction does not satisfy activation.
15. An authorized covered Project Manager enables review policy.
16. An authorized covered Project Manager enables revision policy.
17. A covering Project Manager or Finance Authority publishes the
    `ContributionPolicy` version selected by the active policy, with explicit
    submitter and reviewer compensated/unpaid rules (compensation unit and
    adapter-binding administration remain Finance-only).
18. Project becomes active.

Acceptance:

- Project cannot become active without guide, immutable guide source snapshot,
  passed or acknowledged guide sufficiency report for that immutable guide
  source snapshot, submission artifact policy, effective project submission
  artifact policy hash, project pre-submit checker bundle hash, an approved
  current compiled project post-submit checker policy with matching guide,
  source snapshot, effective project policy, and pre-submit checker provenance,
  review policy, revision policy, and the current published version of the active
  `ContributionPolicy` containing exactly one explicit
  compensated/unpaid rule for each of `accepted_submission` and
  `completed_review`.
- Guide-policy activation and contribution-policy publication are independently
  governed. Project activation requires both to be complete and binds the
  exact published version. Task readiness locks it; `TaskAssignment` copies the
  task lock, Submission stamps the attempt version, and `ReviewLease` copies
  the Submission stamp without policy selection.
- Normal setup starts from guide/source capture and one authorized compilation
  request, not separate requests for sufficiency and each policy derivation.
- Pre/post capability-gap dispositions remain visible in a warning-ready draft
  and block activation until a corrected compilation binds registered
  implementations. Only a genuine guide blocker or blocking finding prevents
  draft projection. Explicit approved `human_review` requirements remain valid,
  but unsupported checks are never silently relabelled. An uncertain provider
  outcome stays blocked without a fresh call until same-operation recovery is
  supported.
- Submission artifact policy is Workstream-derived and approved by an
  authorized covered Project Manager; project owners do not author or approve
  the machine policy schema directly.
- This flow uses unified compilation and its deterministic verified-report
  projection. Manual reports and policies retain separate diagnostic/manual
  provenance and cannot replace or satisfy unified compilation evidence.
- Submission artifact, checker, review, and revision policies are visible on the
  project page; contribution policy/version is an independently governed
  project record.

## Flow 2: Project Manager Creates And Publishes A Task

1. A covered Project Manager selects the active project.
2. The Project Manager creates a `draft` task (individually or via inline JSON
   batch import of `1..500` tasks) with title and description, plus any
   applicable source reference, task-local acceptance/rejection criteria,
   deadline, and difficulty. Task-local criteria are optional supplementary text;
   the project guide supplies governed acceptance requirements.
3. Optional draft edits use `PATCH` with optimistic concurrency (`If-Match`).
4. The Project Manager invokes unified `publish` (single task or batch) with a
   nonblank decision reason. Workstream locks the guide source snapshot id/hash,
   effective project submission artifact policy hash, project pre-submit checker
   bundle hash, approved provenance-matched project post-submit checker policy,
   review policy, revision policy, and published `ContributionPolicyVersion`,
   and transitions the task directly from `draft` to `ready`.

Acceptance:

- Blank title/description or missing active-guide / locked-policy custody blocks
  `publish`.
- Omitted/null task-local acceptance criteria do not block `publish`; this does
  not waive the locked guide or its approved policies.
- Task shows project guide, required artifacts, generated project pre-submit
  checker policy summary, permission-appropriate post-submit checker policy
  summary, review policy, and revision policy. After claim (`ready ->
  in_progress`), the contributor sees the Assignment-frozen submitter
  compensation terms.

## Flow 3: Contributor Submits Work

1. Contributor claims a `ready` task (`ready -> in_progress`) and opens the
   assigned task (or voluntarily skips it back to `ready` before submission).
2. Contributor bundles every required output and evidence file into one outer
   ZIP archive.
3. Contributor submits the raw ZIP directly through
   `POST /api/v1/tasks/{task_id}/submissions` (API/CLI) or obtains a single-use
   500 MiB Workstream upload token via
   `POST /api/v1/tasks/{task_id}/submission-upload-authorizations` (MCP) and
   streams the ZIP over HTTPS to `POST /api/v1/tasks/{task_id}/submissions`
   (Workstream owns all object storage).
4. During `POST /api/v1/tasks/{task_id}/submissions`, Workstream runs
   one-session pre-submission intake checks: Workstream's default PRE intake
   plus the task-locked project PRE image (`min=1, max=1`).
5. Failure returns actionable intake feedback and creates **no `Submission`**.
6. On passing PRE, Workstream accepts the intake atomically and returns HTTP
   `202` with an `operation_id`, `task_status_at_acceptance: evaluation_pending`,
   and `processing_stage_at_acceptance: finalization_pending` (no `submission_id`
   exists yet). Clients inspect operation progress via
   `GET /api/v1/tasks/{task_id}/submission-operations/{operation_id}`.
7. Asynchronous T5 finalization verifies the stored object in `ArtifactStore`,
   commits the immutable `Submission` and `submission_id`, and dispatches
   durable POST evaluation.

Acceptance:

- Submission cannot be created when blocking pre-submit checks fail.
- Blocking pre-submit failures are not review decisions and never return `accept`, `needs_revision`, or `reject`.
- Submission cannot be created without required artifacts, evidence references, hashes, and contributor attestation defined by the locked project pre-submit checker policy.
- Submission packet is immutable after checks start.

## Flow 4: Automated Checks Run

1. Checker runner validates the submission-stamped locked `PostSubmitCheckerPolicy` id/version/hash/body.
2. Runner executes enabled checks from that locked policy body.
3. Results are saved with `passed`, `warning`, or `failed`, plus severity, message, and evidence.
4. Contributor-fixable checker failures route the Task to `NEEDS_REVISION` only
   when another revision is allowed by the locked project RevisionPolicy.
   Failure of the final allowed attempt records rejection, closes the Assignment
   as `revision_exhausted`, and returns the Task to `ready` atomically, without a
   revision preparation or deadline. Both outcomes retain `CheckerResult`
   lineage and create no Review or reviewer contribution.
5. A manager-visible hold for setup faults is planned safety work, not a
   current route: the selected completion classifier cannot emit
   `task_setup_blocked`. It is not a prerequisite for this first journey.
6. For locked `human_review_required=true`, only a durable, final, current `CheckerRun` outcome of `allow_review` admits
   the exact immutable Submission with verified binding facts and moves the
   Task to `REVIEW_PENDING`.

Acceptance:

- A retry, superseded run, different Submission, non-final result, or outcome
  other than `allow_review` cannot admit human review.
- Warnings remain visible to reviewer.
- Every checker result is timestamped.

## Flow 5: Reviewer Reviews Submission

This flow and its downstream human-review/revision effects apply only to the
human-required branch, not a project with locked false.

1. Reviewer current work returns an active lease, one server-selected offer, or none.
2. Reviewer claims the offer and receives the exact ReviewPacketManifest.
3. Reviewer reads the leased Submission's stamped guide context, evidence, and checker results.
4. Reviewer enters immutable blocking/advisory findings where applicable.
5. Reviewer selects accept, needs_revision, or reject.
6. Workstream atomically appends Review history, consumes the lease, closes the
   queue entry, and runs the CON reviewer operation for `completed_review`.
7. For `accept`, REV then creates internal FinalAcceptance, applies accepted
   Task and completed Assignment effects, and runs the CON submitter operation
   for `accepted_submission` from that fact.

Acceptance:

- Review cannot be submitted without a decision.
- needs_revision requires at least one blocking finding; reject requires a
  bounded human reason and may include findings.
- the leased Submission must retain its exact durable, final, current
  `allow_review` CheckerRun admission and verified binding facts.
- Every valid human decision has exactly one reviewer contribution.
- Accept sets Task `accepted`, Assignment `completed`, and has exactly one
  FinalAcceptance and one submitter contribution.
- Needs revision sets Task `needs_revision`, keeps Assignment `active`, and has
  neither FinalAcceptance nor submitter contribution.
- Reject records `submissions.attempt_status = 'rejected'`
  (`status_reason = 'human_review_rejected'`) with a bounded human reason,
  closes `task_assignments.status = 'review_rejected'`, returns the task to
  `ready` (`assigned_to = NULL`) for re-claim, changes no grant or unrelated
  task, and has neither `FinalAcceptance` nor submitter contribution.
- FinalAcceptance has no manual API/action and no adjudication/reopen path.
- Only accept has a submitter contribution.

## Flow 6: Human Review Revision Replay

1. Contributor opens a needs-revision task rooted in an immutable
   `Review(needs_revision)`.
2. Workstream prepares immutable context from every applicable currently active
   Project Guide and policy selector.
3. Exact prior component matches keep; every changed valid component rebases
   together; unsafe context blocks the whole preparation.
4. Contributor sees the frozen preparation and each unresolved blocking finding.
5. Contributor appends one SubmissionFindingResponse and optional evidence per required finding.
6. Contributor resubmits.
7. Checkers rerun.
8. Reviewer appends one FindingResolution per required prior finding.

Checker-caused remediation is separate: it retains `CheckerResult` lineage,
creates no Review, ReviewFinding, SubmissionFindingResponse, FindingResolution,
or reviewer contribution, and returns through the normal submission/checker
spine before human review.

Acceptance:

- Prior review remains visible.
- Context changes are visible before the contributor revises.
- Each required finding has an immutable response and later resolution.
- Revision count is tracked against the locked revision policy.
- Each assignment starts at round 0 with its own revision allowance.
- Every fixable failure with a revision remaining starts a fresh PostgreSQL-time window from
  the failed attempt's locked policy; only immutable resubmission ends it.
  Upload, replay and infrastructure retry cannot reset the window. A setup block
  pauses it and records durable PM attention, visible in the covered PM task
  detail; repair resumes only the remaining allowance.
- A post-submit coverage gap with no error goes to human review when the
  locked ReviewPolicy requires it; otherwise it returns to the contributor
  without spending a round, so the next attempt keeps its current round and
  the gap never exhausts the assignment. Consecutive coverage returns keep the
  first return's window, so the same gap cannot return the work forever.
- Successful preparation and its exact replay return the bounded intake
  results, so nonblocking findings such as coverage gaps stay visible; the CLI
  prints them. Intake feedback never decides acceptance.
- Final-attempt failure immediately records exhaustion and returns the task to
  `ready` without another window (for both checker-rooted and human-rooted
  revisions). At expiry, an immutable rejection receipt, assignment release,
  and return to `ready` commit atomically with AUTH/audit/outbox evidence and
  no new economic facts; both checker and human revision expiry run through the
  durable scheduler.

## Flow 7: Accepted Work, FinalAcceptance, And Submitter Contribution

Both triggers use one shared acceptance operation. On the human-review branch:

1. Reviewer accepts task.
2. The reviewer `completed_review` contribution created after the Review
   remains immutable.
3. REV creates immutable FinalAcceptance from the accepting Review.
4. The Task enters `ACCEPTED` and the TaskAssignment becomes `completed`.
5. The CON submitter operation creates `accepted_submission` only from
   FinalAcceptance, TaskAssignment, frozen policy lineage, and artifact hash.
6. The `completed_review` and `accepted_submission` rules from the applicable
   frozen ContributionPolicyVersion are evaluated independently; explicit
   unpaid rules create no awards.
7. External fulfillment runs after commit; reputation projection is deferred.

When the Submission's locked ReviewPolicy has `human_review_required=false`,
TASK instead validates current successful required checks, the exact immutable
ZIP and output references, zero applicable approved `human_review` requirements
and fresh routing authority. It invokes the same operation directly: Task
`ACCEPTED`, assignment `completed`, FinalAcceptance, submitter contribution,
applicable submitter awards, audit and outbox commit together. It never enters
`REVIEW_PENDING` or creates a Review, ReviewLease, reviewer contribution or
reviewer award. Checker output remains evidence, not a human decision.

Correctable checker failures follow ARCH-04F under the locked attempt context;
infrastructure/setup uncertainty never accepts or invents a human revision.
The selected backend composition enables this branch only under an
Operator-authorized live REV generation; a typed pre-effect non-live refusal
rolls back and uses bounded retry. The bounded local public drill starts from public
guide inputs with recorded inference.
Fulfillment remains post-commit for either trigger and cannot change accepted work.

Acceptance:

- Accepted task cannot lack FinalAcceptance or its submitter contribution record.
- Every accepted Review cannot lack its reviewer contribution record.
- A payable contribution cannot lack its immutable CompensationAward and
  fulfillment projection; an explicit unpaid policy creates no award.
- Compensation fulfillment status is separate from assignment status.
