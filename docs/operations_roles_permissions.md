# Roles And Permissions

## Purpose

This is the canonical operator-facing role and permission matrix for the
Workstream authorization service. ADR 0012 and
`docs/spec_authorization_service.md` are normative.

## Authentication Versus Authorization

The external Flow Identity Issuer owns login, token issuance, audience, subject
kind, and token signing. Workstream verifies those facts and resolves the
issuer/subject through a local identity link.

Workstream roles are local grants. Token role claims, coarse scopes, email,
display name, skills, reputation, and typed workflow profiles do not grant
product authority. Scopes are an outer request-class gate only.

## Administrative Grants

| Grant | Scope | Purpose |
|---|---|---|
| Access Administrator | system | Actor, identity-link, and administrative-grant management. AUTH owns the closed permission/action catalog and action availability. |
| Operator | system | Runtime observation, reconciliation, retry, and approved recovery against canonically resolved resources. |
| Project Manager | system or exact covered project | Project configuration, project tasks, guide/setup, submission/checker, review, and revision configuration, and contributor grants. |
| Finance Authority | system or exact covered project | Contribution policy, compensation-adapter binding, and fulfillment observation under WS-CON-001. |
| Audit Authority | system or exact covered project | Read-only evidence access and authorized export. |

Project setup diagnostics and effective-policy inspection use the distinct
read-only permissions `project.setup_diagnostic.read` and
`project.effective_policy.read`. They are assigned to Project Manager,
system-scoped Operator, and covered Audit Authority. They grant no mutation and
are not assigned to Finance Authority or Access Administrator.

The current effective-policy, pre-submit checker summary, and active-guide
aggregate reads are likewise administrative-only. Although the active-guide
action maps to `project.read`, its action-specific allowlist admits only covered
Project Manager/Audit Authority or system Operator grants. Finance and project
contributor grants do not inherit that aggregate. Contributor guide and intake
requirements remain available only through task-scoped work surfaces.

Administrative grants do not imply contributor capability. Holding one does
not permit claiming tasks, submitting work, or recording review decisions.

Review/revision authority follows the closed action custody in
`engineering/review_authorization_action_custody.md`.
Project Managers may configure policy or perform only covered-project recovery;
Operators receive reason-bound operational recovery only. Neither receives a
review decision or generic artifact capability without the independent exact
grant/action required for that operation.

The active guide-bound configuration actions
`project.review_policy.update` and `project.revision_policy.update` both map to
`project.review_policy.manage`. Only a system or exact-project Project Manager
grant may use them, and only while the selected guide is a draft. Operator,
Audit Authority, Reviewer, Submitter, and other roles do not inherit either
mutation action.

## Contributor Grants

| Grant | Scope | Purpose |
|---|---|---|
| Submitter | exact project | Minimal project read, ready/detail discovery with locked compensation, claim under task guards, own submission creation/read. |
| Reviewer | exact project | Minimal project read, ready/detail discovery with both locked contribution types, and server-selected current-work/claim/release/decision capabilities under exact review guards. |

Contributor is the umbrella human product term. A contributor may hold
independent exact-project Submitter and Reviewer grants. Celery,
checker, setup, and background workers are internal services, not human product
roles.

## Capability Matrix

Legend: system means the grant must cover all Workstream; covered means system
or the exact project; own means record-level ownership still applies.

| Capability | Access Administrator | Operator | Project Manager | Finance Authority | Audit Authority | Submitter | Reviewer |
|---|---|---|---|---|---|---|---|
| Self profile | inherited human | inherited human | inherited human | inherited human | inherited human | inherited human | inherited human |
| Actor/link administration | system | no | no | no | minimal read covered | no | no |
| Administrative grants | system | no | no | no | history read covered | no | no |
| Project create | no | no | system only | no | no | no | no |
| Project catalogue (ID/name/status only) | no | system only | system only | system only | system only | no | no |
| Project identity read | no | system, full identity | covered, full identity | covered, full identity | covered, full identity | exact project minimal | exact project minimal |
| Project, guide, submission/checker, review, and revision configuration | no | recovery-only where registered | covered | no | no | no | no |
| `ContributionPolicy` lifecycle (create/update/publish/retire) | no | no | covered | covered | no | no | no |
| Compensation unit & adapter-binding administration | no | no | no | covered | no | no | no |
| Project contributor grants | no | no | covered | no | read covered | no | no |
| Task management | no | explicit recovery only | covered | no | read covered | no | no |
| Checker revision-context repair | no | no | covered, exact preparation head | no | no | no | no |
| Ready task queue/detail | no | no | no | no | no | exact project under guards | exact project under guards |
| Task claim | no | no | no | no | no | exact project under guards | no |
| Submission create/read | no | operational projection only | management projection only | no | read covered | own assignment | read-for-review only |
| Own projects, claims, attempts and totals | own grants only | own grants only | own grants only | own grants only | own grants only | own records, exact project under current grant | own grants only |
| Project guides, submissions, assignments, summary and import batches | no | no | covered, including summary award totals | no | no | no | no |
| Human review decision | no | no | no without reviewer grant | no | no | no | exact project under review guards |
| Adjudication action | no | no | no | no | no | no | no |
| Compensation award read and delivery reconciliation | no | no | award read covered | covered | read covered | no | no |
| Fulfillment result recording | no | no | no | no; authenticated WS-CON adapter callback only | read covered | no | no |
| Audit read/export | authority history system | operational system | project covered | finance covered | covered | own chain only | assigned chain only |

