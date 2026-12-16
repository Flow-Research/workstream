# Workstream MCP Adapter

An independently installed adapter exposing 164 tools across 17 modules under
the caller's authority, with client-safe flattened JSON input schemas (zero
top-level `oneOf`/`allOf`/`if`/`then`/`else`/`not` combinators) and enriched
non-echoing validation errors.

- `workstream_profile_get` calls `GET /api/v1/actors/me`.
- `workstream_profile_update` calls the unkeyed `PATCH /api/v1/actors/me`.
- `workstream_authorization_context_get` calls
  `GET /api/v1/actors/me/authorization-context` for one supplied project.
- `workstream_permissions_list` calls `GET /api/v1/authorization/permissions`.
- `workstream_admin_roles_list` calls `GET /api/v1/authorization/admin-role-definitions`.
- `workstream_admin_grants_list` calls `GET /api/v1/admin-role-grants`.
- `workstream_actor_admin_grants_list` calls
  `GET /api/v1/actors/{actor_profile_id}/admin-role-grants`.
- `workstream_actor_get` calls `GET /api/v1/actors/{actor_profile_id}`.
- `workstream_actor_identity_link_get` calls
  `GET /api/v1/actors/{actor_profile_id}/identity-links`.
- `workstream_admin_grants_issue` calls keyed `POST /api/v1/admin-role-grants`.
- `workstream_admin_grants_revoke` calls keyed
  `POST /api/v1/admin-role-grants/{grant_id}/revoke`.
- `workstream_actor_suspend` calls keyed
  `POST /api/v1/actors/{actor_profile_id}/suspend`.
- `workstream_actor_reactivate` calls keyed
  `POST /api/v1/actors/{actor_profile_id}/reactivate`.
- `workstream_actor_deactivate` calls keyed
  `POST /api/v1/actors/{actor_profile_id}/deactivate`.
- `workstream_identity_link_revoke` calls keyed
  `POST /api/v1/actor-identity-links/{identity_link_id}/revoke`.
- `workstream_identity_link_reactivate` calls keyed
  `POST /api/v1/actor-identity-links/{identity_link_id}/reactivate`.
- `workstream_projects_create` calls keyed `POST /api/v1/projects`.
- `workstream_projects_get` calls `GET /api/v1/projects/{project_id}`.
- `workstream_contributor_candidates_list` calls
  `GET /api/v1/projects/{project_id}/contributor-candidates`.
- `workstream_project_grants_issue` calls keyed
  `POST /api/v1/projects/{project_id}/role-grants`.
- `workstream_project_grants_list` calls
  `GET /api/v1/projects/{project_id}/role-grants`.
- `workstream_project_grants_get` calls
  `GET /api/v1/projects/{project_id}/role-grants/{grant_id}`.
- `workstream_project_grants_revoke` calls keyed
  `POST /api/v1/projects/{project_id}/role-grants/{grant_id}/revoke`.
- `workstream_guides_create` calls keyed
  `POST /api/v1/projects/{project_id}/guides`.
- `workstream_guides_update` calls keyed
  `PATCH /api/v1/projects/{project_id}/guides/{guide_id}`.
- `workstream_review_policy_put` calls keyed and preconditioned
  `PUT /api/v1/projects/{project_id}/guides/{guide_id}/review-policy`.
- `workstream_revision_policy_put` calls keyed and preconditioned
  `PUT /api/v1/projects/{project_id}/guides/{guide_id}/revision-policy`.
- Twelve contributor/project workspace reads cover the caller's projects,
  assignments, submissions, summary and contributions; project submissions,
  assignments, summary and imports; the active guide and ready queue.
- Three contribution-policy reads expose retained versions, the current
  selection and one exact version.
- Four keyed contribution-policy mutations create, replace, publish and retire
  an exact policy version.
- Twenty-one guide-lifecycle tools cover retained guide reads, bounded verified
  document bytes, setup and sufficiency records, submission-artifact policies,
  compiled proposals, corrections, approvals and activation.
  `workstream_guide_assistance_request` explicitly requests guide setup in
  `assistant` or `manager_authored` mode through keyed
  `POST /api/v1/projects/{project_id}/guides/{guide_id}/setup` and returns the
  backend's `202` dispatch receipt; guide creation and document upload do not
  invoke it automatically.
