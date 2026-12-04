# Workstream Hosted Operations Runbook

A complete, copy-pasteable operator reference for deploying, configuring,
monitoring, administering, and troubleshooting a hosted Workstream server.

All commands assume:
- Source checkout: `/opt/workstream/source`
- Private release config: `/etc/workstream/release.env` (mode `0600`)
- Compose project name: `workstream-release` (adjust `-p` if you changed `COMPOSE_PROJECT_NAME`)

---

## 1. Architecture at a Glance

### Core Images (Auto-Published to GHCR on Merge to `main`)
- `ghcr.io/flow-research/workstream/backend:sha-<12>` — unified backend image (contains both `openai-agents` and `omnicoreagent`)
- `ghcr.io/flow-research/workstream/mcp:sha-<12>` — optional MCP server

*(External project PRE/POST checker images remain in their own project/runner registry such as AWS ECR.)*

### Hosted Services (`deploy/hosted/compose.yml`)
| Service | Purpose | Queues / Ports |
|---|---|---|
| `api` | FastAPI HTTP server | `127.0.0.1:8000` (behind Caddy HTTPS) |
| `guide-setup-worker` | Guide compilation, setup agent & project control | `workstream.project_setup`, `workstream.project_control` |
| `submission-evaluation-worker` | Post-submission evaluation & finalization | `workstream.outbox`, `workstream.submission_finalization` |
| `platform-ops-worker` | Artifacts, outbox scan & optional feedback emails | `workstream.artifacts`, `workstream.outbox_scan`, optional `workstream.submission_feedback_email` |
| `submission-source-cleanup-worker` | S3 source cleanup (exclusive delete IAM user) | `workstream.source_cleanup` |
| `beat` | Periodic task scheduler | — |
| `guide-document-parser` | Networkless (`network_mode: none`) document parser | Unix socket |
| `model-proxy` *(optional)* | Holds OpenAI / OpenRouter keys off workers | Unix socket |
| `mcp` *(optional)* | MCP server sharing `api` loopback namespace | `127.0.0.1:8001` |

---

## 2. First-Time Server Bootstrap

### 2.1 Clone source & log in to GHCR
```bash
sudo mkdir -p /opt/workstream /etc/workstream/secrets /etc/workstream/aws /etc/workstream/runner-tls
git clone https://github.com/Flow-Research/workstream.git /opt/workstream/source
cd /opt/workstream/source && git checkout --detach origin/main

# Authenticate Docker to GHCR using a fine-grained PAT with read:packages
echo "<GHCR_READ_PACKAGES_PAT>" | sudo docker login ghcr.io -u <GITHUB_USERNAME> --password-stdin
```

### 2.2 Create `/etc/workstream/release.env` and secrets
```bash
sudo cp /opt/workstream/source/deploy/hosted/release.env.example /etc/workstream/release.env
sudo chmod 0600 /etc/workstream/release.env
sudo nano /etc/workstream/release.env
```

All secret files must be regular files owned by `10001:10001` with mode `0400`:
```bash
# Example: fix ownership and permissions on all secret files
sudo chown -R 10001:10001 /etc/workstream/secrets /etc/workstream/aws /etc/workstream/runner-tls
sudo chmod 0400 /etc/workstream/secrets/* /etc/workstream/aws/* /etc/workstream/runner-tls/*
```

### 2.3 Initialize host-local PostgreSQL & Redis (only if using local-data overlay)
```bash
cd /opt/workstream/source
sudo python3 deploy/hosted/initialize-local-data.py --env-file /etc/workstream/release.env
sudo python3 deploy/hosted/compose.py --env-file /etc/workstream/release.env start local-data
```

### 2.4 Initialize host-local Flow Identity / Keycloak (only if using identity overlay)
```bash
cd /opt/workstream/source
sudo python3 deploy/hosted/compose.py --env-file /etc/workstream/release.env start identity
sudo python3 deploy/hosted/bootstrap-identity.py --env-file /etc/workstream/release.env
```

### 2.5 Validate, migrate, and start the stack
```bash
cd /opt/workstream/source
sudo python3 deploy/hosted/preflight.py --env-file /etc/workstream/release.env
sudo python3 deploy/hosted/compose.py --env-file /etc/workstream/release.env migrate
sudo python3 deploy/hosted/compose.py --env-file /etc/workstream/release.env up --detach --wait
curl -fsS http://127.0.0.1:8000/api/v1/health
```

### 2.6 Install systemd units (auto-resume on reboot + Caddy HTTPS ingress)
```bash
sudo cp /opt/workstream/source/deploy/hosted/workstream-hosted.service /etc/systemd/system/
sudo cp /opt/workstream/source/deploy/hosted/workstream-ingress.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now workstream-hosted.service workstream-ingress.service
```

