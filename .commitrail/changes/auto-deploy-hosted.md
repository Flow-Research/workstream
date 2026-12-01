# Hosted release simplification: unified backend image, 4-worker topology, and GHCR rollout

- Initiative: None
- Durable disposition: Complete
- Intended merge outcome: Collapse Workstream's duplicate backend images (`backend-agents` and `backend-omnicore`) into one unified `WORKSTREAM_BACKEND_IMAGE` using `omnicoreagent==0.6.1` + `openai==3.61.0`; consolidate 7–8 hosted Celery worker containers into 4 purpose-named containers (`guide-setup-worker`, `submission-evaluation-worker`, `platform-ops-worker`, `submission-source-cleanup-worker`) with dedicated per-queue Celery processes, independent concurrency, `--max-tasks-per-child`, and `json-file` log rotation; auto-publish `backend` and `mcp` images to GHCR on push to `main`; and roll out on the host with one command (`deploy/hosted/rollout.py --from-ghcr`) with automatic rollback.

## Intent

Eliminate duplicate backend image builds, reduce hosted worker container sprawl while preserving strict per-queue process/concurrency isolation and least-privilege IAM boundaries, cap container disk log growth, and enable cloud-agnostic GHCR image publishing + 1-command server rollout without open port 22 or SSH keys in GitHub.

## Bounded change

### Allowed

- `.ci/behavior-ownership/partition.v1.json`
- `.commitrail/changes/auto-deploy-hosted.md`
- `.github/workflows/deploy-hosted.yml`
- `.github/workflows/release-images.yml`
- `backend/pyproject.toml`
- `backend/uv.lock`
- `backend/app/adapters/project_agents/omnicore_profile.py`
- `backend/app/adapters/project_agents/openai_profile.py`
- `backend/app/workers/supervisor.py`
- `backend/scripts/behavior_ownership.py`
- `backend/scripts/test_lane_catalogue.py`
- `backend/tests/test_ci_lane_catalogue.py`
- `backend/tests/test_config.py`
- `backend/tests/test_omnicore_agent_sdk.py`
- `backend/tests/test_project_agent_sdk_installation.py`
- `backend/tests/test_worker_supervisor.py`
- `docker/backend/Dockerfile.release`
- `docker-compose.yml`
- `docker/backend/Dockerfile.dev`
- `docker/backend/release-entrypoint.sh`
- `deploy/hosted/compose.yml`
- `deploy/hosted/compose.inference.yml`
- `deploy/hosted/compose.github.yml`
- `deploy/hosted/compose.submission-feedback-email.yml`
- `deploy/hosted/compose.py`
- `deploy/hosted/preflight.py`
- `deploy/hosted/rollout.py`
- `deploy/hosted/OPERATIONS_RUNBOOK.md`
- `deploy/hosted/README.md`
- `deploy/hosted/release.env.example`
- `docs/operations_backend_testing.md`
- `docs/operations_checker_models.md`
- `scripts/verify_hosted_release_images.py`
- `scripts/test_hosted_release_config.py`
- `scripts/test_hosted_release_images.py`
- `scripts/test_hosted_rollout.py`

### Not allowed

- Do not weaken `deploy/hosted/preflight.py` digest pinning, secret custody, least-privilege IAM isolation for `submission-source-cleanup-worker`, or host-input guards.
- Do not weaken exclusive per-queue Celery worker topology guards (`outbox_topology.py`, `project_setup_topology.py`, `source_cleanup_topology.py`).
- Do not commit deployment secrets, host IPs, or SSH keys.

## Acceptance criteria

- `backend/pyproject.toml` and `backend/uv.lock` resolve both `agents` and `omnicore` extras together on `omnicoreagent==0.6.1`, `litellm==1.111.1`, and `openai==3.61.0` with zero conflicts.
- `docker/backend/Dockerfile.release` and `release-entrypoint.sh` produce one unified `backend` image supporting `openai_agents_sdk`, `omnicore_agent`, `manager_authored`, and `model-proxy`.
- `deploy/hosted/compose.yml` runs 4 purpose-named worker containers (`guide-setup-worker`, `submission-evaluation-worker`, `platform-ops-worker`, `submission-source-cleanup-worker`) with per-queue exclusive Celery processes via `app.workers.supervisor`, independent concurrency env vars, `--max-tasks-per-child`, and `json-file` log rotation (`max-size: 20m`, `max-file: 5`).
- `.github/workflows/deploy-hosted.yml` publishes `backend` and `mcp` to GHCR on push to `main`, and `deploy/hosted/rollout.py --from-ghcr` resolves `@sha256:` digests, updates `release.env`, runs `migrate -> stop -> up --detach --wait` + `/api/v1/health`, and rolls back on failure.
- All hosted config, release image, rollout, supervisor, ruff, markdown link, stale wording, and Commitrail checks pass.

## Risk and review routing

- Risk class: L1 (release image publication, worker process supervision, and hosted deployment topology).
- Reviewers: `ci-integrity`, `security`, `architecture`, `senior-engineer`.
- Human review focus: Verify `submission-source-cleanup-worker` retains exclusive S3 cleanup IAM custody, `app.workers.supervisor` preserves exclusive single-queue prefork workers and clean `SIGTERM` drain, and `deploy-hosted.yml` + `rollout.py` enforce `@sha256:` digests with no deploy secrets in GitHub.

## Evidence

- `cd backend && uv run --no-sync pytest -v tests/test_worker_supervisor.py` (5/5 passing)
- `python3 -m unittest scripts/test_hosted_release_config.py scripts/test_hosted_release_images.py scripts/test_hosted_rollout.py` (all passing)
- `backend/.venv/bin/ruff check backend/app/workers/supervisor.py backend/tests/test_worker_supervisor.py deploy/hosted/rollout.py scripts/test_hosted_rollout.py`
- YAML validation on `.github/workflows/deploy-hosted.yml`, `.github/workflows/release-images.yml`, and `deploy/hosted/compose*.yml`
- `scripts/check_markdown_links.py`, `scripts/check_stale_workstream_wording.py`, `scripts/check_commitrail_records.py`
