# Self-Service Workstream Demo & Evaluation Guide

This guide lets any developer, reviewer, or evaluator run and inspect Workstream
v0.1 **independently**—either in an isolated local Docker sandbox on their own
machine or against a hosted HTTPS Workstream deployment.

No external LLM/OpenRouter API key, no external Paystack account, and no
maintainer hand-holding are required for the local sandbox.

## Choose your path

| Path | What it exercises | Prerequisites | External accounts needed |
|---|---|---|---|
| **1. Local Docker Sandbox** | Full local control-plane & governance lifecycle across all `6` personas: trust-root bootstrap, role grants, `ContributionPolicy` publication, deterministic `manager_authored` guide setup, PRE/POST policy approval & guide activation for **both** `ReviewPolicy` branches (`human_review_required=false` and `true`), task publish/claim/skip/re-claim, CLI, and `workstream tui` | Git, Docker Engine / Docker Desktop, Docker Compose v2, Python 3.10+ (stdlib only) | **None** |
| **2. Hosted HTTPS Evaluation** | Non-destructive read-only evaluation of a live hosted deployment (e.g., `https://workstream.flowresearch.tech`) via CLI/MCP/HTTP, **plus** optional `--full` multi-actor end-to-end ZIP submission, PRE rejection, isolated Smol microVM POST evaluation, human review/revision, and `ContributionRecord` proof | Flow Identity account + `workstream` CLI binary (or Python 3.10+) | Flow Identity login (`workstream login --device`) |
| **3. Deploy Your Own Hosted Instance** | Persistent HTTPS Workstream deployment with S3, Flow Identity OIDC, and Smol microVM checker runners | Linux host, Docker, domain/TLS, Flow Identity OIDC issuer, S3 bucket | See [Hosted Deployment Runbook](../../deploy/hosted/README.md) |

---

## Path 1: Local Zero-Setup Sandbox (Docker)

The repo ships [`scripts/demo_sandbox.py`](../../scripts/demo_sandbox.py), a
standard-library-only runner (zero host virtualenv or `pip install` needed) that
brings up a completely isolated local Compose project (`ws-demo-local`) from
`docker-compose.yml` without modifying your root `.env` or mounting the host
Docker socket.

### What `demo_sandbox.py up` starts and configures

1. **Isolated local `.demo/` state (`0700` dir, atomic `0600` files, ignored by Git):**
   Generates fresh random secrets and non-conflicting localhost ports
   (`API :18080`, `Postgres :15443`, `Redis :16389`, `MinIO :19010`,
   `MinIO Console :19011`).
2. **Core backend + durable Celery workers:**
   Starts PostgreSQL 16, Redis 7, MinIO (S3-compatible `ArtifactStore`), FastAPI
   backend (running Alembic migrations automatically), guide document parser,
   durable Celery workers, and beat scheduler (pass `--with-finance` to also
   start the Finance Celery worker).
3. **Six ready-to-use local personas (HS256 local Flow tokens):**
   Bootstraps the local Access Administrator trust root, grants system roles,
   provisions all `13` required internal service identities, transitions the
   joint review lifecycle to `live`, registers deterministic
   `examples/incident_summary` PRE (`incident_summary_layout`) and POST
   (`incident_summary_counts`) checker specs, and writes `0600` shell-sourceable
   files under `.demo/tokens/`:

   | File | Persona / Role |
   |---|---|
   | `.demo/tokens/admin.env` | Access Administrator (trust root) |
   | `.demo/tokens/operator.env` | System `operator` (checker registry, review lifecycle, retries) |
   | `.demo/tokens/manager.env` | System `project_manager` (projects, guides, tasks, project grants) |
   | `.demo/tokens/submitter.env` | Contributor (`submitter` granted per demo project) |
   | `.demo/tokens/reviewer.env` | Independent human `reviewer` (granted per demo project) |
   | `.demo/tokens/finance.env` | System `finance_authority` (contribution policies, Finance admin) |

### Step 1 — Start the local sandbox

```bash
python3 scripts/demo_sandbox.py up
# Optional: include the local Finance Celery worker profile
python3 scripts/demo_sandbox.py up --with-finance
```

### Step 2 — Run the automated local governance walkthrough

```bash
python3 scripts/demo_sandbox.py walkthrough
```