---

## 3. Deploy, Upgrade, and Rollback

### 3.1 One-command rollout of latest `main` using digest-pinned GHCR images
Take the immutable `@sha256:` backend and MCP image digests from the completed
`Publish Hosted Release Images` workflow run for the target `main` commit:
```bash
cd /opt/workstream/source && git fetch origin main && git checkout --detach origin/main && \
  sudo python3 deploy/hosted/rollout.py \
    --env-file /etc/workstream/release.env \
    --source-dir /opt/workstream/source \
    --backend-image ghcr.io/flow-research/workstream/backend@sha256:<64-hex> \
    --mcp-image ghcr.io/flow-research/workstream/mcp@sha256:<64-hex>
```

### 3.2 Dry-run a rollout (preview exact `@sha256:` updates without touching `release.env`)
```bash
cd /opt/workstream/source
sudo python3 deploy/hosted/rollout.py \
  --env-file /etc/workstream/release.env \
  --source-dir /opt/workstream/source \
  --backend-image ghcr.io/flow-research/workstream/backend@sha256:<64-hex> \
  --mcp-image ghcr.io/flow-research/workstream/mcp@sha256:<64-hex> \
  --dry-run
```

### 3.3 Roll out a specific commit SHA by immutable digest
```bash
cd /opt/workstream/source && git fetch origin main && git checkout --detach <COMMIT_SHA> && \
  sudo python3 deploy/hosted/rollout.py \
    --env-file /etc/workstream/release.env \
    --source-dir /opt/workstream/source \
    --backend-image ghcr.io/flow-research/workstream/backend@sha256:<64-hex> \
  --mcp-image ghcr.io/flow-research/workstream/mcp@sha256:<64-hex>
```

### 3.4 Rollback rules (forward-only migrations)
- `rollout.py` automatically creates a timestamped backup: `/etc/workstream/release.env.bak.<UTC-TIMESTAMP>`.
- If a failure happens **before** `migrate` completes, `rollout.py` automatically restores `release.env` and runs `compose.py resume`.
- If a failure happens **after** `migrate` completes, `rollout.py` keeps the new `release.env` and backup so an older image is never started against an incompatible schema. Repair forward, or—only if you have verified the prior image is compatible with the current schema—restore manually:
```bash
# Manual rollback (only when prior image is schema-compatible)
cd /opt/workstream/source && git checkout --detach <PRIOR_COMMIT_SHA>
sudo cp /etc/workstream/release.env.bak.<TIMESTAMP> /etc/workstream/release.env
sudo chmod 0600 /etc/workstream/release.env
sudo python3 deploy/hosted/compose.py --env-file /etc/workstream/release.env resume
```

---

## 4. Lifecycle Control (Start, Stop, Restart, Migrate)

```bash
cd /opt/workstream/source

# Validate release.env + compose topology (configuration only, no host checks)
sudo python3 deploy/hosted/preflight.py --env-file /etc/workstream/release.env --configuration-only

# Full preflight (includes host files, permissions, and typed profile validation)
sudo python3 deploy/hosted/preflight.py --env-file /etc/workstream/release.env

# Run database migrations only
sudo python3 deploy/hosted/compose.py --env-file /etc/workstream/release.env migrate

# Full graceful drain and stop (stops MCP -> beat & api -> workers -> proxy -> parser -> local data)
sudo python3 deploy/hosted/compose.py --env-file /etc/workstream/release.env stop

# Start / reconcile full stack
sudo python3 deploy/hosted/compose.py --env-file /etc/workstream/release.env up --detach --wait

# Resume cached images after reboot (no registry pull)
sudo python3 deploy/hosted/compose.py --env-file /etc/workstream/release.env resume

# Restart only guide-setup-worker (leaves API and other workers running)
sudo python3 deploy/hosted/compose.py --env-file /etc/workstream/release.env stop guide-setup-worker
sudo python3 deploy/hosted/compose.py --env-file /etc/workstream/release.env start guide-setup-worker
```

---

## 5. Runtime & Worker Configuration (Zero Image Rebuild)

Both `openai_agents_sdk` and `omnicore_agent` are installed in the single unified
`WORKSTREAM_BACKEND_IMAGE`. Edit `/etc/workstream/release.env`, then run `compose.py stop`
and `compose.py up --detach --wait`.

