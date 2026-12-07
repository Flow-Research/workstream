# Workstream CLI Complete Command & Payload Reference

Generated directly from the `workstream` CLI binary (`133` commands) and validated against `cli/internal/api/` request schemas.

## Conventions & Global Flags

- **Global flag (all commands):** `-o, --output <text|json>` *(optional, default `text`)*
- **Placeholders:** Replace every `<PLACEHOLDER>` with your actual value.
- **Required vs Optional:**
  - Every command template lists all positional arguments, **required** flags first, then **optional** flags.
  - The **Fields** table directly below each command explicitly marks every field as **Required** or **Optional**.
- **Idempotency keys:** Every mutating command requiring `--idempotency-key <IDEMPOTENCY_KEY_UUID>` expects a caller-generated UUIDv4. Keep the exact same key and unchanged payload when manually replaying an uncertain request.

## Command Groups (Table of Contents)

- [`workstream admin`](#workstream-admin) (13 commands)
- [`workstream audit`](#workstream-audit) (2 commands)
- [`workstream auth`](#workstream-auth) (1 command)
- [`workstream contributions`](#workstream-contributions) (1 command)
- [`workstream login`](#workstream-login) (1 command)
- [`workstream logout`](#workstream-logout) (1 command)
- [`workstream me`](#workstream-me) (4 commands)
- [`workstream operations`](#workstream-operations) (19 commands)
- [`workstream profile`](#workstream-profile) (1 command)
- [`workstream project`](#workstream-project) (66 commands)
- [`workstream review`](#workstream-review) (9 commands)
- [`workstream submission`](#workstream-submission) (2 commands)
- [`workstream task`](#workstream-task) (11 commands)
- [`workstream tui`](#workstream-tui) (1 command)
- [`workstream whoami`](#workstream-whoami) (1 command)

---

## `workstream admin`

### `workstream admin actor deactivate`

Explicitly deactivate one actor profile, not its identity link

```bash
workstream admin actor deactivate \
  <ACTOR_ID> \
  --idempotency-key <IDEMPOTENCY_KEY_UUID> \
  --input <PATH_TO_INPUT> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<ACTOR_ID>` | positional | Required | Positional argument `ACTOR_ID` |
| `--idempotency-key` | `string` | **Required** | Required caller-owned UUID; retain unchanged input and selectors for deliberate manual replay |
| `--input` | `string` | **Required** | Required caller-authored public decision JSON file (at most 1MiB) |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

**`--input` Payload Schema (JSON):**

| Payload Field | Type | Requirement | Description |
| --- | --- | --- | --- |
| `reason` | `string` | **Required** | Non-blank administrative reason for deactivation |

```json
{
  "reason": "<REASON_TEXT>"
}
```

### `workstream admin actor identity-links`

Read the actor's one current privacy-bounded identity link

```bash
workstream admin actor identity-links \
  <ACTOR_ID> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<ACTOR_ID>` | positional | Required | Positional argument `ACTOR_ID` |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream admin actor reactivate`

Explicitly reactivate one actor profile, not its identity link

```bash
workstream admin actor reactivate \
  <ACTOR_ID> \
  --idempotency-key <IDEMPOTENCY_KEY_UUID> \
  --input <PATH_TO_INPUT> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<ACTOR_ID>` | positional | Required | Positional argument `ACTOR_ID` |
| `--idempotency-key` | `string` | **Required** | Required caller-owned UUID; retain unchanged input and selectors for deliberate manual replay |
| `--input` | `string` | **Required** | Required caller-authored public decision JSON file (at most 1MiB) |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

**`--input` Payload Schema (JSON):**

| Payload Field | Type | Requirement | Description |
| --- | --- | --- | --- |
| `reason` | `string` | **Required** | Non-blank administrative reason for reactivation |

```json
{
  "reason": "<REASON_TEXT>"
}
```

### `workstream admin actor role-grants`

Read one scope-filtered administrative grant page, not current authority

```bash
workstream admin actor role-grants \
  <ACTOR_ID> \
  --project-id <PROJECT_ID_UUID> \
  --scope <SCOPE> \
  --cursor <CURSOR> \
  --limit <LIMIT_INT> \
  --status <STATUS> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<ACTOR_ID>` | positional | Required | Positional argument `ACTOR_ID` |
| `--project-id` | `string` | **Required** | Required exact project UUID for project scope only |
| `--scope` | `string` | **Required** | Required system or project scope |
| `--cursor` | `string` | Optional | Opaque next cursor from the prior page |
| `--limit` | `int` | Optional | Page size, 1–100 (default 50) |
| `--status` | `string` | Optional | active, revoked or all (default: active) |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream admin actor show`

Read one actor's privacy-bounded administrative profile

```bash
workstream admin actor show \
  <ACTOR_ID> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<ACTOR_ID>` | positional | Required | Positional argument `ACTOR_ID` |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream admin actor suspend`

Explicitly suspend one actor profile, not its identity link

```bash
workstream admin actor suspend \
  <ACTOR_ID> \
  --idempotency-key <IDEMPOTENCY_KEY_UUID> \
  --input <PATH_TO_INPUT> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<ACTOR_ID>` | positional | Required | Positional argument `ACTOR_ID` |
| `--idempotency-key` | `string` | **Required** | Required caller-owned UUID; retain unchanged input and selectors for deliberate manual replay |
| `--input` | `string` | **Required** | Required caller-authored public decision JSON file (at most 1MiB) |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

**`--input` Payload Schema (JSON):**

| Payload Field | Type | Requirement | Description |
| --- | --- | --- | --- |
| `reason` | `string` | **Required** | Non-blank administrative reason for suspension |

```json
{
  "reason": "<REASON_TEXT>"
}
```

### `workstream admin identity-link reactivate`

Explicitly reactivate one identity link, not its actor profile

```bash
workstream admin identity-link reactivate \
  <LINK_ID> \
  --idempotency-key <IDEMPOTENCY_KEY_UUID> \
  --input <PATH_TO_INPUT> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<LINK_ID>` | positional | Required | Positional argument `LINK_ID` |
| `--idempotency-key` | `string` | **Required** | Required caller-owned UUID; retain unchanged input and selectors for deliberate manual replay |
| `--input` | `string` | **Required** | Required caller-authored public decision JSON file (at most 1MiB) |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

**`--input` Payload Schema (JSON):**

| Payload Field | Type | Requirement | Description |
| --- | --- | --- | --- |
| `reason` | `string` | **Required** | Non-blank administrative reason for reactivating identity link |

```json
{
  "reason": "<REASON_TEXT>"
}
```

### `workstream admin identity-link revoke`

Explicitly revoke one identity link, not its actor profile

```bash
workstream admin identity-link revoke \
  <LINK_ID> \
  --idempotency-key <IDEMPOTENCY_KEY_UUID> \
  --input <PATH_TO_INPUT> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<LINK_ID>` | positional | Required | Positional argument `LINK_ID` |
| `--idempotency-key` | `string` | **Required** | Required caller-owned UUID; retain unchanged input and selectors for deliberate manual replay |
| `--input` | `string` | **Required** | Required caller-authored public decision JSON file (at most 1MiB) |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

**`--input` Payload Schema (JSON):**

| Payload Field | Type | Requirement | Description |
| --- | --- | --- | --- |
| `reason` | `string` | **Required** | Non-blank administrative reason for revoking identity link |

```json
{
  "reason": "<REASON_TEXT>"
}
```

### `workstream admin permissions`

Read the public permission catalogue

```bash
workstream admin permissions \
  -o <text|json>
```

### `workstream admin role-definitions`

Read the public administrative role definitions

```bash
workstream admin role-definitions \
  -o <text|json>
```

### `workstream admin role-grants issue`

Issue one administrative role grant (not a project contributor grant)

```bash
workstream admin role-grants issue \
  --idempotency-key <IDEMPOTENCY_KEY_UUID> \
  --input <PATH_TO_INPUT> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `--idempotency-key` | `string` | **Required** | Required caller-owned UUID; retain unchanged input and selectors for deliberate manual replay |
| `--input` | `string` | **Required** | Required caller-authored public decision JSON file (at most 1MiB) |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

**`--input` Payload Schema (JSON):**

| Payload Field | Type | Requirement | Description |
| --- | --- | --- | --- |
| `target_actor_profile_id` | `UUID | null` | Optional (provide this OR target_actor_email) | Target actor profile UUID |
| `target_actor_email` | `string | null` | Optional (provide this OR target_actor_profile_id) | Target verified human email address |
| `role` | `string` | **Required** | Admin role: access_administrator | audit_authority | finance_authority | operator | project_manager |
| `scope_type` | `string` | **Required** | Scope: system | project |
| `scope_project_id` | `UUID | null` | Optional (required when scope_type=project) | Exact project UUID when scope_type is project; omit/null for system |
| `reason` | `string` | **Required** | Non-blank authorization reason |

```json
{
  "target_actor_profile_id": "<ACTOR_PROFILE_UUID_OR_OMIT>",
  "target_actor_email": "<VERIFIED_EMAIL_OR_OMIT>",
  "role": "<access_administrator|audit_authority|finance_authority|operator|project_manager>",
  "scope_type": "<system|project>",
  "scope_project_id": "<PROJECT_UUID_IF_PROJECT_SCOPE_OR_NULL>",
  "reason": "<REASON_TEXT>"
}
```

### `workstream admin role-grants revoke`

Revoke one exact administrative role grant

```bash
workstream admin role-grants revoke \
  <GRANT_ID> \
  --idempotency-key <IDEMPOTENCY_KEY_UUID> \
  --input <PATH_TO_INPUT> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<GRANT_ID>` | positional | Required | Positional argument `GRANT_ID` |
| `--idempotency-key` | `string` | **Required** | Required caller-owned UUID; retain unchanged input and selectors for deliberate manual replay |
| `--input` | `string` | **Required** | Required caller-authored public decision JSON file (at most 1MiB) |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

**`--input` Payload Schema (JSON):**

| Payload Field | Type | Requirement | Description |
| --- | --- | --- | --- |
| `reason` | `string` | **Required** | Non-blank revocation reason |

```json
{
  "reason": "<REASON_TEXT>"
}
```

### `workstream admin service-actor provision`

Provision one fixed service identity and subject through current AUTH

```bash
workstream admin service-actor provision \
  --idempotency-key <IDEMPOTENCY_KEY_UUID> \
  --input <PATH_TO_INPUT> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `--idempotency-key` | `string` | **Required** | Required caller-owned UUID; retain unchanged input and selectors for deliberate manual replay |
| `--input` | `string` | **Required** | Required caller-authored public decision JSON file (at most 1MiB) |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

**`--input` Payload Schema (JSON):**

| Payload Field | Type | Requirement | Description |
| --- | --- | --- | --- |
| `service_identity` | `string` | **Required** | Service actor identity name |
| `subject` | `string` | **Required** | External OIDC/service subject identifier |
| `reason` | `string` | **Required** | Non-blank provisioning reason |

```json
{
  "service_identity": "<SERVICE_IDENTITY_NAME>",
  "subject": "<EXTERNAL_SUBJECT_ID>",
  "reason": "<REASON_TEXT>"
}
```

## `workstream audit`

### `workstream audit task evidence`

Read one bounded page of task lifecycle evidence

```bash
workstream audit task evidence \
  <PROJECT_ID> \
  <TASK_ID> \
  --cursor <CURSOR> \
  --limit <LIMIT_INT> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<PROJECT_ID>` | positional | Required | Positional argument `PROJECT_ID` |
| `<TASK_ID>` | positional | Required | Positional argument `TASK_ID` |
| `--cursor` | `string` | Optional | JSON next_cursor from the previous page (same project and task) |
| `--limit` | `int` | Optional | Page size (1–100; keep unchanged when continuing) (default 50) |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream audit task locked-context`

Read immutable task policy lineage (not policy bodies)

```bash
workstream audit task locked-context \
  <PROJECT_ID> \
  <TASK_ID> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<PROJECT_ID>` | positional | Required | Positional argument `PROJECT_ID` |
| `<TASK_ID>` | positional | Required | Positional argument `TASK_ID` |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

## `workstream auth`

### `workstream auth token`

Print your current API access token (keep this output private)

```bash
workstream auth token \
  --store <PATH_TO_STORE> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `--store` | `string` | Optional | Credential store: keychain (default) or file (also via WORKSTREAM_CREDENTIAL_STORE) |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

## `workstream contributions`

### `workstream contributions`

Read complete earned contribution evidence (not fulfillment status)

```bash
workstream contributions \
  --csv <PATH_TO_CSV> \
  --project <PROJECT_UUID> \
  --recorded-before <RECORDED_BEFORE> \
  --recorded-from <RECORDED_FROM> \
  --type <TYPE> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `--csv` | `string` | Optional | Save exact server CSV to a new private file; never overwrite |
| `--project` | `string` | Optional | Filter your own contributions by project UUID |
| `--recorded-before` | `string` | Optional | Exclusive RFC3339 recorded time |
| `--recorded-from` | `string` | Optional | Inclusive RFC3339 recorded time |
| `--type` | `string` | Optional | Filter accepted_submission or completed_review evidence |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

## `workstream login`

### `workstream login`

Sign in to Flow Identity (browser or --device for headless)

```bash
workstream login \
  --api-url <API_URL> \
  --device \
  --issuer <ISSUER> \
  --store <PATH_TO_STORE> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `--api-url` | `string` | Optional | Workstream API origin bound to this login (default "https://workstream.flowresearch.tech") |
| `--device` | `bool` | Optional | Use OAuth 2.0 device code flow for headless environments |
| `--issuer` | `string` | Optional | Trusted Flow Identity issuer (default "https://identity.flowresearch.tech") |
| `--store` | `string` | Optional | Credential store: keychain (default) or file (opt-in 0600 file; also via WORKSTREAM_CREDENTIAL_STORE) |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

## `workstream logout`

### `workstream logout`

Remove saved login and close its refresh session

```bash
workstream logout \
  --store <PATH_TO_STORE> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `--store` | `string` | Optional | Credential store: keychain (default) or file (also via WORKSTREAM_CREDENTIAL_STORE) |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

## `workstream me`

### `workstream me assignments`

List your claimed tasks

```bash
workstream me assignments \
  --cursor <CURSOR> \
  --limit <LIMIT_INT> \
  --project <PROJECT> \
  --state <STATE> \
  --updated-since <UPDATED_SINCE> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `--cursor` | `string` | Optional | Opaque next cursor from the previous page (same filters) |
| `--limit` | `int` | Optional | Page size (1–100; keep unchanged when continuing) (default 50) |
| `--project` | `string` | Optional | Only this project (needs your Submitter grant) |
| `--state` | `string` | Optional | active or closed |
| `--updated-since` | `string` | Optional | Only rows changed at or after this RFC 3339 time |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream me projects`

List projects where you hold a grant

```bash
workstream me projects \
  --cursor <CURSOR> \
  --limit <LIMIT_INT> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `--cursor` | `string` | Optional | Opaque next cursor from the previous page (same filters) |
| `--limit` | `int` | Optional | Page size (1–100; keep unchanged when continuing) (default 50) |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream me submissions`

List your attempts and their stored outcomes

```bash
workstream me submissions \
  --cursor <CURSOR> \
  --limit <LIMIT_INT> \
  --project <PROJECT> \
  --status <STATUS> \
  --task <TASK> \
  --updated-since <UPDATED_SINCE> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `--cursor` | `string` | Optional | Opaque next cursor from the previous page (same filters) |
| `--limit` | `int` | Optional | Page size (1–100; keep unchanged when continuing) (default 50) |
| `--project` | `string` | Optional | Only this project (needs your Submitter grant) |
| `--status` | `string` | Optional | evaluation_pending, review_pending, accepted, needs_revision or rejected |
| `--task` | `string` | Optional | Only this task |
| `--updated-since` | `string` | Optional | Only rows changed at or after this RFC 3339 time |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream me summary`

Count your claims and attempts and total your awards

```bash
workstream me summary \
  --project <PROJECT> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `--project` | `string` | Optional | Only this project (needs your Submitter grant) |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

## `workstream operations`

### `workstream operations artifact admission-usage`

Inspect bounded admission usage for one project and optional task

```bash
workstream operations artifact admission-usage \
  <PROJECT_ID> \
  --cursor <CURSOR> \
  --limit <LIMIT_INT> \
  --task-id <TASK_ID_UUID> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<PROJECT_ID>` | positional | Required | Positional argument `PROJECT_ID` |
| `--cursor` | `string` | Optional | Opaque next cursor from the previous page (same filters) |
| `--limit` | `int` | Optional | Page size (1–100; keep unchanged when continuing) (default 50) |
| `--task-id` | `string` | Optional | Optional exact task in the selected project |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream operations artifact audit-events`

List audit facts for one exact artifact resource

```bash
workstream operations artifact audit-events \
  <RESOURCE_TYPE> \
  <RESOURCE_ID> \
  --cursor <CURSOR> \
  --limit <LIMIT_INT> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<RESOURCE_TYPE>` | positional | Required | Positional argument `RESOURCE_TYPE` |
| `<RESOURCE_ID>` | positional | Required | Positional argument `RESOURCE_ID` |
| `--cursor` | `string` | Optional | Opaque next cursor from the previous page (same filters) |
| `--limit` | `int` | Optional | Page size (1–100; keep unchanged when continuing) (default 50) |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream operations artifact bindings`

List exact-resource artifact bindings

```bash
workstream operations artifact bindings \
  <RESOURCE_TYPE> \
  <RESOURCE_ID> \
  --cursor <CURSOR> \
  --limit <LIMIT_INT> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<RESOURCE_TYPE>` | positional | Required | Positional argument `RESOURCE_TYPE` |
| `<RESOURCE_ID>` | positional | Required | Positional argument `RESOURCE_ID` |
| `--cursor` | `string` | Optional | Opaque next cursor from the previous page (same filters) |
| `--limit` | `int` | Optional | Page size (1–100; keep unchanged when continuing) (default 50) |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream operations artifact readiness`

Inspect provider-neutral artifact readiness status only

```bash
workstream operations artifact readiness \
  -o <text|json>
```

### `workstream operations artifact receipts`

List bounded put, observation and verification receipts

```bash
workstream operations artifact receipts \
  <REPLICA_ID> \
  --cursor <CURSOR> \
  --limit <LIMIT_INT> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<REPLICA_ID>` | positional | Required | Positional argument `REPLICA_ID` |
| `--cursor` | `string` | Optional | Opaque next cursor from the previous page (same filters) |
| `--limit` | `int` | Optional | Page size (1–100; keep unchanged when continuing) (default 50) |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream operations artifact recovery-attempt`

Inspect one recovery chain without inferring its outcome

```bash
workstream operations artifact recovery-attempt \
  <ATTEMPT_ID> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<ATTEMPT_ID>` | positional | Required | Positional argument `ATTEMPT_ID` |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream operations artifact replicas`

List replicas for one content record without provider coordinates

```bash
workstream operations artifact replicas \
  <CONTENT_ID> \
  --cursor <CURSOR> \
  --limit <LIMIT_INT> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<CONTENT_ID>` | positional | Required | Positional argument `CONTENT_ID` |
| `--cursor` | `string` | Optional | Opaque next cursor from the previous page (same filters) |
| `--limit` | `int` | Optional | Page size (1–100; keep unchanged when continuing) (default 50) |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream operations artifact retry`

Explicitly request one reasoned verification retry under current Operator authority

```bash
workstream operations artifact retry \
  <JOB_ID> \
  --expected-source-job-cas-version <EXPECTED_SOURCE_JOB_CAS_VERSION> \
  --idempotency-key <IDEMPOTENCY_KEY_UUID> \
  --project-id <PROJECT_ID_UUID> \
  --reason <REASON> \
  --task-id <TASK_ID_UUID> \
  --submission-id <SUBMISSION_ID_UUID> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<JOB_ID>` | positional | Required | Positional argument `JOB_ID` |
| `--expected-source-job-cas-version` | `string` | **Required** | Required observed nonnegative source-job CAS version |
| `--idempotency-key` | `string` | **Required** | Required caller-owned UUID; preserve it for manual unchanged-payload replay |
| `--project-id` | `string` | **Required** | Required exact project bound to the source job |
| `--reason` | `string` | **Required** | Required nonblank explanation (at most 1000 characters) |
| `--task-id` | `string` | **Required** | Required exact task bound to the source job |
| `--submission-id` | `string` | Optional | Optional exact submission bound to the source job |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream operations artifact verification-job`

Inspect one verification job and its source CAS version

```bash
workstream operations artifact verification-job \
  <JOB_ID> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<JOB_ID>` | positional | Required | Positional argument `JOB_ID` |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream operations checker registry read`

Read one exact immutable registry entry with current Operator authority

```bash
workstream operations checker registry read \
  <ENTRY_ID> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<ENTRY_ID>` | positional | Required | Positional argument `ENTRY_ID` |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream operations checker registry register`

Publish one exact digest-pinned checker specification

```bash
workstream operations checker registry register \
  --idempotency-key <IDEMPOTENCY_KEY_UUID> \
  --input <PATH_TO_INPUT> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `--idempotency-key` | `string` | **Required** | Required caller-owned UUID; reuse unchanged for manual replay |
| `--input` | `string` | **Required** | Required closed registry specification JSON file (at most 1 MiB) |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

**`--input` Payload Schema (JSON):**

| Payload Field | Type | Requirement | Description |
| --- | --- | --- | --- |
| `capability_id` | `string` | **Required** | Stable checker capability ID (e.g. terminal.incident_summary) |
| `capability_version` | `string` | **Required** | Immutable capability version tag (e.g. v1) |
| `phase` | `string` | **Required** | Execution phase: pre_submit | post_submit |
| `image_digest` | `sha256` | **Required** | Exact cached runner platform_manifest_digest (sha256:...) |
| `configuration_schema` | `object` | **Required** | JSON Schema envelope {schema_id, schema_version, document, schema_sha256} |
| `input_schema` | `object` | **Required** | JSON Schema envelope; pin properties.requirement_id if checker validates it |
| `output_schema` | `object` | **Required** | JSON Schema envelope for external_checker_result |
| `resources` | `object` | **Required** | Resource limits {cpu_millis, memory_bytes, deadline_ms, maximum_output_bytes} |

```json
{
  "capability_id": "<CAPABILITY_ID>",
  "capability_version": "<CAPABILITY_VERSION>",
  "phase": "<pre_submit|post_submit>",
  "image_digest": "sha256:<64_HEX_CHARS>",
  "configuration_schema": {
    "schema_id": "checker.configuration",
    "schema_version": "v1",
    "document": {
      "type": "object",
      "required": ["<CONFIG_KEY>"],
      "properties": { "<CONFIG_KEY>": { "const": "<CONFIG_VALUE>" } },
      "additionalProperties": false
    },
    "schema_sha256": "sha256:<64_HEX_CHARS>"
  },
  "input_schema": {
    "schema_id": "external_checker_input",
    "schema_version": "v1",
    "document": {
      "type": "object",
      "required": ["requirement_id"],
      "properties": { "requirement_id": { "const": "<REQUIREMENT_ID>" } }
    },
    "schema_sha256": "sha256:<64_HEX_CHARS>"
  },
  "output_schema": {
    "schema_id": "external_checker_result",
    "schema_version": "v1",
    "document": { "type": "object" },
    "schema_sha256": "sha256:<64_HEX_CHARS>"
  },
  "resources": {
    "cpu_millis": 500,
    "memory_bytes": 134217728,
    "deadline_ms": 30000,
    "maximum_output_bytes": 32768
  }
}
```

### `workstream operations checker retry`

Explicitly retry one finalized infrastructure-failed run

```bash
workstream operations checker retry \
  <PROJECT_ID> \
  <SOURCE_RUN_ID> \
  --idempotency-key <IDEMPOTENCY_KEY_UUID> \
  --reason <REASON> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<PROJECT_ID>` | positional | Required | Positional argument `PROJECT_ID` |
| `<SOURCE_RUN_ID>` | positional | Required | Positional argument `SOURCE_RUN_ID` |
| `--idempotency-key` | `string` | **Required** | Required caller-owned UUID; reuse with exact source and reason for manual replay |
| `--reason` | `string` | **Required** | Required operator explanation (1..500 characters) |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream operations checker retry-sources`

List one page of known-terminal checker infrastructure failures

```bash
workstream operations checker retry-sources \
  <PROJECT_ID> \
  --cursor <CURSOR> \
  --limit <LIMIT_INT> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<PROJECT_ID>` | positional | Required | Positional argument `PROJECT_ID` |
| `--cursor` | `string` | Optional | Opaque continuation from this exact project page |
| `--limit` | `int` | Optional | Page size, 1..100 (default 50) |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream operations delivery list`

List one project page of exact UNKNOWN deliveries; observation is not write authority

```bash
workstream operations delivery list \
  <PROJECT_ID> \
  --cursor <CURSOR> \
  --limit <LIMIT_INT> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<PROJECT_ID>` | positional | Required | Positional argument `PROJECT_ID` |
| `--cursor` | `string` | Optional | Opaque continuation from this exact project page |
| `--limit` | `int` | Optional | Page size, 1..100 (default 50) |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream operations delivery reconcile`

Request one governed reconciliation child for an exact UNKNOWN event

```bash
workstream operations delivery reconcile \
  <PROJECT_ID> \
  <EVENT_ID> \
  --idempotency-key <IDEMPOTENCY_KEY_UUID> \
  --reason <REASON> \
  --abandon-unknown \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<PROJECT_ID>` | positional | Required | Positional argument `PROJECT_ID` |
| `<EVENT_ID>` | positional | Required | Positional argument `EVENT_ID` |
| `--idempotency-key` | `string` | **Required** | Required caller-owned UUID; reuse unchanged only for manual replay |
| `--reason` | `string` | **Required** | Required operator explanation, 1..500 characters |
| `--abandon-unknown` | `bool` | Optional | Supersede the expired unresolved attempt and request another evaluation |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream operations review force-release`

Operator force-release of an active review lease

```bash
workstream operations review force-release \
  <LEASE_ID> \
  --idempotency-key <IDEMPOTENCY_KEY_UUID> \
  --reason <REASON> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<LEASE_ID>` | positional | Required | Positional argument `LEASE_ID` |
| `--idempotency-key` | `string` | **Required** | Required caller-owned UUID |
| `--reason` | `string` | **Required** | Required operational reason |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream operations review queue`

Inspect project human review queue entries

```bash
workstream operations review queue \
  <PROJECT_ID> \
  --limit <LIMIT_INT> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<PROJECT_ID>` | positional | Required | Positional argument `PROJECT_ID` |
| `--limit` | `int` | Optional | Page size (1-100) (default 50) |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream operations task list`

List one status-only task page with current system Operator authority

```bash
workstream operations task list \
  <PROJECT_ID> \
  --cursor <CURSOR> \
  --limit <LIMIT_INT> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<PROJECT_ID>` | positional | Required | Positional argument `PROJECT_ID` |
| `--cursor` | `string` | Optional | Opaque continuation from this exact project page |
| `--limit` | `int` | Optional | Page size (1–100; keep unchanged when continuing) (default 50) |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream operations task locked-context`

Inspect only exact locked policy references

```bash
workstream operations task locked-context \
  <PROJECT_ID> \
  <TASK_ID> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<PROJECT_ID>` | positional | Required | Positional argument `PROJECT_ID` |
| `<TASK_ID>` | positional | Required | Positional argument `TASK_ID` |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

## `workstream profile`

### `workstream profile update`

Set or clear your human display name

```bash
workstream profile update \
  --clear-display-name \
  --display-name <DISPLAY_NAME> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `--clear-display-name` | `bool` | Optional | Clear your display name |
| `--display-name` | `string` | Optional | Set your display name |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

## `workstream project`

### `workstream project access`

Show your current authority for one project

```bash
workstream project access \
  <PROJECT_ID> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<PROJECT_ID>` | positional | Required | Positional argument `PROJECT_ID` |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream project active-guide`

Inspect the backend's current active-guide policy chain (not later-write authority)

```bash
workstream project active-guide \
  <PROJECT_ID> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<PROJECT_ID>` | positional | Required | Positional argument `PROJECT_ID` |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream project assignments`

List every claim in a project with its contributor

```bash
workstream project assignments \
  <PROJECT_ID> \
  --cursor <CURSOR> \
  --limit <LIMIT_INT> \
  --state <STATE> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<PROJECT_ID>` | positional | Required | Positional argument `PROJECT_ID` |
| `--cursor` | `string` | Optional | Opaque next cursor from the previous page (same filters) |
| `--limit` | `int` | Optional | Page size (1–100; keep unchanged when continuing) (default 50) |
| `--state` | `string` | Optional | active or closed |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream project checker-runs`

Read manager checker evidence, not acceptance

```bash
workstream project checker-runs \
  <PROJECT_ID> \
  <SUBMISSION_ID> \
  --cursor <CURSOR> \
  --limit <LIMIT_INT> \
  --run <RUN_UUID> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<PROJECT_ID>` | positional | Required | Positional argument `PROJECT_ID` |
| `<SUBMISSION_ID>` | positional | Required | Positional argument `SUBMISSION_ID` |
| `--cursor` | `string` | Optional | Opaque next cursor; no automatic pagination |
| `--limit` | `int` | Optional | Page size (1–100) (default 25) |
| `--run` | `string` | Optional | Exact checker-run UUID instead of a page |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream project contribution-policy create`

create an explicitly selected contribution policy under current project policy authority

```bash
workstream project contribution-policy create \
  <PROJECT_ID> \
  --idempotency-key <IDEMPOTENCY_KEY_UUID> \
  --input <PATH_TO_INPUT> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<PROJECT_ID>` | positional | Required | Positional argument `PROJECT_ID` |
| `--idempotency-key` | `string` | **Required** | Required caller-owned UUID for unchanged manual replay |
| `--input` | `string` | **Required** | Required public JSON file (at most 1MiB); create name or complete replacement rules |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

**`--input` Payload Schema (JSON):**

| Payload Field | Type | Requirement | Description |
| --- | --- | --- | --- |
| `name` | `string` | **Required** | Human-readable contribution policy name |

```json
{
  "name": "<CONTRIBUTION_POLICY_NAME>"
}
```

### `workstream project contribution-policy current`

Discover the current published and open draft selectors

```bash
workstream project contribution-policy current \
  <PROJECT_ID> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<PROJECT_ID>` | positional | Required | Positional argument `PROJECT_ID` |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream project contribution-policy list`

List every stored policy version with its draft, published or retired status, oldest first

```bash
workstream project contribution-policy list \
  <PROJECT_ID> \
  --cursor <CURSOR> \
  --limit <LIMIT_INT> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<PROJECT_ID>` | positional | Required | Positional argument `PROJECT_ID` |
| `--cursor` | `string` | Optional | Opaque next cursor from the previous page (same filters) |
| `--limit` | `int` | Optional | Page size (1–100; keep unchanged when continuing) (default 50) |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream project contribution-policy publish`

publish an explicitly selected contribution policy under current project policy authority

```bash
workstream project contribution-policy publish \
  <PROJECT_ID> \
  <POLICY_ID> \
  <VERSION_ID> \
  --idempotency-key <IDEMPOTENCY_KEY_UUID> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<PROJECT_ID>` | positional | Required | Positional argument `PROJECT_ID` |
| `<POLICY_ID>` | positional | Required | Positional argument `POLICY_ID` |
| `<VERSION_ID>` | positional | Required | Positional argument `VERSION_ID` |
| `--idempotency-key` | `string` | **Required** | Required caller-owned UUID for unchanged manual replay |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream project contribution-policy retire`

retire an explicitly selected contribution policy under current project policy authority

```bash
workstream project contribution-policy retire \
  <PROJECT_ID> \
  <POLICY_ID> \
  <VERSION_ID> \
  --idempotency-key <IDEMPOTENCY_KEY_UUID> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<PROJECT_ID>` | positional | Required | Positional argument `PROJECT_ID` |
| `<POLICY_ID>` | positional | Required | Positional argument `POLICY_ID` |
| `<VERSION_ID>` | positional | Required | Positional argument `VERSION_ID` |
| `--idempotency-key` | `string` | **Required** | Required caller-owned UUID for unchanged manual replay |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream project contribution-policy show`

Inspect the backend-selected version or an explicit historical version

```bash
workstream project contribution-policy show \
  <PROJECT_ID> \
  <POLICY_ID> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<PROJECT_ID>` | positional | Required | Positional argument `PROJECT_ID` |
| `<POLICY_ID>` | positional | Required | Positional argument `POLICY_ID` |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream project contribution-policy update`

update an explicitly selected contribution policy under current project policy authority

```bash
workstream project contribution-policy update \
  <PROJECT_ID> \
  <POLICY_ID> \
  <VERSION_ID> \
  --idempotency-key <IDEMPOTENCY_KEY_UUID> \
  --input <PATH_TO_INPUT> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<PROJECT_ID>` | positional | Required | Positional argument `PROJECT_ID` |
| `<POLICY_ID>` | positional | Required | Positional argument `POLICY_ID` |
| `<VERSION_ID>` | positional | Required | Positional argument `VERSION_ID` |
| `--idempotency-key` | `string` | **Required** | Required caller-owned UUID for unchanged manual replay |
| `--input` | `string` | **Required** | Required public JSON file (at most 1MiB); create name or complete replacement rules |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

**`--input` Payload Schema (JSON):**

| Payload Field | Type | Requirement | Description |
| --- | --- | --- | --- |
| `instrument_type` | `string | null` | Optional (required if any rule is paid) | Instrument type (e.g. fiat_currency or null when unpaid) |
| `unit_code` | `string | null` | Optional (required if any rule is paid) | Unit code (e.g. NGN, USD or null when unpaid) |
| `adapter_binding_id` | `UUID | null` | Optional (required if paid via adapter) | Active compensation adapter binding UUID or null |
| `rules` | `array[object]` | **Required** | Complete replacement rules array for accepted_submission / completed_review |
| `rules[].contribution_type` | `string` | **Required** | accepted_submission | completed_review |
| `rules[].compensation_mode` | `string` | **Required** | unpaid | fixed_paid | sized_paid |
| `rules[].quantity` | `decimal string | null` | Optional (used for fixed_paid) | Fixed payout amount string (e.g. "100.00") or null |
| `rules[].quantities` | `object | null` | Optional (used for sized_paid) | Sized amounts {"small": "<AMT>", "medium": "<AMT>", "large": "<AMT>"} or null |

```json
{
  "instrument_type": "<INSTRUMENT_TYPE_OR_NULL>",
  "unit_code": "<UNIT_CODE_OR_NULL>",
  "adapter_binding_id": "<ADAPTER_BINDING_UUID_OR_NULL>",
  "rules": [
    {
      "contribution_type": "accepted_submission",
      "compensation_mode": "<unpaid|fixed_paid|sized_paid>",
      "quantity": "<AMOUNT_OR_NULL>",
      "quantities": {
        "small": "<SMALL_AMOUNT>",
        "medium": "<MEDIUM_AMOUNT>",
        "large": "<LARGE_AMOUNT>"
      }
    },
    {
      "contribution_type": "completed_review",
      "compensation_mode": "<unpaid|fixed_paid>",
      "quantity": "<AMOUNT_OR_NULL>",
      "quantities": null
    }
  ]
}
```

### `workstream project contributions`

Read complete earned contribution evidence (not fulfillment status)

```bash
workstream project contributions \
  <PROJECT_ID> \
  --csv <PATH_TO_CSV> \
  --recorded-before <RECORDED_BEFORE> \
  --recorded-from <RECORDED_FROM> \
  --type <TYPE> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<PROJECT_ID>` | positional | Required | Positional argument `PROJECT_ID` |
| `--csv` | `string` | Optional | Save exact server CSV to a new private file; never overwrite |
| `--recorded-before` | `string` | Optional | Exclusive RFC3339 recorded time |
| `--recorded-from` | `string` | Optional | Inclusive RFC3339 recorded time |
| `--type` | `string` | Optional | Filter accepted_submission or completed_review evidence |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream project create`

Create a draft project shell (not an approved guide)

```bash
workstream project create \
  --idempotency-key <IDEMPOTENCY_KEY_UUID> \
  --description <DESCRIPTION> \
  --name <NAME> \
  --slug <SLUG> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `--idempotency-key` | `string` | **Required** | Required caller-owned UUID; retain with unchanged fields for manual replay |
| `--description` | `string` | Optional | Optional project description |
| `--name` | `string` | Optional | Project name (at most 200 characters) |
| `--slug` | `string` | Optional | Project slug (at most 120 characters; preserved unchanged) |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream project guide activate`

Activate exactly selected, separately approved guide policies

```bash
workstream project guide activate \
  <PROJECT_ID> \
  <GUIDE_ID> \
  --idempotency-key <IDEMPOTENCY_KEY_UUID> \
  --input <PATH_TO_INPUT> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<PROJECT_ID>` | positional | Required | Positional argument `PROJECT_ID` |
| `<GUIDE_ID>` | positional | Required | Positional argument `GUIDE_ID` |
| `--idempotency-key` | `string` | **Required** | Required caller-owned UUID; retain with unchanged input for manual replay |
| `--input` | `string` | **Required** | Required public activation JSON with exact inspected selections (at most 1MiB) |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

**`--input` Payload Schema (JSON):**

| Payload Field | Type | Requirement | Description |
| --- | --- | --- | --- |
| `target` | `object` | **Required** | Exact PostPolicyTarget copied from post-policy inspection |
| `post_approval_operation_id` | `UUID` | **Required** | Exact post-policy approval operation UUID |
| `post_approval_output_digest` | `sha256` | **Required** | Exact post-policy approval output digest |
| `guide_mutation_generation` | `int` | **Required** | Current draft guide mutation generation integer (> 0) |
| `review` | `object` | **Required** | Selected review policy {policy_id, generation, policy_hash} |
| `revision` | `object` | **Required** | Selected revision policy {policy_id, generation, policy_hash} |
| `contribution_policy_id` | `UUID` | **Required** | Published contribution policy UUID |
| `contribution_policy_version_id` | `UUID` | **Required** | Published contribution policy version UUID |
| `expected_previous_active_guide_id` | `UUID | null` | Optional (null for first active guide) | Current active guide UUID being superseded, or null |
| `expected_previous_active_guide_generation` | `int | null` | Optional (null for first active guide) | Current active guide generation integer, or null |

```json
{
  "target": "<POST_POLICY_TARGET_OBJECT_FROM_POST_POLICY_COMMAND>",
  "post_approval_operation_id": "<POST_APPROVAL_OPERATION_UUID>",
  "post_approval_output_digest": "sha256:<64_HEX_CHARS>",
  "guide_mutation_generation": 1,
  "review": {
    "policy_id": "<REVIEW_POLICY_UUID>",
    "generation": 1,
    "policy_hash": "sha256:<64_HEX_CHARS>"
  },
  "revision": {
    "policy_id": "<REVISION_POLICY_UUID>",
    "generation": 1,
    "policy_hash": "sha256:<64_HEX_CHARS>"
  },
  "contribution_policy_id": "<CONTRIBUTION_POLICY_UUID>",
  "contribution_policy_version_id": "<CONTRIBUTION_POLICY_VERSION_UUID>",
  "expected_previous_active_guide_id": "<PREVIOUS_ACTIVE_GUIDE_UUID_OR_NULL>",
  "expected_previous_active_guide_generation": null
}
```

### `workstream project guide approve-post`

Approve the exact post-submission policy (not guide activation)

```bash
workstream project guide approve-post \
  <PROJECT_ID> \
  <GUIDE_ID> \
  <COMPILATION_ID> \
  <POLICY_ID> \
  --idempotency-key <IDEMPOTENCY_KEY_UUID> \
  --input <PATH_TO_INPUT> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<PROJECT_ID>` | positional | Required | Positional argument `PROJECT_ID` |
| `<GUIDE_ID>` | positional | Required | Positional argument `GUIDE_ID` |
| `<COMPILATION_ID>` | positional | Required | Positional argument `COMPILATION_ID` |
| `<POLICY_ID>` | positional | Required | Positional argument `POLICY_ID` |
| `--idempotency-key` | `string` | **Required** | Required caller-owned UUID; retain with unchanged input for manual replay |
| `--input` | `string` | **Required** | Required public approval JSON file containing the inspected target (at most 1MiB) |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

**`--input` Payload Schema (JSON):**

| Payload Field | Type | Requirement | Description |
| --- | --- | --- | --- |
| `target` | `object` | **Required** | Exact PostPolicyTarget copied from workstream project guide post-policy |

```json
{
  "target": "<POST_POLICY_TARGET_OBJECT_FROM_POST_POLICY_COMMAND>"
}
```

### `workstream project guide approve-pre`

Approve the exact pre-submission proposal (not activation)

```bash
workstream project guide approve-pre \
  <PROJECT_ID> \
  <GUIDE_ID> \
  <COMPILATION_ID> \
  --idempotency-key <IDEMPOTENCY_KEY_UUID> \
  --input <PATH_TO_INPUT> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<PROJECT_ID>` | positional | Required | Positional argument `PROJECT_ID` |
| `<GUIDE_ID>` | positional | Required | Positional argument `GUIDE_ID` |
| `<COMPILATION_ID>` | positional | Required | Positional argument `COMPILATION_ID` |
| `--idempotency-key` | `string` | **Required** | Required caller-owned UUID; retain with unchanged input for manual replay |
| `--input` | `string` | **Required** | Required public approval JSON file (at most 1MiB); acknowledge warnings deliberately |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

**`--input` Payload Schema (JSON):**

| Payload Field | Type | Requirement | Description |
| --- | --- | --- | --- |
| `target` | `object` | **Required** | Exact ProposalTarget copied from workstream project guide proposal |
| `pre_submit_attachments` | `array[object]` | **Required** | Exactly 1 registered PRE checker attachment |
| `post_submit_attachments` | `array[object]` | **Required** | Exactly 1 registered POST checker attachment |
| `acknowledged_warning_hashes` | `array[sha256]` | Optional | Warning hashes from proposal.warning_hashes (default []) |
| `expected_previous_approval_operation_id` | `UUID | null` | Optional | Prior approval operation UUID when replacing an approval |
| `expected_previous_approval_output_digest` | `sha256 | null` | Optional | Prior approval output digest when replacing an approval |

```json
{
  "target": "<PROPOSAL_TARGET_OBJECT_FROM_PROPOSAL_COMMAND>",
  "pre_submit_attachments": [
    {
      "requirement_id": "<PRE_REQUIREMENT_ID>",
      "registry_entry_id": "<PRE_REGISTRY_ENTRY_UUID>",
      "registry_entry_digest": "sha256:<64_HEX_CHARS>",
      "configuration": { "<CONFIG_KEY>": "<CONFIG_VALUE>" }
    }
  ],
  "post_submit_attachments": [
    {
      "requirement_id": "<POST_REQUIREMENT_ID>",
      "registry_entry_id": "<POST_REGISTRY_ENTRY_UUID>",
      "registry_entry_digest": "sha256:<64_HEX_CHARS>",
      "configuration": { "<CONFIG_KEY>": "<CONFIG_VALUE>" }
    }
  ],
  "acknowledged_warning_hashes": [],
  "expected_previous_approval_operation_id": null,
  "expected_previous_approval_output_digest": null
}
```

### `workstream project guide approved`

Read or download the active approved contributor guide

```bash
workstream project guide approved \
  <PROJECT_ID> \
  --download <PATH_TO_DOWNLOAD_DIR> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<PROJECT_ID>` | positional | Required | Positional argument `PROJECT_ID` |
| `--download` | `string` | Optional | Download verified originals to an existing directory |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream project guide artifact-policy effective`

Inspect the current approved effective submission artifact policy

```bash
workstream project guide artifact-policy effective \
  <PROJECT_ID> \
  <GUIDE_ID> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<PROJECT_ID>` | positional | Required | Positional argument `PROJECT_ID` |
| `<GUIDE_ID>` | positional | Required | Positional argument `GUIDE_ID` |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream project guide artifact-policy list`

Inspect the newest 100 canonical policies; exact show reaches older retained IDs

```bash
workstream project guide artifact-policy list \
  <PROJECT_ID> \
  <GUIDE_ID> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<PROJECT_ID>` | positional | Required | Positional argument `PROJECT_ID` |
| `<GUIDE_ID>` | positional | Required | Positional argument `GUIDE_ID` |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream project guide artifact-policy show`

Inspect one exact retained submission artifact policy

```bash
workstream project guide artifact-policy show \
  <PROJECT_ID> \
  <GUIDE_ID> \
  <POLICY_ID> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<PROJECT_ID>` | positional | Required | Positional argument `PROJECT_ID` |
| `<GUIDE_ID>` | positional | Required | Positional argument `GUIDE_ID` |
| `<POLICY_ID>` | positional | Required | Positional argument `POLICY_ID` |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream project guide correct`

Save a correction of an exact guide proposal (does not dispatch)

```bash
workstream project guide correct \
  <PROJECT_ID> \
  <GUIDE_ID> \
  <COMPILATION_ID> \
  --idempotency-key <IDEMPOTENCY_KEY_UUID> \
  --input <PATH_TO_INPUT> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<PROJECT_ID>` | positional | Required | Positional argument `PROJECT_ID` |
| `<GUIDE_ID>` | positional | Required | Positional argument `GUIDE_ID` |
| `<COMPILATION_ID>` | positional | Required | Positional argument `COMPILATION_ID` |
| `--idempotency-key` | `string` | **Required** | Required caller-owned UUID; retain with unchanged input for manual replay |
| `--input` | `string` | **Required** | Required public correction JSON file containing inspected target and reason (at most 1MiB) |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

**`--input` Payload Schema (JSON):**

| Payload Field | Type | Requirement | Description |
| --- | --- | --- | --- |
| `target` | `object` | **Required** | Exact ProposalTarget copied from workstream project guide proposal |
| `reason` | `string` | **Required** | Manager written correction feedback |

```json
{
  "target": "<PROPOSAL_TARGET_OBJECT_FROM_PROPOSAL_COMMAND>",
  "reason": "<CORRECTION_FEEDBACK_TEXT>"
}
```

### `workstream project guide correct-post`

Request a saved evaluation-policy correction successor (does not dispatch)

```bash
workstream project guide correct-post \
  <PROJECT_ID> \
  <GUIDE_ID> \
  <COMPILATION_ID> \
  <POLICY_ID> \
  --idempotency-key <IDEMPOTENCY_KEY_UUID> \
  --input <PATH_TO_INPUT> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<PROJECT_ID>` | positional | Required | Positional argument `PROJECT_ID` |
| `<GUIDE_ID>` | positional | Required | Positional argument `GUIDE_ID` |
| `<COMPILATION_ID>` | positional | Required | Positional argument `COMPILATION_ID` |
| `<POLICY_ID>` | positional | Required | Positional argument `POLICY_ID` |
| `--idempotency-key` | `string` | **Required** | Required caller-owned UUID; retain with unchanged input for manual replay |
| `--input` | `string` | **Required** | Required public correction JSON file containing inspected target and reason (at most 1MiB) |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

**`--input` Payload Schema (JSON):**

| Payload Field | Type | Requirement | Description |
| --- | --- | --- | --- |
| `target` | `object` | **Required** | Exact PostPolicyTarget copied from workstream project guide post-policy |
| `reason` | `string` | **Required** | Manager written correction feedback for derived post-submit policy |

```json
{
  "target": "<POST_POLICY_TARGET_OBJECT_FROM_POST_POLICY_COMMAND>",
  "reason": "<CORRECTION_FEEDBACK_TEXT>"
}
```

### `workstream project guide create`

Declare a draft guide, examples and document upload targets

```bash
workstream project guide create \
  <PROJECT_ID> \
  --idempotency-key <IDEMPOTENCY_KEY_UUID> \
  --input <PATH_TO_INPUT> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<PROJECT_ID>` | positional | Required | Positional argument `PROJECT_ID` |
| `--idempotency-key` | `string` | **Required** | Required caller-owned UUID; retain with unchanged input for manual replay |
| `--input` | `string` | **Required** | Required regular UTF-8 JSON file containing the public guide declaration (at most 1MiB) |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

**`--input` Payload Schema (JSON):**

| Payload Field | Type | Requirement | Description |
| --- | --- | --- | --- |
| `version` | `string` | **Required** | Unique guide version label (e.g. terminal-systems-mvp-1) |
| `change_summary` | `string | null` | Optional | Summary of what changed in this guide version |
| `task_examples` | `array[object]` | **Required** | Non-empty list of example tasks ({content, title?, labels?}) |
| `documents` | `array[object]` | **Required** | Declared guide documents to upload ({label, media_type}) |

```json
{
  "version": "<GUIDE_VERSION_LABEL>",
  "change_summary": "<OPTIONAL_CHANGE_SUMMARY_OR_NULL>",
  "task_examples": [
    {
      "title": "<OPTIONAL_EXAMPLE_TITLE>",
      "content": "<EXAMPLE_TASK_CONTENT>",
      "labels": ["<OPTIONAL_LABEL_1>"]
    }
  ],
  "documents": [
    {
      "label": "<DOCUMENT_FILENAME_OR_LABEL>",
      "media_type": "<text/markdown|application/pdf|application/vnd.openxmlformats-officedocument.wordprocessingml.document|application/vnd.openxmlformats-officedocument.presentationml.presentation>"
    }
  ]
}
```

### `workstream project guide dispatch-correction`

Explicitly dispatch a saved correction; report status, not completion

```bash
workstream project guide dispatch-correction \
  <PROJECT_ID> \
  <GUIDE_ID> \
  <COMPILATION_ID> \
  --input <PATH_TO_INPUT> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<PROJECT_ID>` | positional | Required | Positional argument `PROJECT_ID` |
| `<GUIDE_ID>` | positional | Required | Positional argument `GUIDE_ID` |
| `<COMPILATION_ID>` | positional | Required | Positional argument `COMPILATION_ID` |
| `--input` | `string` | **Required** | Required saved GuideProposalCorrectionReceipt JSON file (at most 1MiB); no new idempotency key |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

**`--input` Payload Schema (JSON):**

| Payload Field | Type | Requirement | Description |
| --- | --- | --- | --- |
| `saved_correction_receipt` | `object` | **Required** | Exact JSON receipt file saved from workstream project guide correct |

```json
<SAVED_JSON_RECEIPT_FROM_WORKSTREAM_PROJECT_GUIDE_CORRECT>
```

### `workstream project guide document`

Download one uploaded guide original, verified against its declared SHA-256

```bash
workstream project guide document \
  <PROJECT_ID> \
  <GUIDE_ID> \
  <DOCUMENT_ID> \
  --download <PATH_TO_DOWNLOAD_DIR> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<PROJECT_ID>` | positional | Required | Positional argument `PROJECT_ID` |
| `<GUIDE_ID>` | positional | Required | Positional argument `GUIDE_ID` |
| `<DOCUMENT_ID>` | positional | Required | Positional argument `DOCUMENT_ID` |
| `--download` | `string` | **Required** | Required existing directory for the verified original (never overwrite) |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream project guide edit`

Edit mutable summary fields on an exact draft guide

```bash
workstream project guide edit \
  <PROJECT_ID> \
  <GUIDE_ID> \
  --idempotency-key <IDEMPOTENCY_KEY_UUID> \
  --input <PATH_TO_INPUT> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<PROJECT_ID>` | positional | Required | Positional argument `PROJECT_ID` |
| `<GUIDE_ID>` | positional | Required | Positional argument `GUIDE_ID` |
| `--idempotency-key` | `string` | **Required** | Required caller-owned UUID; retain with unchanged input for manual replay |
| `--input` | `string` | **Required** | Required regular public guide edit JSON file (at most 1MiB) |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

**`--input` Payload Schema (JSON):**

| Payload Field | Type | Requirement | Description |
| --- | --- | --- | --- |
| `change_summary` | `string | null` | Optional | Updated mutable change summary on the draft guide |

```json
{
  "change_summary": "<UPDATED_CHANGE_SUMMARY_OR_NULL>"
}
```

### `workstream project guide list`

List the project's guide versions and their stored status

```bash
workstream project guide list \
  <PROJECT_ID> \
  --cursor <CURSOR> \
  --limit <LIMIT_INT> \
  --status <STATUS> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<PROJECT_ID>` | positional | Required | Positional argument `PROJECT_ID` |
| `--cursor` | `string` | Optional | Opaque next cursor from the previous page (same filters) |
| `--limit` | `int` | Optional | Page size (1–100; keep unchanged when continuing) (default 50) |
| `--status` | `string` | Optional | draft, active or superseded |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream project guide post-policy`

Inspect an exact derived evaluation policy (does not approve or activate)

```bash
workstream project guide post-policy \
  <PROJECT_ID> \
  <GUIDE_ID> \
  <COMPILATION_ID> \
  <POLICY_ID> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<PROJECT_ID>` | positional | Required | Positional argument `PROJECT_ID` |
| `<GUIDE_ID>` | positional | Required | Positional argument `GUIDE_ID` |
| `<COMPILATION_ID>` | positional | Required | Positional argument `COMPILATION_ID` |
| `<POLICY_ID>` | positional | Required | Positional argument `POLICY_ID` |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream project guide pre-submit-policy`

Inspect the current compiled pre-submit checker summary

```bash
workstream project guide pre-submit-policy \
  <PROJECT_ID> \
  <GUIDE_ID> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<PROJECT_ID>` | positional | Required | Positional argument `PROJECT_ID` |
| `<GUIDE_ID>` | positional | Required | Positional argument `GUIDE_ID` |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream project guide proposal`

Inspect an exact finalized proposal (does not approve or activate)

```bash
workstream project guide proposal \
  <PROJECT_ID> \
  <GUIDE_ID> \
  <COMPILATION_ID> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<PROJECT_ID>` | positional | Required | Positional argument `PROJECT_ID` |
| `<GUIDE_ID>` | positional | Required | Positional argument `GUIDE_ID` |
| `<COMPILATION_ID>` | positional | Required | Positional argument `COMPILATION_ID` |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream project guide readiness`

Dry-run activation: ready, or the unmet conditions it evaluates (writes nothing)

```bash
workstream project guide readiness \
  <PROJECT_ID> \
  <GUIDE_ID> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<PROJECT_ID>` | positional | Required | Positional argument `PROJECT_ID` |
| `<GUIDE_ID>` | positional | Required | Positional argument `GUIDE_ID` |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream project guide set-review-policy`

Set exact draft-guide review policy with a caller-owned precondition

```bash
workstream project guide set-review-policy \
  <PROJECT_ID> \
  <GUIDE_ID> \
  --idempotency-key <IDEMPOTENCY_KEY_UUID> \
  --if-match <IF_MATCH> \
  --input <PATH_TO_INPUT> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<PROJECT_ID>` | positional | Required | Positional argument `PROJECT_ID` |
| `<GUIDE_ID>` | positional | Required | Positional argument `GUIDE_ID` |
| `--idempotency-key` | `string` | **Required** | Required caller-owned UUID; retain with unchanged input and If-Match for manual replay |
| `--if-match` | `string` | **Required** | Required exact selected-policy ETag, or quoted no-current-policy sentinel |
| `--input` | `string` | **Required** | Required regular public review policy JSON file (at most 1MiB) |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

**`--input` Payload Schema (JSON):**

| Payload Field | Type | Requirement | Description |
| --- | --- | --- | --- |
| `human_review_required` | `boolean` | **Required** | true (human review required) or false (auto-accept on passing required checks) |
| `review_preference_window_seconds` | `int` | **Required** | Prior-reviewer preference window in seconds (e.g. 3600) |
| `review_lease_duration_seconds` | `int` | **Required** | Active review lease TTL in seconds (e.g. 1800) |
| `max_active_review_leases_per_reviewer` | `int` | Optional | Concurrent active review leases per reviewer (default 1) |
| `self_review_allowed` | `boolean` | Optional | Whether submitter may review own work (default false) |
| `finding_evidence_requirement` | `string` | Optional | optional | required_for_blocking | required_for_all |
| `requires_second_review` | `boolean` | Optional | Whether a second independent review is required (default false) |
| `allowed_decisions` | `array[string]` | Optional | Subset/full list of ["accept", "needs_revision", "reject"] |
| `minimum_finding_fields` | `array[string]` | Optional | Additional required finding fields (default []) |

```json
{
  "human_review_required": true,
  "review_preference_window_seconds": 3600,
  "review_lease_duration_seconds": 1800,
  "max_active_review_leases_per_reviewer": 1,
  "self_review_allowed": false,
  "finding_evidence_requirement": "<optional|required_for_blocking|required_for_all>",
  "requires_second_review": false,
  "allowed_decisions": ["accept", "needs_revision", "reject"],
  "minimum_finding_fields": []
}
```

### `workstream project guide set-revision-policy`

Set exact draft-guide revision policy with a caller-owned precondition

```bash
workstream project guide set-revision-policy \
  <PROJECT_ID> \
  <GUIDE_ID> \
  --idempotency-key <IDEMPOTENCY_KEY_UUID> \
  --if-match <IF_MATCH> \
  --input <PATH_TO_INPUT> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<PROJECT_ID>` | positional | Required | Positional argument `PROJECT_ID` |
| `<GUIDE_ID>` | positional | Required | Positional argument `GUIDE_ID` |
| `--idempotency-key` | `string` | **Required** | Required caller-owned UUID; retain with unchanged input and If-Match for manual replay |
| `--if-match` | `string` | **Required** | Required exact selected-policy ETag, or quoted no-current-policy sentinel |
| `--input` | `string` | **Required** | Required regular public revision policy JSON file (at most 1MiB) |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

**`--input` Payload Schema (JSON):**

| Payload Field | Type | Requirement | Description |
| --- | --- | --- | --- |
| `max_revision_rounds` | `int` | **Required** | Maximum allowed revision rounds (e.g. 3) |
| `revision_deadline_hours` | `int` | **Required** | Hours allowed per revision round (e.g. 48) |
| `allowed_resubmission_states` | `array[string]` | Optional | States allowing resubmission (default ["needs_revision"]) |
| `reviewer_reassignment_rule` | `string | null` | Optional | Optional reviewer reassignment rule or null |

```json
{
  "max_revision_rounds": 3,
  "revision_deadline_hours": 48,
  "allowed_resubmission_states": ["needs_revision"],
  "reviewer_reassignment_rule": null
}
```

### `workstream project guide setup`

Inspect latest guide setup (does not approve or activate)

```bash
workstream project guide setup \
  <PROJECT_ID> \
  <GUIDE_ID> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<PROJECT_ID>` | positional | Required | Positional argument `PROJECT_ID` |
| `<GUIDE_ID>` | positional | Required | Positional argument `GUIDE_ID` |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream project guide setup-start`

Explicitly trigger guide setup using the LLM assistant or uploaded manager rules

```bash
workstream project guide setup-start \
  <PROJECT_ID> \
  <GUIDE_ID> \
  --idempotency-key <IDEMPOTENCY_KEY_UUID> \
  --mode <MODE> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<PROJECT_ID>` | positional | Required | Positional argument `PROJECT_ID` |
| `<GUIDE_ID>` | positional | Required | Positional argument `GUIDE_ID` |
| `--idempotency-key` | `string` | **Required** | Required caller-owned UUID; retain with the exact command, project, guide, and mode for manual replay |
| `--mode` | `string` | Optional | Setup mode: assistant (configured LLM setup agent) or manager_authored (uploaded manager rules without inference) (default "assistant") |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream project guide show`

Read one guide, its declared documents and selected policies

```bash
workstream project guide show \
  <PROJECT_ID> \
  <GUIDE_ID> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<PROJECT_ID>` | positional | Required | Positional argument `PROJECT_ID` |
| `<GUIDE_ID>` | positional | Required | Positional argument `GUIDE_ID` |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream project guide sufficiency list`

Inspect the newest 100 canonical reports; exact show reaches older retained IDs

```bash
workstream project guide sufficiency list \
  <PROJECT_ID> \
  <GUIDE_ID> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<PROJECT_ID>` | positional | Required | Positional argument `PROJECT_ID` |
| `<GUIDE_ID>` | positional | Required | Positional argument `GUIDE_ID` |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream project guide sufficiency show`

Inspect one exact retained sufficiency report

```bash
workstream project guide sufficiency show \
  <PROJECT_ID> \
  <GUIDE_ID> \
  <REPORT_ID> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<PROJECT_ID>` | positional | Required | Positional argument `PROJECT_ID` |
| `<GUIDE_ID>` | positional | Required | Positional argument `GUIDE_ID` |
| `<REPORT_ID>` | positional | Required | Positional argument `REPORT_ID` |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream project guide upload`

Upload one declared guide original (not approval or activation)

```bash
workstream project guide upload \
  <PROJECT_ID> \
  <GUIDE_ID> \
  <DOCUMENT_ID> \
  --file <PATH_TO_FILE> \
  --idempotency-key <IDEMPOTENCY_KEY_UUID> \
  --media-type <MEDIA_TYPE> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<PROJECT_ID>` | positional | Required | Positional argument `PROJECT_ID` |
| `<GUIDE_ID>` | positional | Required | Positional argument `GUIDE_ID` |
| `<DOCUMENT_ID>` | positional | Required | Positional argument `DOCUMENT_ID` |
| `--file` | `string` | **Required** | Required regular original file; keep its bytes unchanged for manual replay |
| `--idempotency-key` | `string` | **Required** | Required caller-owned UUID; no automatic retry |
| `--media-type` | `string` | **Required** | Required exact declared PDF, DOCX, PPTX or Markdown media type |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream project import-batches`

List a project's task import batches with state and member counts

```bash
workstream project import-batches \
  <PROJECT_ID> \
  --cursor <CURSOR> \
  --limit <LIMIT_INT> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<PROJECT_ID>` | positional | Required | Positional argument `PROJECT_ID` |
| `--cursor` | `string` | Optional | Opaque next cursor from the previous page (same filters) |
| `--limit` | `int` | Optional | Page size (1–100; keep unchanged when continuing) (default 50) |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream project list`

List one minimal project catalogue page under system authority

```bash
workstream project list \
  --cursor <CURSOR> \
  --limit <LIMIT_INT> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `--cursor` | `string` | Optional | Opaque next cursor from the previous page (same filters) |
| `--limit` | `int` | Optional | Page size (1–100; keep unchanged when continuing) (default 50) |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream project role-grant candidates`

Discover one authorized page of potential grant targets (not qualification)

```bash
workstream project role-grant candidates \
  <PROJECT_ID> \
  --cursor <CURSOR> \
  --limit <LIMIT_INT> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<PROJECT_ID>` | positional | Required | Positional argument `PROJECT_ID` |
| `--cursor` | `string` | Optional | Opaque continuation; keep project and limit unchanged |
| `--limit` | `int` | Optional | Page size (1–100; keep unchanged when continuing) (default 50) |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream project role-grant issue`

issue one exact-project Submitter/Reviewer grant through AUTH

```bash
workstream project role-grant issue \
  <PROJECT_ID> \
  --idempotency-key <IDEMPOTENCY_KEY_UUID> \
  --input <PATH_TO_INPUT> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<PROJECT_ID>` | positional | Required | Positional argument `PROJECT_ID` |
| `--idempotency-key` | `string` | **Required** | Required caller-owned UUID for unchanged manual replay |
| `--input` | `string` | **Required** | Required public decision JSON; qualification and reason are caller-supplied |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

**`--input` Payload Schema (JSON):**

| Payload Field | Type | Requirement | Description |
| --- | --- | --- | --- |
| `target_actor_profile_id` | `UUID | null` | Optional (provide this OR target_actor_email) | Target contributor actor profile UUID |
| `target_actor_email` | `string | null` | Optional (provide this OR target_actor_profile_id) | Target verified human email address |
| `role` | `string` | **Required** | Project role: submitter | reviewer |
| `qualification` | `object` | Optional | Qualification snapshot {skills_snapshot, reputation_snapshot, prior_project_work_refs, external_expertise_refs} |
| `reason` | `string` | **Required** | Non-blank grant reason |

```json
{
  "target_actor_profile_id": "<ACTOR_PROFILE_UUID_OR_OMIT>",
  "target_actor_email": "<VERIFIED_EMAIL_OR_OMIT>",
  "role": "<submitter|reviewer>",
  "qualification": {
    "skills_snapshot": {
      "availability": "<available|unavailable>",
      "reference_ids": ["<OPTIONAL_REF_ID>"],
      "unavailable_reason": "<REASON_IF_UNAVAILABLE_OR_NULL>"
    },
    "reputation_snapshot": {
      "availability": "<available|unavailable>",
      "reference_ids": [],
      "unavailable_reason": "<REASON_IF_UNAVAILABLE_OR_NULL>"
    },
    "prior_project_work_refs": [],
    "external_expertise_refs": []
  },
  "reason": "<REASON_TEXT>"
}
```

### `workstream project role-grant list`

Inspect one authorized page of retained project grants

```bash
workstream project role-grant list \
  <PROJECT_ID> \
  --cursor <CURSOR> \
  --limit <LIMIT_INT> \
  --role <ROLE> \
  --status <STATUS> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<PROJECT_ID>` | positional | Required | Positional argument `PROJECT_ID` |
| `--cursor` | `string` | Optional | Opaque continuation; keep project and filters unchanged |
| `--limit` | `int` | Optional | Page size (1–100; keep unchanged when continuing) (default 50) |
| `--role` | `string` | Optional | Optional submitter or reviewer filter |
| `--status` | `string` | Optional | Optional active or revoked filter |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream project role-grant revoke`

revoke one exact-project Submitter/Reviewer grant through AUTH

```bash
workstream project role-grant revoke \
  <PROJECT_ID> \
  <GRANT_ID> \
  --idempotency-key <IDEMPOTENCY_KEY_UUID> \
  --input <PATH_TO_INPUT> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<PROJECT_ID>` | positional | Required | Positional argument `PROJECT_ID` |
| `<GRANT_ID>` | positional | Required | Positional argument `GRANT_ID` |
| `--idempotency-key` | `string` | **Required** | Required caller-owned UUID for unchanged manual replay |
| `--input` | `string` | **Required** | Required public decision JSON; qualification and reason are caller-supplied |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

**`--input` Payload Schema (JSON):**

| Payload Field | Type | Requirement | Description |
| --- | --- | --- | --- |
| `reason` | `string` | **Required** | Non-blank revocation reason |

```json
{
  "reason": "<REASON_TEXT>"
}
```

### `workstream project role-grant show`

Inspect one exact retained grant and its qualification history

```bash
workstream project role-grant show \
  <PROJECT_ID> \
  <GRANT_ID> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<PROJECT_ID>` | positional | Required | Positional argument `PROJECT_ID` |
| `<GRANT_ID>` | positional | Required | Positional argument `GRANT_ID` |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream project show`

Inspect the project fields your current authority permits

```bash
workstream project show \
  <PROJECT_ID> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<PROJECT_ID>` | positional | Required | Positional argument `PROJECT_ID` |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream project submission`

Read one exact manager Submission and its locked lineage

```bash
workstream project submission \
  <PROJECT_ID> \
  <SUBMISSION_ID> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<PROJECT_ID>` | positional | Required | Positional argument `PROJECT_ID` |
| `<SUBMISSION_ID>` | positional | Required | Positional argument `SUBMISSION_ID` |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream project submissions`

List every attempt in a project with its submitter and stored outcome

```bash
workstream project submissions \
  <PROJECT_ID> \
  --cursor <CURSOR> \
  --limit <LIMIT_INT> \
  --status <STATUS> \
  --submitter <SUBMITTER_UUID> \
  --task <TASK> \
  --updated-since <UPDATED_SINCE> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<PROJECT_ID>` | positional | Required | Positional argument `PROJECT_ID` |
| `--cursor` | `string` | Optional | Opaque next cursor from the previous page (same filters) |
| `--limit` | `int` | Optional | Page size (1–100; keep unchanged when continuing) (default 50) |
| `--status` | `string` | Optional | evaluation_pending, review_pending, accepted, needs_revision or rejected |
| `--submitter` | `string` | Optional | Only attempts by this actor UUID |
| `--task` | `string` | Optional | Only this task |
| `--updated-since` | `string` | Optional | Only rows changed at or after this RFC 3339 time |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream project summary`

Count a project's tasks, claims and attempts

```bash
workstream project summary \
  <PROJECT_ID> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<PROJECT_ID>` | positional | Required | Positional argument `PROJECT_ID` |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream project task create`

Create one draft task under current project-manager authority

```bash
workstream project task create \
  <PROJECT_ID> \
  --idempotency-key <IDEMPOTENCY_KEY_UUID> \
  --input <PATH_TO_INPUT> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<PROJECT_ID>` | positional | Required | Positional argument `PROJECT_ID` |
| `--idempotency-key` | `string` | **Required** | Required caller-owned UUID for unchanged manual replay |
| `--input` | `string` | **Required** | Required public TaskCreate JSON file (at most 1MiB) |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

**`--input` Payload Schema (JSON):**

| Payload Field | Type | Requirement | Description |
| --- | --- | --- | --- |
| `title` | `string` | **Required** | Task title |
| `description` | `string` | **Required** | Task instructions / markdown brief |
| `task_size` | `string` | **Required** | small | medium | large |
| `external_task_id` | `string | null` | Optional | Caller external reference ID |
| `task_type` | `string | null` | Optional | Optional task type label |
| `difficulty` | `string | null` | Optional | Optional difficulty label |
| `skill_tags` | `array[string]` | Optional | Optional skill tags |
| `estimated_time_minutes` | `int | null` | Optional | Optional estimated duration in minutes |
| `acceptance_criteria` | `string | null` | Optional | Optional acceptance criteria text |
| `rejection_criteria` | `string | null` | Optional | Optional rejection criteria text |
| `deadline_at` | `RFC3339 | null` | Optional | Optional ISO-8601 UTC deadline timestamp |

```json
{
  "title": "<TASK_TITLE>",
  "description": "<TASK_DESCRIPTION_MARKDOWN>",
  "task_size": "<small|medium|large>",
  "external_task_id": "<OPTIONAL_EXTERNAL_ID_OR_NULL>",
  "task_type": "<OPTIONAL_TASK_TYPE_OR_NULL>",
  "difficulty": "<OPTIONAL_DIFFICULTY_OR_NULL>",
  "skill_tags": ["<OPTIONAL_TAG_1>"],
  "estimated_time_minutes": 30,
  "acceptance_criteria": "<OPTIONAL_ACCEPTANCE_CRITERIA_OR_NULL>",
  "rejection_criteria": "<OPTIONAL_REJECTION_CRITERIA_OR_NULL>",
  "deadline_at": "<OPTIONAL_RFC3339_UTC_TIMESTAMP_OR_NULL>"
}
```

### `workstream project task edit`

Edit one draft task under current project-manager authority

```bash
workstream project task edit \
  <PROJECT_ID> \
  <TASK_ID> \
  --idempotency-key <IDEMPOTENCY_KEY_UUID> \
  --if-match <IF_MATCH> \
  --input <PATH_TO_INPUT> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<PROJECT_ID>` | positional | Required | Positional argument `PROJECT_ID` |
| `<TASK_ID>` | positional | Required | Positional argument `TASK_ID` |
| `--idempotency-key` | `string` | **Required** | Required caller-owned UUID for unchanged manual replay |
| `--if-match` | `string` | **Required** | Required ETag from workstream project task PROJECT_ID TASK_ID |
| `--input` | `string` | **Required** | Required TaskDraftChanges JSON file (at most 1MiB) |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

**`--input` Payload Schema (JSON):**

| Payload Field | Type | Requirement | Description |
| --- | --- | --- | --- |
| `title` | `string` | Optional | Updated draft task title |
| `description` | `string` | Optional | Updated draft task description |
| `task_size` | `string` | Optional | Updated size: small | medium | large |
| `external_task_id` | `string | null` | Optional | Updated external reference ID |
| `task_type` | `string | null` | Optional | Updated task type |
| `difficulty` | `string | null` | Optional | Updated difficulty |
| `skill_tags` | `array[string]` | Optional | Updated skill tags |
| `estimated_time_minutes` | `int | null` | Optional | Updated estimated minutes |
| `acceptance_criteria` | `string | null` | Optional | Updated acceptance criteria |
| `rejection_criteria` | `string | null` | Optional | Updated rejection criteria |
| `deadline_at` | `RFC3339 | null` | Optional | Updated ISO-8601 UTC deadline |

```json
{
  "title": "<UPDATED_TASK_TITLE>",
  "description": "<UPDATED_TASK_DESCRIPTION>",
  "task_size": "<small|medium|large>",
  "external_task_id": "<OPTIONAL_EXTERNAL_ID_OR_NULL>",
  "task_type": "<OPTIONAL_TASK_TYPE_OR_NULL>",
  "difficulty": "<OPTIONAL_DIFFICULTY_OR_NULL>",
  "skill_tags": ["<OPTIONAL_TAG_1>"],
  "estimated_time_minutes": 30,
  "acceptance_criteria": "<OPTIONAL_ACCEPTANCE_CRITERIA_OR_NULL>",
  "rejection_criteria": "<OPTIONAL_REJECTION_CRITERIA_OR_NULL>",
  "deadline_at": "<OPTIONAL_RFC3339_UTC_TIMESTAMP_OR_NULL>"
}
```

### `workstream project task publish`

Validate, lock policies, and publish one draft task to ready

```bash
workstream project task publish \
  <PROJECT_ID> \
  <TASK_ID> \
  --idempotency-key <IDEMPOTENCY_KEY_UUID> \
  --reason <REASON> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<PROJECT_ID>` | positional | Required | Positional argument `PROJECT_ID` |
| `<TASK_ID>` | positional | Required | Positional argument `TASK_ID` |
| `--idempotency-key` | `string` | **Required** | Required caller-owned UUID for unchanged manual replay |
| `--reason` | `string` | Optional | Optional publication reason (at most 1000 UTF-8 characters) |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream project task repair-revision`

Explicitly repair the current revision context under fresh project-manager authority

```bash
workstream project task repair-revision \
  <PROJECT_ID> \
  <TASK_ID> \
  --idempotency-key <IDEMPOTENCY_KEY_UUID> \
  --reason <REASON> \
  --parent-preparation-id <PARENT_PREPARATION_ID_UUID> \
  --parent-preparation-sha256 <PARENT_PREPARATION_SHA256> \
  --routing-manifest-id <ROUTING_MANIFEST_ID_UUID> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<PROJECT_ID>` | positional | Required | Positional argument `PROJECT_ID` |
| `<TASK_ID>` | positional | Required | Positional argument `TASK_ID` |
| `--idempotency-key` | `string` | **Required** | Required caller-owned UUID for unchanged manual replay |
| `--reason` | `string` | **Required** | Required explanation for this exact repair |
| `--parent-preparation-id` | `string` | Optional | Exact blocked preparation UUID |
| `--parent-preparation-sha256` | `string` | Optional | Exact lowercase sha256 digest of blocked preparation |
| `--routing-manifest-id` | `string` | Optional | Missing-root routing manifest UUID (instead of parent pair) |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream project task show`

Inspect a task under project-manager authority

```bash
workstream project task show \
  <PROJECT_ID> \
  <TASK_ID> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<PROJECT_ID>` | positional | Required | Positional argument `PROJECT_ID` |
| `<TASK_ID>` | positional | Required | Positional argument `TASK_ID` |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream project task-batch convert-csv`

Convert local CSV briefs to uploadable JSON without contacting the server

```bash
workstream project task-batch convert-csv \
  --input <PATH_TO_INPUT> \
  --out <PATH_TO_OUT> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `--input` | `string` | **Required** | Required regular UTF-8 CSV file, at most 8MiB |
| `--out` | `string` | **Required** | Required new JSON file; existing files are never overwritten |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

**`--input` Payload Schema (CSV):**

| Payload Field | Type | Requirement | Description |
| --- | --- | --- | --- |
| `title` | `CSV column` | **Required** | Task title |
| `description` | `CSV column` | **Required** | Task description |
| `task_size` | `CSV column` | **Required** | small | medium | large |
| `external_task_id` | `CSV column` | Optional | External reference ID |
| `task_type` | `CSV column` | Optional | Task type label |
| `difficulty` | `CSV column` | Optional | Difficulty label |
| `skill_tags` | `CSV column` | Optional | Comma/semicolon-separated skill tags |
| `estimated_time_minutes` | `CSV column` | Optional | Integer minutes |
| `acceptance_criteria` | `CSV column` | Optional | Acceptance criteria |
| `rejection_criteria` | `CSV column` | Optional | Rejection criteria |
| `deadline_at` | `CSV column` | Optional | RFC3339 UTC timestamp |

```csv
title,description,task_size,external_task_id,task_type,difficulty,skill_tags,estimated_time_minutes,acceptance_criteria,rejection_criteria,deadline_at
"<TASK_TITLE>","<TASK_DESCRIPTION>","small","<EXT_ID>","<TYPE>","<DIFF>","tag1;tag2","30","<ACCEPT>","<REJECT>","<2026-12-31T23:59:59Z>"
```

### `workstream project task-batch import`

Import every task row from a JSON file into DRAFT; does not publish

```bash
workstream project task-batch import \
  <PROJECT_ID> \
  --idempotency-key <IDEMPOTENCY_KEY_UUID> \
  --input <PATH_TO_INPUT> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<PROJECT_ID>` | positional | Required | Positional argument `PROJECT_ID` |
| `--idempotency-key` | `string` | **Required** | Required caller UUID; retain unchanged file and key for manual replay |
| `--input` | `string` | **Required** | Required canonical UTF-8 JSON file ({"tasks": [...]}) of at most 8MiB |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

**`--input` Payload Schema (JSON):**

| Payload Field | Type | Requirement | Description |
| --- | --- | --- | --- |
| `tasks` | `array[TaskCreate]` | **Required** | Array of task objects (same schema as workstream project task create) |
| `label` | `string | null` | Optional | Optional human label for the import batch |

```json
{
  "label": "<OPTIONAL_BATCH_LABEL>",
  "tasks": [
    {
      "title": "<TASK_TITLE>",
      "description": "<TASK_DESCRIPTION>",
      "task_size": "<small|medium|large>",
      "external_task_id": "<OPTIONAL_EXTERNAL_ID_OR_NULL>",
      "task_type": "<OPTIONAL_TASK_TYPE_OR_NULL>",
      "difficulty": "<OPTIONAL_DIFFICULTY_OR_NULL>",
      "skill_tags": ["<OPTIONAL_TAG_1>"],
      "estimated_time_minutes": 30,
      "acceptance_criteria": "<OPTIONAL_ACCEPTANCE_CRITERIA_OR_NULL>",
      "rejection_criteria": "<OPTIONAL_REJECTION_CRITERIA_OR_NULL>",
      "deadline_at": "<OPTIONAL_RFC3339_UTC_TIMESTAMP_OR_NULL>"
    }
  ]
}
```

### `workstream project task-batch publish`

Validate and publish every draft in this batch atomically

```bash
workstream project task-batch publish \
  <PROJECT_ID> \
  <BATCH_ID> \
  --idempotency-key <IDEMPOTENCY_KEY_UUID> \
  --reason <REASON> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<PROJECT_ID>` | positional | Required | Positional argument `PROJECT_ID` |
| `<BATCH_ID>` | positional | Required | Positional argument `BATCH_ID` |
| `--idempotency-key` | `string` | **Required** | Required caller UUID; manual unchanged-key replay requires every member still matches its original post-state |
| `--reason` | `string` | Optional | Optional publication reason (at most 1000 UTF-8 characters) |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream project task-batch source-download`

Download a verified source JSON original without overwrite

```bash
workstream project task-batch source-download \
  <PROJECT_ID> \
  <SOURCE_ID> \
  --download <PATH_TO_DOWNLOAD_DIR> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<PROJECT_ID>` | positional | Required | Positional argument `PROJECT_ID` |
| `<SOURCE_ID>` | positional | Required | Positional argument `SOURCE_ID` |
| `--download` | `string` | **Required** | Required existing directory for the verified JSON original (never overwrite) |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream project task-batch source-status`

Inspect retained JSON custody under current authority

```bash
workstream project task-batch source-status \
  <PROJECT_ID> \
  <SOURCE_ID> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<PROJECT_ID>` | positional | Required | Positional argument `PROJECT_ID` |
| `<SOURCE_ID>` | positional | Required | Positional argument `SOURCE_ID` |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream project task-batch status`

Read complete native membership, original creation and separate current states

```bash
workstream project task-batch status \
  <PROJECT_ID> \
  <BATCH_ID> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<PROJECT_ID>` | positional | Required | Positional argument `PROJECT_ID` |
| `<BATCH_ID>` | positional | Required | Positional argument `BATCH_ID` |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream project task-context`

Inspect exact manager task context under current project authority

```bash
workstream project task-context \
  <PROJECT_ID> \
  <TASK_ID> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<PROJECT_ID>` | positional | Required | Positional argument `PROJECT_ID` |
| `<TASK_ID>` | positional | Required | Positional argument `TASK_ID` |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream project task-locked-context`

Inspect exact manager task context under current project authority

```bash
workstream project task-locked-context \
  <PROJECT_ID> \
  <TASK_ID> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<PROJECT_ID>` | positional | Required | Positional argument `PROJECT_ID` |
| `<TASK_ID>` | positional | Required | Positional argument `TASK_ID` |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream project task-requirements`

Inspect exact manager task context under current project authority

```bash
workstream project task-requirements \
  <PROJECT_ID> \
  <TASK_ID> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<PROJECT_ID>` | positional | Required | Positional argument `PROJECT_ID` |
| `<TASK_ID>` | positional | Required | Positional argument `TASK_ID` |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream project task-submissions`

Read one page of a task's manager submission history

```bash
workstream project task-submissions \
  <PROJECT_ID> \
  <TASK_ID> \
  --cursor <CURSOR> \
  --limit <LIMIT_INT> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<PROJECT_ID>` | positional | Required | Positional argument `PROJECT_ID` |
| `<TASK_ID>` | positional | Required | Positional argument `TASK_ID` |
| `--cursor` | `string` | Optional | Opaque next cursor; no automatic pagination |
| `--limit` | `int` | Optional | Page size (1–100) (default 25) |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream project tasks`

List one page of tasks under project-manager authority

```bash
workstream project tasks \
  <PROJECT_ID> \
  --assignee <ASSIGNEE_UUID> \
  --cursor <CURSOR> \
  --import-batch <IMPORT_BATCH_UUID> \
  --limit <LIMIT_INT> \
  --status <STATUS> \
  --updated-since <UPDATED_SINCE> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<PROJECT_ID>` | positional | Required | Positional argument `PROJECT_ID` |
| `--assignee` | `string` | Optional | Only tasks currently assigned to this actor UUID |
| `--cursor` | `string` | Optional | Opaque next cursor from the previous page |
| `--import-batch` | `string` | Optional | Only members of this native import batch UUID |
| `--limit` | `int` | Optional | Page size (1–100; keep unchanged when continuing) (default 50) |
| `--status` | `string` | Optional | Only tasks in this status |
| `--updated-since` | `string` | Optional | Only tasks changed at or after this RFC 3339 time |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

## `workstream review`

### `workstream review chain`

Read the bounded human review chain for a task

```bash
workstream review chain \
  <TASK_ID> \
  --cursor <CURSOR> \
  --limit <LIMIT_INT> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<TASK_ID>` | positional | Required | Positional argument `TASK_ID` |
| `--cursor` | `string` | Optional | Opaque pagination cursor |
| `--limit` | `int` | Optional | Page size (1-50) (default 20) |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream review claim`

Claim a review offer and lock an immutable review packet

```bash
workstream review claim \
  --idempotency-key <IDEMPOTENCY_KEY_UUID> \
  --project-id <PROJECT_ID_UUID> \
  --queue-entry-id <QUEUE_ENTRY_ID_UUID> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `--idempotency-key` | `string` | **Required** | Required caller-owned UUID |
| `--project-id` | `string` | **Required** | Required project UUID |
| `--queue-entry-id` | `string` | **Required** | Required offered queue entry UUID |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream review context`

Inspect the locked review context, packet manifest, and prior findings

```bash
workstream review context \
  <LEASE_ID> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<LEASE_ID>` | positional | Required | Positional argument `LEASE_ID` |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream review current`

Inspect your active review lease or next eligible offer

```bash
workstream review current \
  --project-id <PROJECT_ID_UUID> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `--project-id` | `string` | **Required** | Required project UUID |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream review decide`

Submit an immutable accept, needs_revision, or reject review decision

```bash
workstream review decide \
  <LEASE_ID> \
  --idempotency-key <IDEMPOTENCY_KEY_UUID> \
  --payload-file <PAYLOAD_FILE> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<LEASE_ID>` | positional | Required | Positional argument `LEASE_ID` |
| `--idempotency-key` | `string` | **Required** | Required caller-owned UUID |
| `--payload-file` | `string` | Optional | Path to JSON review decision payload |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream review decline-preference`

Decline an active reviewer preference without resetting queue age

```bash
workstream review decline-preference \
  <QUEUE_ENTRY_ID> \
  --idempotency-key <IDEMPOTENCY_KEY_UUID> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<QUEUE_ENTRY_ID>` | positional | Required | Positional argument `QUEUE_ENTRY_ID` |
| `--idempotency-key` | `string` | **Required** | Required caller-owned UUID |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream review download-guide`

Download a locked guide document from an active review packet

```bash
workstream review download-guide \
  <LEASE_ID> \
  <INGEST_ID> \
  --out <PATH_TO_OUT> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<LEASE_ID>` | positional | Required | Positional argument `LEASE_ID` |
| `<INGEST_ID>` | positional | Required | Positional argument `INGEST_ID` |
| `--out` | `string` | Optional | Destination file path |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream review download-submission`

Download the locked submission ZIP for an active review lease

```bash
workstream review download-submission \
  <LEASE_ID> \
  --out <PATH_TO_OUT> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<LEASE_ID>` | positional | Required | Positional argument `LEASE_ID` |
| `--out` | `string` | Optional | Destination file path |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream review release`

Voluntarily release your active review lease back to the queue

```bash
workstream review release \
  <LEASE_ID> \
  --idempotency-key <IDEMPOTENCY_KEY_UUID> \
  --reason <REASON> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<LEASE_ID>` | positional | Required | Positional argument `LEASE_ID` |
| `--idempotency-key` | `string` | **Required** | Required caller-owned UUID |
| `--reason` | `string` | **Required** | Required reason for release |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

## `workstream submission`

### `workstream submission findings`

Read contributor-visible checker runs or one exact run; not acceptance

```bash
workstream submission findings \
  <SUBMISSION_ID> \
  --cursor <CURSOR> \
  --limit <LIMIT_INT> \
  --run <RUN_UUID> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<SUBMISSION_ID>` | positional | Required | Positional argument `SUBMISSION_ID` |
| `--cursor` | `string` | Optional | Opaque next cursor; no automatic pagination |
| `--limit` | `int` | Optional | Page size (1–100) (default 25) |
| `--run` | `string` | Optional | Exact checker-run UUID instead of a page |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream submission show`

Read one immutable Submission

```bash
workstream submission show \
  <SUBMISSION_ID> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<SUBMISSION_ID>` | positional | Required | Positional argument `SUBMISSION_ID` |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

## `workstream task`

### `workstream task claim`

Claim a task and immediately start work under current Submitter authority

```bash
workstream task claim \
  <TASK_ID> \
  <--idempotency-key> \
  <UUID> \
  --idempotency-key <IDEMPOTENCY_KEY_UUID> \
  --reason <REASON> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<TASK_ID>` | positional | Required | Positional argument `TASK_ID` |
| `<--idempotency-key>` | positional | Required | Positional argument `--idempotency-key` |
| `<UUID>` | positional | Required | Positional argument `UUID` |
| `--idempotency-key` | `string` | Optional | Caller-supplied UUID; retain it for an exact manual retry |
| `--reason` | `string` | Optional | Optional transition reason (at most 1000 characters) |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream task context`

Inspect governing guide, policy identities and server action hints

```bash
workstream task context \
  <TASK_ID> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<TASK_ID>` | positional | Required | Positional argument `TASK_ID` |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream task guide`

Read or download the task's exact guide before or after claiming

```bash
workstream task guide \
  <TASK_ID> \
  --download <PATH_TO_DOWNLOAD_DIR> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<TASK_ID>` | positional | Required | Positional argument `TASK_ID` |
| `--download` | `string` | Optional | Download verified originals into an existing directory (never overwrite) |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream task ready`

List ready work under your Submitter or Reviewer grant

```bash
workstream task ready \
  <PROJECT_ID> \
  --cursor <CURSOR> \
  --limit <LIMIT_INT> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<PROJECT_ID>` | positional | Required | Positional argument `PROJECT_ID` |
| `--cursor` | `string` | Optional | Opaque next cursor from the previous page |
| `--limit` | `int` | Optional | Page size (1–100; keep unchanged when continuing) (default 50) |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream task requirements`

Inspect locked intake requirements (does not upload a submission)

```bash
workstream task requirements \
  <TASK_ID> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<TASK_ID>` | positional | Required | Positional argument `TASK_ID` |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream task show`

Inspect contributor instructions under current task authority

```bash
workstream task show \
  <TASK_ID> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<TASK_ID>` | positional | Required | Positional argument `TASK_ID` |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream task skip`

Voluntarily skip your active unsubmitted task assignment and return the task to ready

```bash
workstream task skip \
  <TASK_ID> \
  <--idempotency-key> \
  <UUID> \
  --idempotency-key <IDEMPOTENCY_KEY_UUID> \
  --reason <REASON> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<TASK_ID>` | positional | Required | Positional argument `TASK_ID` |
| `<--idempotency-key>` | positional | Required | Positional argument `--idempotency-key` |
| `<UUID>` | positional | Required | Positional argument `UUID` |
| `--idempotency-key` | `string` | Optional | Caller-supplied UUID; retain it for an exact manual retry |
| `--reason` | `string` | Optional | Optional transition reason (at most 1000 characters) |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream task status`

Read your assignment status and feedback (pass ASSIGNMENT_ID from task claim, not TASK_ID)

```bash
workstream task status \
  <ASSIGNMENT_ID> \
  --cursor <CURSOR> \
  --limit <LIMIT_INT> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<ASSIGNMENT_ID>` | positional | Required | Positional argument `ASSIGNMENT_ID` |
| `--cursor` | `string` | Optional | Opaque next cursor from the previous page (same filters) |
| `--limit` | `int` | Optional | Page size (1–100; keep unchanged when continuing) (default 25) |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream task submission-operation`

Inspect one submission operation without resubmitting

```bash
workstream task submission-operation \
  <TASK_ID> \
  --idempotency-key <IDEMPOTENCY_KEY_UUID> \
  --operation-id <OPERATION_ID_UUID> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<TASK_ID>` | positional | Required | Positional argument `TASK_ID` |
| `--idempotency-key` | `string` | Optional | Your original caller UUID key; choose this or --operation-id |
| `--operation-id` | `string` | Optional | Operation UUID; choose this or --idempotency-key |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream task submissions`

Read one page of authorized immutable submission history

```bash
workstream task submissions \
  <TASK_ID> \
  --cursor <CURSOR> \
  --limit <LIMIT_INT> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<TASK_ID>` | positional | Required | Positional argument `TASK_ID` |
| `--cursor` | `string` | Optional | Opaque next cursor; no automatic pagination |
| `--limit` | `int` | Optional | Page size (1–100) (default 25) |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

### `workstream task submit`

Submit one ZIP for initial work or revision

```bash
workstream task submit \
  <TASK_ID> \
  --assignment <ASSIGNMENT_UUID> \
  --file <PATH_TO_FILE> \
  --idempotency-key <IDEMPOTENCY_KEY_UUID> \
  --feedback <FEEDBACK> \
  --finding-responses-file <FINDING_RESPONSES_FILE> \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `<TASK_ID>` | positional | Required | Positional argument `TASK_ID` |
| `--assignment` | `string` | **Required** | Required active task-assignment UUID |
| `--file` | `string` | **Required** | Required regular ZIP; keep unchanged for explicit replay |
| `--idempotency-key` | `string` | **Required** | Required caller-owned UUID; never retried automatically |
| `--feedback` | `string` | Optional | Optional project feedback, up to 4096 printable ASCII bytes without leading or trailing whitespace |
| `--finding-responses-file` | `string` | Optional | Optional path to JSON array of human review finding responses |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

## `workstream tui`

### `workstream tui`

Open the opt-in contributor workbench

```bash
workstream tui \
  --plain \
  -o <text|json>
```

| Field | Kind | Requirement | Description |
| --- | --- | --- | --- |
| `--plain` | `bool` | Optional | Use a plain single-column view without alternate screen or color |
| `-o, --output` | `string` | Optional | Output format: `text` or `json` (default `text`) |

## `workstream whoami`

### `workstream whoami`

Show the caller's canonical actor profile

```bash
workstream whoami \
  -o <text|json>
```