By default (`--mode control-plane`), `walkthrough` executes real public HTTP API
calls across both `ReviewPolicy` branches without requiring a KVM Smol microVM
runner or LLM key:

- **Auto-accept policy project (`human_review_required=false`):**
  1. Creates a project, grants `submitter`, publishes a `ContributionPolicy`,
     uploads `examples/incident_summary/guide.md` + deterministic
     `workstream-rules.json` (`mode="manager_authored"`, zero LLM calls),
     configures `ReviewPolicy` + `RevisionPolicy`, approves PRE + POST policies
     binding the registered checker specs, and activates the guide.
  2. Creates and publishes a task; Submitter claims it, exercises voluntary
     `skip` back to `ready`, and re-claims it.
- **Human-review policy project (`human_review_required=true`):**
  1. Creates a human-reviewed project, grants both `submitter` and `reviewer`,
     activates the guide with `human_review_required=true`, publishes a task,
     and claims it.
- **Finance self-service probe:** Checks contributor `/api/v1/finance/me/earnings`
  and `/api/v1/finance/me/bank-accounts` (note: local Compose leaves
  `WORKSTREAM_SOURCE_INSTANCE_ID` unset by default, so HTTP `503` is reported
  cleanly unless configured).

> [!NOTE]
> Live ZIP submission (`POST /api/v1/tasks/{task_id}/submissions`), PRE intake
> checking, and isolated POST evaluation require an active mTLS Smol microVM
> runner (`WORKSTREAM_EXTERNAL_RUNNER_ENDPOINTS` + mTLS certs +
> `WORKSTREAM_SUBMISSION_EXECUTION_PROFILE` + `submission-finalizer`) and
> runner-cached PRE/POST registry entries. To exercise full ZIP submission, PRE
> rejection, POST revision, human review, and `ContributionRecord` creation
> end-to-end, run `hosted-walkthrough --full` in **Path 2** against a hosted
> deployment (or pass `--mode full` together with explicit
> `--pre-registry-entry-id`/`--pre-registry-entry-digest` and
> `--post-registry-entry-id`/`--post-registry-entry-digest` for cached runner
> entries against a runner-connected local stack).

You can request machine-readable JSON output at any time:

```bash
python3 scripts/demo_sandbox.py walkthrough --json
```

### Step 3 — Explore interactively with the Go CLI or TUI