### 5.1 Switch setup-agent runtime
```dotenv
# OmniCoreAgent (via OpenRouter)
WORKSTREAM_PROJECT_AGENT_RUNTIME=omnicore_agent
WORKSTREAM_PROJECT_AGENT_MODEL_PROVIDER=openrouter
WORKSTREAM_PROJECT_AGENT_MODEL=openai/gpt-5.6-terra
WORKSTREAM_PROJECT_AGENT_MODEL_API=chat_completions

# OpenAI Agents SDK (OpenAI direct)
WORKSTREAM_PROJECT_AGENT_RUNTIME=openai_agents_sdk
WORKSTREAM_PROJECT_AGENT_MODEL_PROVIDER=openai
WORKSTREAM_PROJECT_AGENT_MODEL=gpt-5.6-terra
WORKSTREAM_PROJECT_AGENT_MODEL_API=responses

# Disable setup agent entirely (environments with no LLM API key)
WORKSTREAM_PROJECT_AGENT_RUNTIME=manager_authored
WORKSTREAM_PROJECT_AGENT_MODEL_PROVIDER=none
WORKSTREAM_PROJECT_AGENT_MODEL=none
WORKSTREAM_PROJECT_AGENT_MODEL_API=none
```

### 5.2 Tune per-queue concurrency and child recycling
Each queue runs in its own isolated Celery prefork process so a slow queue never starves another:
```dotenv
WORKSTREAM_GUIDE_SETUP_CONCURRENCY=1          # workstream.project_setup
WORKSTREAM_PROJECT_CONTROL_CONCURRENCY=1      # workstream.project_control
WORKSTREAM_POST_CHECK_CONCURRENCY=2           # workstream.outbox
WORKSTREAM_FINALIZATION_CONCURRENCY=1         # workstream.submission_finalization
WORKSTREAM_ARTIFACTS_CONCURRENCY=1            # workstream.artifacts
WORKSTREAM_OUTBOX_SCAN_CONCURRENCY=1          # workstream.outbox_scan
WORKSTREAM_FEEDBACK_EMAIL_CONCURRENCY=1       # workstream.submission_feedback_email
WORKSTREAM_CELERY_MAX_TASKS_PER_CHILD=100     # recycle prefork child after N tasks
```

### 5.3 Enable optional features
- **Contributor feedback emails**: Set `WORKSTREAM_RESEND_API_KEY_FILE=/etc/workstream/secrets/resend_api_key` (mounted only on `platform-ops-worker`).
- **GitHub App forge facts**: Set `WORKSTREAM_GITHUB_APP_ID`, `WORKSTREAM_GITHUB_APP_PRIVATE_KEY_FILE`, and optional `WORKSTREAM_GITHUB_APP_INSTALLATION_ID` (mounted only on `guide-setup-worker`).
- **MCP server**: Set `WORKSTREAM_MCP_IMAGE=ghcr.io/flow-research/workstream/mcp@sha256:...` and the `WORKSTREAM_MCP_*` OAuth settings.

---

## 6. Monitoring, Health Checks & Logs

### 6.1 Service status and health endpoints
```bash
# Container status & health
sudo python3 deploy/hosted/compose.py --env-file /etc/workstream/release.env ps

# API health (local loopback)
curl -fsS http://127.0.0.1:8000/api/v1/health

# Public HTTPS health (through Caddy)
curl -fsS https://workstream.flowresearch.tech/api/v1/health

# MCP unauthenticated challenge check (expects HTTP 401 when MCP is enabled)
curl -i http://127.0.0.1:8001/mcp
```

### 6.2 Tail logs
```bash
# API
docker compose -p workstream-release logs -f --tail=100 api

# Workers (one per purpose)
docker compose -p workstream-release logs -f --tail=100 guide-setup-worker
docker compose -p workstream-release logs -f --tail=100 submission-evaluation-worker
docker compose -p workstream-release logs -f --tail=100 platform-ops-worker
docker compose -p workstream-release logs -f --tail=100 submission-source-cleanup-worker

# Supporting services
docker compose -p workstream-release logs -f --tail=100 beat
docker compose -p workstream-release logs -f --tail=100 guide-document-parser
docker compose -p workstream-release logs -f --tail=100 model-proxy
docker compose -p workstream-release logs -f --tail=100 mcp

# Host systemd units (auto-resume + Caddy ingress)
sudo journalctl -u workstream-hosted.service -n 100 --no-pager
sudo journalctl -u workstream-ingress.service -n 100 --no-pager
```