A contributor may hold Submitter and Reviewer capabilities
through two independent exact-project grants. No grant adds administrative
capability, and every ownership, assignment, no-self-review,
separation-of-duties, and lifecycle guard applies to the selected action.

`GET /api/v1/projects/{project_id}` returns id, name, slug, description,
status, and timestamps to an effective Operator, Project Manager, Finance
Authority, or Audit Authority grant. An exact-project Submitter or Reviewer
sees only id, name, and status. Access Administrator alone is
concealed because that role has no `project.read` permission.

`GET /api/v1/projects` is a separate system project catalogue. Only a current
system-scoped Project Manager, Operator, Finance Authority or Audit Authority
grant permits the bounded ID/name/status page. Access Administrator alone,
exact-project-only grants and contributor grants do not enumerate. The
catalogue reveals no guide, role, task, payment or other project-management
facts; in particular it does not give Finance Authority guide access.
`GET /api/v1/actors/me/projects` remains exact-grant membership, not this
system catalogue. Catalogue ID order is stable pagination, not creation or
business order.

`GET /api/v1/actors/me/authorization-context?project_id=...` is self-only. It
returns effective role names and active route-backed project actions for the
exact canonical project, never grant identifiers, identity-link data, planned
actions, or unrelated system authority. A caller without local authority for
the project receives the concealed not-found response. Token roles do not
affect either read.

Self-profile GET/PATCH responses do not include a placeholder project-grant
list. Use the project membership and authorization-context reads for actual
project authority.

`GET /api/v1/actors/me/projects` lists only projects where the caller holds an
exact-project grant, with the caller's effective admin and contributor roles
and the active guide identity. `GET /api/v1/actors/me/assignments`,
`/submissions` and `/summary` return only the caller's own records in projects
where the caller holds a current Submitter grant. A project filter without that
grant receives the concealed not-found response. Administrative grants add no
contributor records to these self reads.

`GET /api/v1/tasks/{task_id}/submission-operations` exposes current intake
progress and PRE feedback. An exact operation ID is readable by its contributor
under current Submitter authority, or by a Project Manager whose grant covers
the project. An idempotency-key lookup is always scoped to the requesting actor;
a manager uses the exact operation ID to inspect another contributor's intake.
Wrong-task, foreign-contributor without management authority, and missing
operations receive the concealed not-found response. Historical preparation
list/detail routes are removed; their stored evidence is retained.

The Project Manager reads under `/api/v1/projects/{project_id}` (`guides`,
`guides/{guide_id}`, its `activation-readiness` and
`documents/{document_id}/content`, `submissions`, `assignments`, `summary`,
`task-import-batches`) require a current
Project Manager grant covering the project, system or exact. The summary
always includes the project's award totals per instrument and unit, because
the Project Manager role holds `compensation.award.read`; no Finance grant is
needed. Award totals are earned facts, not payment or fulfillment claims.
`GET /api/v1/projects/{project_id}/contribution-policies` lists every policy
version under a covering Project Manager or covering Finance Authority grant. Any
other caller, including a contributor of the project, receives the concealed
not-found response.

## Separation Rules

- No actor grants or revokes their own authority through an administrative
  operation.
- A submitter cannot be the sole reviewer of their own task/submission chain.
- Project Manager authority is limited to covered projects.
- Access Administrator cannot manage project work by that grant alone.
- Access Administrator cannot edit the closed permission/action catalog or
  change action availability by that grant alone; AUTH owns both contracts.
- Operator cannot issue grants, approve policy, record a review decision, or
  mutate immutable records by that grant alone.
- Finance Authority cannot create or alter review decisions or contribution
  records.
- Audit Authority is read-only.
- A service principal never receives a fabricated human administrative grant.

## Recovery Operations

Recovery is a separate, reasoned, audited path.

