# Automatic hosted deployment on merge to main

- Initiative: None
- Durable disposition: Complete
- Intended merge outcome: Every push to `main` builds and publishes digest-pinned `backend-agents`, `backend-omnicore`, and `mcp` images to GHCR, and when `HOSTED_DEPLOY_ENABLED=true` is configured in the `production` GitHub Environment, automatically rolls out the exact commit over SSH using `deploy/hosted/rollout.py` and `deploy/hosted/compose.py` with automatic rollback on failure.

## Intent

Eliminate manual image building, digest copying, and SSH rollout steps after merging to `main`, while preserving Workstream's digest-pinned release invariant, `compose.py` preflight/migration/consumer-first shutdown sequence, and secret isolation.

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

- Pushing to `main` (or manual `workflow_dispatch`) builds and pushes `linux/amd64` `backend-agents`, `backend-omnicore`, and `mcp` images to GHCR and captures immutable `@sha256:` digests.
- `deploy/hosted/rollout.py` rejects non-digest image tags, selects `backend-omnicore` vs `backend-agents` from `WORKSTREAM_PROJECT_AGENT_RUNTIME`, preserves `backend-agents` for `WORKSTREAM_MODEL_PROXY_IMAGE`, preserves `release.env` comments/permissions, runs `migrate -> stop -> up --detach --wait`, and restores the backup `release.env` + `resume` on failure.
- `scripts/test_hosted_rollout.py` passes locally; markdown links, stale wording, and Commitrail record checks pass.

## Risk and verification

- Risk class: L1 (release/deployment automation; gated by GitHub `production` environment and explicit `HOSTED_DEPLOY_ENABLED=true`).
- Verification: `python3 -m unittest scripts/test_hosted_rollout.py -v`, `ruff check`, YAML validation, `scripts/check_markdown_links.py`, `scripts/check_stale_workstream_wording.py`, `scripts/check_commitrail_records.py`.
- Reviewers: `ci-integrity`, `security`, `senior-engineer`.
- Human review focus: Verify `deploy-hosted.yml` permissions (`packages: write` scoped to `publish-images` only), strict SSH host-key checking, and `rollout.py` rollback behavior.