### 6.3 Inspect Celery queue backlogs and active supervisor workers
```bash
# Check per-queue supervisor health inside any grouped worker container
docker compose -p workstream-release exec submission-evaluation-worker \
  ls -la /tmp/workstream-workers

# Inspect Redis queue lengths (if using host-local Redis)
for q in workstream.project_setup workstream.project_control workstream.outbox \
         workstream.submission_finalization workstream.artifacts \
         workstream.outbox_scan workstream.submission_feedback_email \
         workstream.source_cleanup; do
  printf "%-40s " "$q"
  docker compose -p workstream-release exec -T redis redis-cli LLEN "$q"
done
```

---

## 7. Admin, Database & Maintenance Commands

### 7.1 Check current Alembic database migration revision
```bash
docker compose -p workstream-release exec api python -m alembic current
```

### 7.2 Provision project-points prerequisites
```bash
cd /opt/workstream/source
sudo python3 deploy/hosted/compose.py --env-file /etc/workstream/release.env \
  provision-project-points --project-id <PROJECT_UUID> --actor-profile-id <ACTOR_UUID>
```

### 7.3 Bootstrap the initial Access Administrator
```bash
docker compose -p workstream-release exec api \
  python -m scripts.bootstrap_access_administrator --help
```

### 7.4 PostgreSQL backup and restore (host-local Postgres)
```bash
# Logical backup (compressed custom format)
docker compose -p workstream-release exec -T postgres \
  pg_dump -U workstream -Fc workstream > "/var/backups/workstream-$(date -u +%Y%m%dT%H%M%SZ).dump"

# Verify backup archive contents
pg_restore --list "/var/backups/workstream-<TIMESTAMP>.dump" | head -n 30
```

### 7.5 Reclaim unused Docker images (keep currently running images)
```bash
sudo docker image prune -a --filter "until=168h"
```

---

## 8. Troubleshooting Playbook

| Symptom | Diagnostic Command | Fix |
|---|---|---|
| `preflight.py` rejects `release.env` | `sudo python3 deploy/hosted/preflight.py --env-file /etc/workstream/release.env` | Fix the exact reported key, file permission (`0400`), owner (`10001:10001`), or non-digest image tag. |
| API container unhealthy / won't start | `docker compose -p workstream-release logs --tail=100 api` | Check DB connectivity, `alembic current`, Flow JWKS reachability, or S3 credential file permissions. |
| Worker unhealthy (`unhealthy` in `ps`) | `docker compose -p workstream-release logs --tail=100 <worker-name>` | One of the container's per-queue Celery processes exited. Check Redis broker URL, DB connection, or `guide-document-parser` / `model-proxy` health. |
| Post-submit checks stuck / not running | Check `LLEN workstream.outbox` + `logs submission-evaluation-worker` + `logs platform-ops-worker` | Verify `submission-evaluation-worker` and `beat` are healthy, and check remote runner TLS reachability on port `9443`. |
| Setup agent fails with provider/key error | `docker compose -p workstream-release logs --tail=100 model-proxy` | Verify `WORKSTREAM_MODEL_PROXY_ENABLED=true` and that the matching key file (`OPENAI` or `OPENROUTER`) exists, is non-empty, owned `10001:10001`, mode `0400`. |
| Remote runner TLS / connection failure | `openssl s_client -connect <RUNNER_HOST>:9443 -CAfile /etc/workstream/runner-tls/ca.crt -cert /etc/workstream/runner-tls/app.crt -key /etc/workstream/runner-tls/app.key` | Verify security group allows app → runner TCP `9443`, cert SAN matches `server_name`, and `config_sha256` matches the runner's loaded config. |
| Disk usage growing | `df -h && du -sh /var/lib/workstream/scratch /var/lib/docker` | Container logs are capped automatically (`20m × 5`). Prune old Docker images (`docker image prune -a --filter "until=168h"`) and verify `platform-ops-worker` (`workstream.artifacts`) is healthy to sweep stale scratch. |
| Server rebooted | `sudo systemctl status workstream-hosted.service` | `workstream-hosted.service` runs `compose.py resume`. If stopped, run `sudo python3 deploy/hosted/compose.py --env-file /etc/workstream/release.env resume`. |

---

## 9. Remote Runner & External Checker Images

On the **separate KVM runner host** (never on the app host):
```bash
# Check runner native service and edge listener
sudo systemctl status workstream-checker-native.service workstream-checker-edge.service
sudo journalctl -u workstream-checker-native.service -n 100 --no-pager
sudo journalctl -u workstream-checker-edge.service -n 100 --no-pager
```

External project PRE/POST checker images are built and pushed to your project/runner
registry (such as AWS ECR) independently of Workstream's core GHCR images, then
pinned by immutable `@sha256:` digest in each project's policy approval. See
[external_checkers/README.md](../../external_checkers/README.md) and
[deploy/hosted/README.md](README.md) for deep security and qualification details.