Build the Go CLI locally (or install a released binary from
[CLI Guide](../../cli/README.md#install-a-released-binary)):

```bash
(cd cli && go build -trimpath -o ../.demo/workstream ./cmd/workstream)
export PATH="$PWD/.demo:$PATH"
```

Switch between personas cleanly by sourcing any `.demo/tokens/<role>.env` file:

```bash
# Inspect identity and projects as Project Manager
source .demo/tokens/manager.env
workstream whoami
workstream project list

# Inspect review lifecycle and registered checker entries as Operator
source .demo/tokens/operator.env
workstream operations review lifecycle status
workstream operations checker registry read "$(python3 -c 'import json; print(json.load(open(".demo/state.json"))["pre_checker"]["registry_entry_id"])')"

# Inspect granted projects, contributions, and launch the interactive TUI as Submitter
source .demo/tokens/submitter.env
workstream me projects
workstream contributions
workstream tui
```

See the full [CLI Command Reference](../cli_command_reference.md) for copy-paste
templates of all `164` commands.

### Step 4 — Check status or tear down cleanly

```bash
# Inspect containers, API health, and available persona env files
python3 scripts/demo_sandbox.py status

# Stop containers (keep volumes to resume quickly)
python3 scripts/demo_sandbox.py down

# Full cleanup: stop containers, delete demo volumes, and delete .demo/
python3 scripts/demo_sandbox.py down --volumes --purge
```

---

## Path 2: Hosted Demo & Evaluation (HTTPS)

Anyone with a Flow Identity account can evaluate an already-deployed HTTPS
Workstream instance (such as `https://workstream.flowresearch.tech`) without
running Docker locally.

### 1. Install the CLI and sign in via Flow Identity

Follow [Install a released binary](../../cli/README.md#install-a-released-binary)
(or build from `cli/`), then authenticate using browser login (`workstream login`)
or headless device login. When using `--store file` (an opt-in `0600` session
file for headless/SSH terminals), export `WORKSTREAM_CREDENTIAL_STORE=file` so
subsequent commands read that saved session:

```bash
export WORKSTREAM_CREDENTIAL_STORE=file
workstream login --api-url https://workstream.flowresearch.tech --device --store file

# Verify identity, granted projects, and contributor Finance surfaces
workstream whoami
workstream me projects
workstream finance me earnings
workstream finance me bank-accounts list
```

### 2. Run the non-destructive hosted evaluation check

`hosted-walkthrough` defaults to `--read-only` so any authenticated user can
verify health, readiness, identity, projects, assignments, contributions,
Finance self-service, and (if granted `operator`) review lifecycle and runner
images without mutating production data:

```bash
# Public health & readiness only (no token required)
python3 scripts/demo_sandbox.py hosted-walkthrough \
  --read-only \
  --api-url https://workstream.flowresearch.tech

# Authenticated read-only evaluation (pass a short-lived bearer token via env)
WORKSTREAM_TOKEN="<your-flow-bearer-token>" \
  python3 scripts/demo_sandbox.py hosted-walkthrough \
    --read-only \
    --api-url https://workstream.flowresearch.tech
```

> [!IMPORTANT]
> `scripts/demo_sandbox.py` refuses to transmit bearer tokens over non-loopback
> `http://` URLs, never follows HTTP redirects (preventing token forwarding),
> and never echoes `WORKSTREAM_TOKEN` in stdout or stderr.

### 3. Run a full isolated hosted project drill (optional, multi-actor)

When testing a hosted deployment with an active Smol microVM runner using
separate role accounts (`project_manager`, `finance_authority`, `submitter`,
and `reviewer`) and registered `terminal.incident_summary` PRE/POST checker
entries, opt in with `--full` to prove BOTH:

- **Branch A (`human_review_required=false`):** `claim` -> `skip` -> re-`claim`
  -> `pre-missing.zip` (HTTP `422`, zero `Submission`) -> `incorrect.zip` (POST
  `needs_revision`) -> `correct.zip` (automatic `FinalAcceptance` + submitter
  `ContributionRecord`, zero fabricated `Review`).
- **Branch B (`human_review_required=true`):** `correct.zip` -> Reviewer claim
  lease -> `needs_revision` with blocking finding -> multipart v2 resubmission
  with `finding_responses` -> Reviewer `accept` -> submitter & reviewer
  `ContributionRecord`s.

```bash
WORKSTREAM_MANAGER_TOKEN="..." \
WORKSTREAM_FINANCE_TOKEN="..." \
WORKSTREAM_SUBMITTER_TOKEN="..." \
WORKSTREAM_REVIEWER_TOKEN="..." \
  python3 scripts/demo_sandbox.py hosted-walkthrough \
    --full \
    --api-url https://workstream.flowresearch.tech \
    --pre-registry-entry-id "<PRE_REGISTRY_ENTRY_UUID>" \
    --pre-registry-entry-digest "sha256:<64_HEX_CHARS>" \
    --post-registry-entry-id "<POST_REGISTRY_ENTRY_UUID>" \
    --post-registry-entry-digest "sha256:<64_HEX_CHARS>"
```

### 4. Connect an AI agent via MCP

Hosted deployments expose the authenticated MCP server (`164` flattened tools
including `workstream_finance_*`). See [MCP Server Guide](../../mcp_server/README.md)
for client configuration (`stdio` and Streamable HTTP) and single-use 500 MiB
submission upload authorizations.

---

## Troubleshooting

- **Port conflict on local `up`:** Override any port flag before first startup,
  e.g. `python3 scripts/demo_sandbox.py up --api-port 18180 --postgres-port 15543`.
  To change ports after initialization, run
  `python3 scripts/demo_sandbox.py down --volumes --purge` first.
- **Expired local demo tokens (8-hour lifetime):** Re-run
  `python3 scripts/demo_sandbox.py up --skip-build` to refresh `.demo/tokens/*.env`
  idempotently without losing existing sandbox data.
- **Want to test AI-assisted guide setup (`mode="assistant"`)?** This local
  sandbox runs deterministic `mode="manager_authored"` only and does not start
  the `model-proxy` profile or pass provider credentials to Celery workers. To
  exercise provider-backed `mode="assistant"` setup, follow
  [Local Environment](local-pilot.md) with a root `.env` containing
  `OPENROUTER_API_KEY`.