- Ten checker/delivery/registry tools cover contributor and manager checker
  projections plus deliberate operator retry, reconciliation and registration.
- Eight operator-artifact tools cover bindings, replicas, receipts,
  verification/recovery, admission usage and audit events.
- Seventeen task-execution tools cover bounded submission upload authorizations,
  contributor and manager task context, claim, voluntary skip
  (`workstream_task_skip`), guide-document reads, submission acceptance, and
  immutable history.
- Ten human-review and operator review-lifecycle tools cover queue claiming,
  lease release, decline preferences, bounded review context, `206` ranged
  packet reads, decisions, task review chains, and system-Operator
  `joint_lifecycle_release_control` inspection and transitions.
- Thirty Finance tools cover contributor NGN bank-account and earnings
  self-service (`/api/v1/finance/me/*`) plus Finance Authority source/binding,
  execution cadence, payout-batch preview/release, payee/destination/arrangement,
  rule, obligation planning/authorization, and transient transfer OTP submission
  operations (`/api/v1/finance/admin/*`); internal service/webhook callbacks
  remain excluded.
- Twenty-two project, task-management (including draft edit with `If-Match`/ETag
  and single/batch publish), inline JSON task-batch import, audit, service-actor
  and model operations complete the current public product catalogue. Task-import
  source reads use an 8 MiB exact-byte boundary; health routes remain operational
  liveness rather than user tools.

Each call exchanges the verified MCP credential for an API credential identifying
the same caller, then invokes its fixed public Workstream operation.
There are no MCP resources or prompts. Workstream, not the adapter, owns every
administrative authorization decision and lifecycle effect.

## Authentication Boundary

The adapter exposes protected-resource metadata at
`/.well-known/oauth-protected-resource/mcp`. Unauthenticated MCP requests receive
HTTP 401 with a `WWW-Authenticate` metadata reference. Initialization, discovery
and tool listing require authentication too; resource metadata remains public.

The client signs in through the configured external identity provider using its
registered authorization-code/PKCE client. It requests `workstream:access` and
`workstream-mcp-audience`, and owns its refresh credentials. Registration uses
explicit client IDs and exact callbacks; this service does not offer registration,
password login or an authorization server. A real client's registration and
resource-indicator behavior must be qualified before claiming interoperability.

MCP verifies the signature, exact issuer, MCP audiences, expiry, human marker and
scope. For each tool call it uses the confidential `workstream-mcp` client to
exchange that source token for a short-lived, API-only token with the same subject.
It checks the exchange response before dispatch. Direct API tokens are not valid
MCP credentials, and MCP tokens are never forwarded to the API unchanged.

Workstream independently verifies the exchanged token and applies current actor,
identity-link and project authority. No token, client registration or OAuth scope
grants a Workstream role. MCP stores no user refresh tokens or shared caller
credentials. Tokens never belong in tool arguments, URLs, logs or prompts. An AI
client using a human credential acts as that human; this is not agent delegation.

## Local Run

Python 3.12 and uv are required. From this directory:

```bash
uv sync --frozen --extra dev
WORKSTREAM_API_URL=http://127.0.0.1:8000 \
WORKSTREAM_MCP_EXCHANGE_SECRET_FILE=/absolute/private/mcp-exchange-secret \
uv run --frozen workstream-mcp
```

The endpoint is `http://127.0.0.1:8080/mcp`. The default listener is loopback.
Configuration is read from environment variables; `.env.example` documents
the settings but is not loaded automatically. No server-wide caller token is
configured. A separate Workstream API and configured identity provider must
already be running. The exchange-secret file must be private, regular and bounded;
startup refuses a missing or unsafe credential. Its default path is
`/run/secrets/mcp-exchange-secret`. This application credential belongs only to MCP,
not browser clients or the Workstream API.

