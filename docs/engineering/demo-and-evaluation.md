# Self-Service Workstream Demo & Evaluation Guide

This guide lets any developer, reviewer, or evaluator run and inspect the complete
Workstream v0.1 lifecycle **independently**—either in an isolated local Docker
sandbox on their own machine or against a hosted HTTPS Workstream deployment.

No external LLM/OpenRouter API key, no external Paystack account, and no
maintainer hand-holding are required for the local sandbox.

## Choose your path

| Path | Best for | Prerequisites | External accounts needed |
|---|---|---|---|
| **1. Local Docker Sandbox** | Full end-to-end testing of all 6 roles, PRE/POST checkers, both `ReviewPolicy` branches (`human_review_required=false` and `true`), `ContributionRecord` exports, and Finance APIs | Git, Docker Engine / Docker Desktop, Docker Compose v2, Python 3.10+ (stdlib only) | **None** |
| **2. Hosted HTTPS Evaluation** | Testing a live hosted deployment (e.g., `https://workstream.flowresearch.tech`) via CLI, MCP, or HTTP API | Flow Identity account + `workstream` CLI binary (or Python 3.10+) | Flow Identity login (`workstream login --device`) |
| **3. Deploy Your Own Hosted Instance** | Running a persistent HTTPS Workstream environment on your own Linux server | Linux host, Docker, domain/TLS, Flow Identity OIDC issuer, S3 bucket | See [Hosted Deployment Runbook](../../deploy/hosted/README.md) |

---

## Path 1: Local Zero-Setup Sandbox (Docker)

The repo ships [`scripts/demo_sandbox.py`](../../scripts/demo_sandbox.py), a
standard-library-only runner (zero host virtualenv or `pip install` needed) that
brings up a completely isolated local Compose project (`ws-demo-local`) without
modifying your root `.env`.

### What `demo_sandbox.py up` starts and configures

1. **Isolated local `.demo/` state (`0700` dir, `0600` files, ignored by Git):**
   Generates fresh random secrets and non-conflicting localhost ports
   (`API :18080`, `Postgres :15443`, `Redis :16389`, `MinIO :19010`,
   `Loopback OCI Registry :15010`).
2. **Core backend + durable Celery workers + isolated checker runtime:**
   Starts PostgreSQL 16, Redis 7, MinIO (S3-compatible `ArtifactStore`), FastAPI
   backend (running Alembic migrations automatically), durable Celery workers,
   beat scheduler, loopback OCI registry, and the Rust external checker service
   in `docker-dev` mode (pass `--with-finance` to also start the Finance Celery
   worker).
3. **Deterministic PRE/POST checker image (`examples/incident_summary/`):**
   Builds and publishes the zero-LLM incident-summary checker to the loopback
   registry by exact platform manifest digest and registers both its PRE
   (`incident_summary_layout`) and POST (`incident_summary_counts`) entries.
4. **Six ready-to-use local personas (HS256 local Flow tokens):**
   Bootstraps the local Access Administrator trust root, grants system roles,
   provisions all `13` required internal service identities, transitions the
   joint review lifecycle to `live`, and writes `0600` shell-sourceable files
   under `.demo/tokens/`:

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

> [!NOTE]
> `docker-compose.agent-loop.yml` mounts the checker material volume using
> Docker's default `/var/lib/docker` data root. On Linux hosts, ensure your
> user can access Docker (`docker info`).

### Step 2 — Run the automated end-to-end walkthrough

```bash
python3 scripts/demo_sandbox.py walkthrough
```

The walkthrough executes real public HTTP API calls across every core v0.1
governance boundary:

- **Branch A (`human_review_required=false` — automatic acceptance):**
  1. Creates a project, grants `submitter`, publishes a `ContributionPolicy`,
     uploads `examples/incident_summary/guide.md` + deterministic
     `workstream-rules.json` (`mode="manager_authored"`, zero LLM calls),
     approves PRE + POST policies binding the registered checker image, and
     activates the guide.
  2. Creates and publishes a task; Submitter claims it, exercises voluntary
     `skip` back to `ready`, and re-claims it.
  3. Submits `pre-missing.zip` -> proves PRE intake refuses with HTTP `422`
     (`pre_submission_checker_failed`) and creates **zero** `Submission`.
  4. Submits `incorrect.zip` -> proves HTTP `202` + isolated POST checker
     routes v1 to `needs_revision`.
  5. Submits `correct.zip` -> proves isolated POST checker passes and invokes
     shared `FinalAcceptance` (`acceptance_source=task_post_submit_route`,
     with **no fabricated `Review`**) + immutable submitter `ContributionRecord`.
- **Branch B (`human_review_required=true` — human review & revision):**
  1. Creates a human-reviewed project, activates the guide, publishes a task,
     and submits `correct.zip` -> PRE + POST pass -> enters `review_pending`.
  2. Independent Reviewer claims a review lease, inspects the bounded review
     context, and records `needs_revision` with a structured `blocking` finding
     (writing an immutable reviewer `ContributionRecord`).
  3. Submitter reads the exact `finding_id` from `/review-chain` and uploads a
     `multipart/form-data` v2 ZIP with `finding_responses`.
  4. Reviewer claims the v2 lease, resolves the finding (`resolved`), and
     records `accept` -> commits the second reviewer `ContributionRecord`,
     `FinalAcceptance`, and submitter `ContributionRecord`.
- **Finance self-service:** Verifies contributor `/api/v1/finance/me/earnings`
  and `/api/v1/finance/me/bank-accounts`.

You can also run a single branch or request machine-readable JSON output:

```bash
python3 scripts/demo_sandbox.py walkthrough --mode auto-accept --json
python3 scripts/demo_sandbox.py walkthrough --mode human-review --json
```

### Step 3 — Explore interactively with the Go CLI or MCP Server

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

# Check earnings and contributions as Submitter
source .demo/tokens/submitter.env
workstream contributions
workstream finance me

# Check operator review-lifecycle and runner images
source .demo/tokens/operator.env
workstream operations review-lifecycle status
workstream operations checker registry runner-images

# Launch the interactive terminal workbench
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
(or build from `cli/`), then authenticate using browser login or headless
device login:

```bash
# Headless / SSH / terminal-friendly login (persists encrypted refresh token)
workstream login --api-url https://workstream.flowresearch.tech --device --store file

# Verify identity and available projects
workstream whoami
workstream project list
workstream finance me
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
> `http://` URLs and never echoes `WORKSTREAM_TOKEN` in stdout or stderr.

### 3. Run a full isolated hosted project drill (optional, multi-actor)

When testing a hosted deployment end-to-end with separate role accounts
(`project_manager`, `finance_authority`, `submitter`, and `reviewer`) and
registered `terminal.incident_summary` PRE/POST checker entries, opt in with
`--full`:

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

- **`DockerRootDir` warning on local `up`:** If Docker uses a custom root
  directory instead of `/var/lib/docker`, update the material bind path in a
  local override or run on standard Docker Engine / Docker Desktop.
- **Port conflict on local `up`:** Override any port flag, e.g.
  `python3 scripts/demo_sandbox.py up --api-port 18180 --postgres-port 15543`.
- **Expired local demo tokens (8-hour lifetime):** Re-run
  `python3 scripts/demo_sandbox.py up --skip-build` to refresh `.demo/tokens/*.env`
  idempotently without losing existing sandbox data.
- **Want to test AI-assisted guide setup (`mode="assistant"`)?** Supply
  `OPENROUTER_API_KEY` in `.demo/demo.env` (or root `.env` per
  [Local Environment](local-pilot.md)) and run guide setup without
  `mode="manager_authored"`.