| Operation | Permission | Actor |
|---|---|---|
| Normal covered task/setup repair | `project.task.manage` | Covered Project Manager |
| Accepted-finalization recovery (internal owner; no public endpoint) | `operations.submission_gate.repair` | Operator |
| Checker recovery-source discovery (active public read) | `operations.status.read` via `operations.checker_retry_source.list` | System Operator for one exact project |
| Checker terminal-failure retry (active public operation) | `operations.checker.retry` | System Operator under exact terminal-failure guards |
| Immutable project model profile provisioning | `project.model_profile.manage` via `project.model_profile.provision` | System Operator for the exact project; approved POST policy separately binds the registered image |
| Lifetime project model budget configuration | `project.model_budget.manage` via `project.model_budget.configure` | System Operator; preserves all outstanding reservations and settled spend |
| Exact project model-effect inspection | `project.model_budget.manage` via `project.model_usage.read` | System Operator for one exact project/effect; redacted accounting and evidence identities only |
| Setup model preparation and dispatch (active internal operations) | `project.guide_compilation.model.prepare`, `project.guide_compilation.model.dispatch` | Exact fixed service `workstream.project.setup`; current compilation attempt and snapshotted runtime/profile |
| Setup model observation and completion (active internal operations) | `project.guide_compilation.model.observe`, `project.guide_compilation.model.complete` | Exact fixed service `workstream.project.setup`; retained paid effect and bounded evidence, with no new dispatch authority |
| Model-call recovery child authorization | `project.model_call.recovery_child.authorize` | System Operator for an exact proven no-effect or fully settled failed parent; uncertain delivery is ineligible |
| Review lease force release (active public Operator route) | `review.lease.force_release` | System Operator (`POST /api/v1/admin/reviews/leases/{lease_id}/force-release`) |
| Checker revision-context repair (active public operation) | `project.task.manage` via `project.task.revision.repair` | Covered Project Manager |
| Checker revision expiry (active internal operation) | `task.revision.expire` | Exact fixed service `workstream.task.revision_expirer` |
| Retained checker revision recovery (active internal operation) | `task.revision.recover` | Exact fixed service `workstream.task.revision_expirer` |
| Human-Review revision-context repair (planned; unavailable) | `project.task.manage` via `review.revision_context.repair` | Covered Project Manager |
| Legacy revision close | `operations.reconcile.run` via planned `review.revision_context.legacy_close` | Operator |
| Lifecycle release control (active internal operation; no public route) | `operations.reconcile.run` via `review.lifecycle.activation.manage` | Operator |

Every recovery mutation records the exact actor and action/permission, matched
grant or fixed-service identity, project/resource, reason, bounded before/after state, request/correlation IDs,
and immutable evidence. Recovery cannot erase checker results, rewrite
submissions, create review decisions, alter contribution history, or bypass
contribution award rules.

An active system Operator lists known terminal failures at
`GET /api/v1/operations/projects/{project_id}/checker-retry-sources`. The
bounded page exposes immutable run/request/result/finalization identifiers,
generation, failure code, timestamps and current retry state. It does not expose
checker request/result bodies or artifact locations. The Operator retries one
eligible source with a bounded reason and UUID `Idempotency-Key` at
`POST /api/v1/operations/projects/{project_id}/checker-runs/{run_id}/retry`.
Exact replay returns the retained receipt and successor under fresh authority.
Queued, running, completed, non-current and foreign-project runs are not
eligible. Dead-letter or otherwise uncertain delivery is not a terminal retry
source and remains held for source-specific reconciliation.

Checker revision repair uses
`POST /api/v1/projects/{project_id}/tasks/{task_id}/revision-context/repair`
with the exact parent preparation ID/digest, a bounded reason and an idempotency
key. It appends an authorized successor, resuming only a paused clock's
remaining allowance or preserving a running deadline. It cannot reopen an
exhausted assignment or an already elapsed running window. The expiry and retained-source recovery actions require the exact
active fixed-service profile and identity link; no human grant substitutes for
that identity. Recovery preserves the source-policy window and cannot authorize
a rebase. See [Revision Replay](operations_revision_replay.md).

Public human-review routes (`11` routes under `/api/v1/reviews/*`,
`/api/v1/tasks/{task_id}/review-chain`, and `/api/v1/admin/.../reviews/...`,
including human `Review` decisions and Operator `review.lease.force_release`)
are active and proven live. Only `review.revision_context.repair`,
`review.revision_context.legacy_close`, and queue-override actions remain
planned contracts; see [Review And Revision Lifecycle](spec_review_lifecycle.md).

## Provisioning And Revocation

The first Access Administrator is created once through a restricted local
management command, `python -m scripts.bootstrap_access_administrator`, using
an existing active human ActorProfile UUID and exactly one of `--dry-run` or
`--execute`. Later administrative and project grants use supported APIs
and require current authority, exact scope, target-state guards, reason where
required, idempotency, and append-only evidence.

Grant revocation, actor suspension/deactivation, and identity-link revocation
take effect on the next request. Sensitive mutations revalidate current
authority inside their database transaction. Revoked records remain history.

## Enforcement Location

Routers parse input and map stable errors. Application services load canonical
resources, compose `ResourceContext`, and call the single authorization
service. Repositories own persistence queries and do not evaluate permissions.

No protected operation may accept a request-body role/scope, token role, typed
workflow profile, or direct database edit as the caller's authority. An
administrative grant request carries the target grant's requested role and
scope as mutation data; Workstream still derives the caller's authority from
current canonical grants and resolves every project scope from its own records.