Ordinary JSON responses default to a 512 KiB bound (configurable up to 4 MiB).
Guide-document reads use a separate 64 MiB bound and a 120-second operation
timeout so binary transfers do not enlarge the allowance or timeout for every
API call. Configure document reads independently with
`WORKSTREAM_MCP_MAX_DOCUMENT_BYTES` and `WORKSTREAM_MCP_DOCUMENT_TIMEOUT_SECONDS`;
the adapter still buffers one bounded document before returning its Base64
representation. Guide-document uploads and submission ZIP uploads use
metadata-only single-use upload authorizations rather than Base64 payloads
(up to 500 MiB for submissions, subject to project limits).

The profile read takes `{}` and retains read-only `contact_email` supplied by
the verified issuer. Profile update accepts only `display_name`, preserving
explicit `null` for clearing and matching Workstream's normalization and bounds.
Email update arguments are rejected before dispatch. First admission may seed the
display name from the verified issuer name; later profile updates remain local.
Authorization context requires one `project_id`; Workstream decides whether the caller may see that exact
project. First admission can create the actor/link and update admission
timestamps, but does not grant roles. Lifecycle and access denials follow
Workstream. Errors are MCP tool failures with safe status/code information, not
fabricated results.

Definition tools take `{}` and return definitions, not the caller's effective
permissions. Actor reads require a UUID `actor_profile_id`. Grant lists require
`scope_type` (`system` or `project`); `scope_project_id` is required for project
scope and forbidden for system scope;
the actor-history tool also requires `actor_profile_id`. Optional `status`
(`active`, `revoked`, `all`), `limit` (1-100) and `cursor` (up to 512 characters)
are forwarded only when supplied. Omission uses backend defaults; null is not a
query value. Cursors are opaque: retain and return them unchanged with the same
scope and filters. Workstream validates cursor syntax and current authority on
every call; these grant cursors are not cryptographically bound to query scope.
Administrative projections exclude contact details and
external identity subjects; read calls may still update admission/audit state.
Actor display names and grant/revocation reasons are caller-controlled. Their
model-visible text is explicitly marked as untrusted data while
`structuredContent` preserves the exact validated API object.

Administrative mutations take a required UUID `idempotency_key` as a typed tool
argument. Grant issue also takes a closed `body` with target actor, role, exact
system/project scope and a 1-500 UTF-8 byte reason. Revoke takes a UUID `grant_id`
and a reason body. The adapter validates shape and forwards the key unchanged as
`Idempotency-Key`; it never reads the key from MCP HTTP headers or `_meta`, generates
one, stores replay state or retries automatically. Workstream enforces caller
authority, self-action guards, duplicate/current-state rules and final-administrator
protection. A lost or malformed response after dispatch is reported as uncertain;
the caller can recover by repeating the same arguments and key.

Actor and identity-link lifecycle mutations use the same typed key and reason
contract. Each takes exactly one target UUID and a closed reason body. Workstream
alone enforces caller authority, self and final-administrator guards, current
state, link admission and terminal actor deactivation. The adapter accepts only
the exact bounded receipt for the requested UUID and performs no retry.

Project creation takes a closed body with `name`, `slug` and optional
`description`, plus the required typed UUID `idempotency_key`. Workstream alone
checks current system Project Manager authority, owns duplicate-slug and replay
state, and creates the draft project. `idempotency_pending` tells the caller that
a later same-key recovery is allowed; the adapter still never retries
automatically. Project read takes one UUID. Workstream selects the full
administrative response or the exact contributor response containing only
`id`, `name` and `status`; the adapter validates that projection and the returned
project identity without calculating access itself.

Project participation reads take one project UUID. Candidate and grant lists
accept an optional bounded `limit` and opaque `cursor`; grant lists also accept
optional `active`/`revoked` status and `submitter`/`reviewer` role filters. Issue
takes a target human actor UUID, one of those two roles, explicit bounded
qualification evidence, a reason and a typed UUID idempotency key. Revoke takes
the canonical project/grant UUID pair, a reason and a typed key. Workstream
alone decides candidate visibility, target eligibility, manager authority,
duplicate/current state and replay. The adapter forwards caller inputs unchanged,
validates project/target/grant binding in successful responses and never turns
project participation into task eligibility.

