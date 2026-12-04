# Operator and Project Manager Checker Setup Guide

This guide documents the end-to-end workflow for safely connecting digest-pinned
PRE and POST external checker images to a Workstream project, and explains the
fail-closed validation gates that prevent misconfigured guides from reaching
contributors.

Related references:

- [Build, test and publish a project checker](engineering/checker-images.md)
- [Operator workflow](operations_operator_workflow.md)
- [Project operating manual](operations_project_operating_manual.md)
- [Checker framework architecture](architecture_checker_framework.md)

## Separation of Responsibilities

| Role | Scope | Owns |
| --- | --- | --- |
| **Access Administrator** | System | Issues exact project-scoped `project_manager` grants and system `operator` grants (self-grant is forbidden). |
| **Operator** | System | Verifies cached runner images, registers immutable digest-pinned PRE/POST checker entries (`POST /api/v1/operations/external-checker-registry`), and recovers terminal checker infrastructure failures. |
| **Project Manager** | Exact project | Authors/uploads project guides, selects registered PRE/POST checker entries during `approve-pre`, approves derived POST policies (`approve-post`), checks `readiness`, activates the guide (`activate`), and publishes tasks. |
| **Submitter** | Exact project | Claims published tasks, uploads submission ZIPs, receives PRE/POST feedback, and earns `ContributionRecord` facts. |

## Step 1 — Build and Smoke-Test the Checker Image Locally

Before caching an image on a MicroVM runner host, build and verify it against
at least one passing and one failing sample using the local harness documented
in [checker-images.md](engineering/checker-images.md):

```bash
./scripts/checker-image /path/to/project/checkers/pre
```

Confirm:

- The image reads one normalized request JSON from `stdin` and writes one
  normalized `external_checker_result.v1` JSON to `stdout`.
- If the checker enforces a specific `request["input"]["requirement_id"]`
  (for example, `terminal.pre.incident_summary_layout` or
  `terminal.post.incident_summary_counts`), declare that exact constraint in
  `input_schema.document.properties.requirement_id` (using `const`, `enum`, or
  `pattern`).

## Step 2 — Operator: Verify Live Runner Image Cache Before Registering

Once the image is cached on the MicroVM runner node(s), inspect the live runner
inventory through the authenticated Operator API (never guess digests):

```bash
GET /api/v1/operations/external-checker-registry/runner-images
```

This read-only endpoint probes healthy, non-draining runner nodes over mTLS and
returns their cached `platform_manifest_digest` and `config_image_id` pairs.

## Step 3 — Operator: Register Immutable PRE and POST Entries

Register separate `pre_submit` and `post_submit` entries with
`POST /api/v1/operations/external-checker-registry` (or
`workstream operations checker registry register`):

- Pin `image_digest` to an exact `platform_manifest_digest` returned by
  `runner-images`.
- Pin `configuration_schema` to the exact configuration object the checker
  expects.
- Pin `input_schema.document.properties.requirement_id` whenever the checker validates
  `request["input"]["requirement_id"]`.
- Supply a caller-owned `Idempotency-Key` UUID for safe replay.

**Fail-closed registration gate:** When remote runners are configured
(`WORKSTREAM_EXTERNAL_RUNNER_ENDPOINTS`), registration verifies that
`image_digest` is cached on at least one healthy, non-draining runner before
committing the entry:

- `422 external_checker_image_not_cached`: the digest is not cached on any
  healthy runner. Cache the image on the runner and verify via `runner-images`.
- `503 external_checker_registry_unavailable` (`retryable: true`): no healthy
  runner responded to the mTLS placement probe.

## Step 4 — Project Manager: Author Guide, Bind Checkers, and Approve

1. Ensure the actor holds an **exact project-scoped `project_manager` grant**
   on the target project (a system-wide `project_manager` role alone is not
   sufficient for guide compilation, approval, or activation).
2. Create the draft guide, upload guide documents, and set the review policy
   (`human_review_required`), revision policy, and published contribution
   policy.
3. Run guide compilation (`workstream project guide setup-start`) and inspect
   the finalized proposal (`workstream project guide proposal`).
4. Approve pre-submission policy (`workstream project guide approve-pre`)
   binding both `pre_submit_attachments` and `post_submit_attachments` to exact
   `(registry_entry_id, registry_entry_digest, configuration)` tuples.

**Fail-closed `approve-pre` gates:**

- Every attached `requirement_id` is validated against the registry entry's
  `input_schema.document.properties.requirement_id` (Draft 2020-12 JSON Schema). A
  mismatch (such as omitting a required `terminal.pre.` prefix) is rejected
  immediately instead of failing later at submission time.
- Every attached `configuration` is validated against `configuration_schema`.
- When remote runners are configured, every attached PRE and POST
  `image_digest` must be cached on at least one healthy, non-draining runner.

5. Poll `proposal` until `post_submit_policy_id` is derived, inspect
   `post-policy`, and approve it (`workstream project guide approve-post`).

## Step 5 — Project Manager: Check Readiness and Activate

Before activating, run a read-only readiness dry run:

```bash
workstream project guide readiness <PROJECT_ID> <GUIDE_ID> -o json
```

When remote runners are configured, `readiness` and `activate` both check that
every locked PRE and POST checker `image_digest` is still cached on a healthy
runner and report explicit unmet reasons when blocked:

- `checker_image_not_cached`: a locked PRE or POST checker image digest is not
  cached on any healthy runner.
- `checker_runner_unavailable`: no healthy checker runner responded to verify
  locked checker images.

Once `ready: true`, activate the guide (`workstream project guide activate`),
publish tasks, and issue project-scoped `submitter` grants to contributors.

## Troubleshooting Common Setup Failures

| Failure | Cause | Fix |
| --- | --- | --- |
| `422 external_checker_image_not_cached` on registration | `image_digest` is not cached on any healthy runner | Call `GET /api/v1/operations/external-checker-registry/runner-images`, cache the missing digest on the runner, or register the exact cached digest. |
| `409 approval_blocked` on `approve-pre` | `requirement_id` violates `input_schema.document.properties.requirement_id`, `configuration` violates `configuration_schema`, or the attached image is not cached on a healthy runner | Inspect the registry entry's `input_schema` and `configuration_schema`, match `requirement_id` and `configuration` exactly, and confirm runner cache availability. |
| `checker_image_not_cached` or `checker_runner_unavailable` in `readiness` / `activate` | Runner image was evicted/missing or runner node is down/draining | Restore runner health or cache the locked digest on the runner before activating. |
| `404 proposal_unavailable` on guide setup/proposal | Caller lacks an exact project-scoped `project_manager` grant | Have an `access_administrator` issue an exact project-scoped `project_manager` grant on that project. |
