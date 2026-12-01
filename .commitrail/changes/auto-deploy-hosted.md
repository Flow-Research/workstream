# Automatic GHCR image publishing and one-command hosted rollout

- Initiative: None
- Durable disposition: Complete
- Intended merge outcome: Every push to `main` builds and publishes digest-pinned `backend-agents`, `backend-omnicore`, and `mcp` images to GHCR with no deploy secrets or open SSH ports required, and operators roll out any merged commit on the hosted server with one command (`deploy/hosted/rollout.py --from-ghcr`) featuring automatic rollback on failure.

## Intent

Eliminate manual image building and digest transcription after merging to `main`, keep port 22 closed and GitHub free of production SSH keys, keep deployment cloud-agnostic (AWS, Hetzner, or any Linux host), and preserve Workstream's digest-pinned release invariant and `compose.py` migration/shutdown/rollback guarantees.

## Bounded change

### Allowed

- `.commitrail/changes/auto-deploy-hosted.md`
- `.github/workflows/deploy-hosted.yml`
- `deploy/hosted/rollout.py`
- `deploy/hosted/README.md`
- `scripts/test_hosted_rollout.py`

### Not allowed

- Do not weaken `deploy/hosted/preflight.py` or `deploy/hosted/compose.py` digest pinning or host-input guards.
- Do not commit deployment secrets, host IPs, or SSH keys.
- Do not modify application runtime behavior or existing CI workflows.

## Acceptance criteria

- Pushing to `main` (or manual `workflow_dispatch`) builds and pushes `linux/amd64` `backend-agents`, `backend-omnicore`, and `mcp` images to GHCR (`sha-<12-char-sha>`) and records immutable `@sha256:` digests.
- `deploy/hosted/rollout.py --from-ghcr` resolves exact `@sha256:` digests for the checked-out commit, rejects non-digest tags, selects `backend-omnicore` vs `backend-agents` from `WORKSTREAM_PROJECT_AGENT_RUNTIME`, keeps `backend-agents` for `WORKSTREAM_MODEL_PROXY_IMAGE`, preserves `release.env` comments/permissions, runs `migrate -> stop -> up --detach --wait` + `/api/v1/health`, and restores the backup `release.env` + `compose.py resume` on any failure.
- `scripts/test_hosted_rollout.py`, `ruff check`, YAML validation, markdown links, stale wording, and Commitrail checks all pass.

## Risk and review routing

- Risk class: L1 (release image publication and host rollout helper).
- Reviewers: `ci-integrity`, `security`, `senior-engineer`.
- Human review focus: Verify `deploy-hosted.yml` uses least-privilege `packages: write` with no deploy secrets, and `rollout.py` enforces `@sha256:` digests and automatic rollback on failure.

## Evidence

- `python3 -m unittest scripts/test_hosted_rollout.py -v` (5/5 passing)
- `backend/.venv/bin/ruff check deploy/hosted/rollout.py scripts/test_hosted_rollout.py`
- YAML validation on `.github/workflows/deploy-hosted.yml`
- `scripts/check_markdown_links.py`, `scripts/check_stale_workstream_wording.py`, `scripts/check_commitrail_records.py`