Guide creation declares a version, one or more illustrative task examples and
one or more PDF, DOCX, PPTX or Markdown document records. It returns immutable
document identifiers and an `awaiting_documents` setup identity. The adapter
does not upload document bytes or continue setup. Guide update accepts only the
draft guide's optional `change_summary`; version, examples, documents, policies
and lifecycle fields are rejected by its closed input schema. Both mutations
require caller-supplied UUID idempotency keys and rely on Workstream for project
authority, draft-state checks, version uniqueness and durable replay.

Guide policy mutation takes a closed review or revision body, a typed UUID
`idempotency_key` and an explicit `if_match` string. Use
`"no-current-policy"` for the initial policy or retain the exact selector for the
currently selected policy. The adapter forwards both values unchanged as
`Idempotency-Key` and `If-Match`; it never discovers, generates, trims or repairs
them. Omitted optional policy fields remain omitted. Workstream owns defaults,
review-mode inheritance, immutable lineage, stale/malformed preconditions,
authorization and replay. Selector recovery, approval and activation remain
outside these two guide-policy tools.

Guide proposal approval requires exactly one registered PRE image and exactly
one registered POST image, with explicit configuration for each. Missing, empty
or multiple selections are rejected before the adapter sends an HTTP request.
Workstream validates the selected immutable identities and approval authority.

Workspace reads accept only their documented UUID selectors, filters, bounded
page size and opaque cursor. Contribution export is JSON-only in MCP; the
adapter sets `format=json` and does not expose CSV bytes as structured tool
output. Workstream owns visibility and pagination authority on every call.

Contribution-policy reads expose current selectors and immutable version
history without granting mutation authority. Create, update, publish and retire
take a caller-supplied UUID `idempotency_key`; `body` on publish and retire is
optional (defaulting to `{}`). The adapter forwards each body and key once to
its fixed route, binds successful receipts to the requested project, policy,
version and operation IDs, and reports unverifiable success as uncertain
execution.

Task execution uses separate contributor and manager read tools so the adapter
never chooses an authority path on the caller's behalf. Publish, claim, and
voluntary skip (`workstream_task_skip`) require typed UUID idempotency keys.
Claim atomically assigns and starts a ready task through one request, returning
`in_progress` and the started assignment; skip returns an unsubmitted
`in_progress` task to `ready`.
Use `workstream_project_contributor_guide_get` to read the approved project guide
before claiming a task. Use its version and document IDs with
`workstream_project_contributor_guide_document_get` to retrieve verified originals.
The contributor task context exposes the locked guide of an eligible ready task
or an active assignment. `workstream_task_guide_document_content_get` retrieves
that task's exact original even if a newer project guide is active.

`workstream_guide_document_upload_authorize` takes `project_id`, `guide_id`, `document_id`, `idempotency_key`, and metadata (`media_type`, `byte_count`, `sha256`), returning a single-use `GuideDocumentUpload` descriptor for direct HTTPS raw-byte streaming to `POST /api/v1/projects/{project_id}/guides/{guide_id}/documents/{document_id}/content` (no Base64 payload).

`workstream_submission_upload_authorize` takes `task_id`, `assignment_id`, `idempotency_key`, `byte_count`, `sha256`, optional `feedback`, and optional `finding_responses` (for v2+ human-review revisions), returning a single-use upload descriptor for direct HTTPS ZIP streaming to `POST /api/v1/tasks/{task_id}/submissions` for both initial work and revisions. Direct upload authorizations support up to 500 MiB of raw ZIP bytes (matching the CLI ceiling), and project limits apply to both clients. The optional `feedback` field accepts up to 4096 printable ASCII bytes without leading or trailing whitespace. Workstream retains the exact text as project feedback and selects revision context and terms internally.

A raw-ZIP `202` means Workstream admitted the attempt for durable evaluation.
Both successful and rejected tool responses include applicable contributor-safe
PRE findings. Use `workstream_task_assignment_get` with the `assignment_id`
to read current status, feedback, revision terms and accepted evidence. The same
ID works through revisions. Continue larger feedback sets with the returned
cursor.
Use `workstream_submission_operation_get` with `task_id` and the operation ID
or original key to recover the precise request outcome. A write with an
uncertain outcome is never retried automatically. Preserve the original task,
assignment, ZIP, feedback and key when explicitly replaying that request.

## Deployment Boundary

Build from the repository root; the image includes only MCP and the shared
dependency-free adapter contracts:

```bash
docker build -f mcp_server/Dockerfile -t workstream-mcp-foundation:local .
```

The image contains the adapter and its locked dependencies, not the backend.
Configure a fixed trusted `WORKSTREAM_API_URL`, exact allowed Host values and
listener settings. Non-loopback API destinations require HTTPS. Put public
ingress behind HTTPS, with rate limits and matching body, header, connection
and timeout bounds. Preserve `Cache-Control: no-store` on successes and failures;
disable authenticated response caching and redact Authorization and business
payloads in proxy telemetry. Do not expose the container directly as a public
HTTP service. Browser-origin requests are rejected by this native-client profile.

The adapter disables redirects, environment proxy inheritance and automatic
retries. A mutation transport failure, upstream 5xx response, or unexpected
success/redirect response is reported as non-retryable uncertain execution.
Connections may be pooled, but
caller credentials and results are not shared or cached. Response validation is
pinned to the 124 selected public contract snapshots in `contracts/`; upstream drift
must be reviewed, not silently accepted. There is no fallback service or
backend-private import.

## Verification

```bash
uv run --frozen ruff check workstream_mcp tests
uv run --frozen mypy workstream_mcp
uv run --frozen pytest -q --ignore=tests/integration
uv build
```

Real API tests require the repository's isolated PostgreSQL runner, controlled
fixture identities and a separate installed adapter process. Never supply a
production database or real user token to a test. Integration and container
commands are recorded in the additive MCP workflow and the
[current chunk record](../.commitrail/initiatives/WS-MCP-002/WS-MCP-002-13.md).
Selected schemas are compared with the running backend OpenAPI operations;
custom admission, lifecycle and exact-project semantics are exercised separately.

Local fixture evidence does not certify the deployed Flow provider, a public
gateway or all MCP clients. The assembled release proof remains a bounded
change in the
[initiative](../.commitrail/initiatives/WS-MCP-002/OVERVIEW.md).

### Hosted Compose

The [hosted deployment](../deploy/hosted/README.md#managed-private-mcp-service)
can enable this image through `WORKSTREAM_MCP_IMAGE`. It runs as a bounded,
non-root service alongside the API, with only its private Keycloak exchange-client
secret mounted. It receives no database or artifact-storage credentials. Access is private
host loopback through authenticated SSH until public ingress is qualified.
The hosted wrapper couples API/MCP recreation so the adapter cannot retain an
obsolete API namespace. Its health check verifies API health, protected-resource
metadata and the unauthenticated challenge; authenticated live workflow proof
is still required.

The historical [managed hosted qualification](https://github.com/Flow-Research/workstream/blob/d713594ebf04a125917edb0ec981d380cf8047b4/docs/reports/managed-mcp-hosted-2026-11-07.md)
records actual SDK calls with Rust-issued login tokens, CLI cross-client checks
and restart behavior. It does not establish all-tool live coverage or native
connector/OAuth support.

### Human Review & Review-Lifecycle Tools

The MCP server exposes 10 human-review and operator review-lifecycle tools over
the public `/api/v1/reviews/*`, `/api/v1/tasks/{task_id}/review-chain`, and
`/api/v1/operations/review-lifecycle*` endpoints:

- `workstream_review_current`
- `workstream_review_claim`
- `workstream_review_context`
- `workstream_review_release`
- `workstream_review_decline_preference`
- `workstream_review_decide`
- `workstream_review_chain`
- `workstream_review_packet_read` (bounded single-range HTTP `206` reads up to 1 MiB per call, returning base64 bytes and verifying `X-Workstream-Review-Packet-Id`)
- `workstream_operations_review_lifecycle_get` (system-Operator inspection of `joint_lifecycle_release_control` phase, generation, and allowed transitions)
- `workstream_operations_review_lifecycle_transition` (system-Operator transition of `joint_lifecycle_release_control` under `review.lifecycle.activation.manage` with `idempotency_key`)
