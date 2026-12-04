# Enforce GHCR Digest-Pinned Hosted Deployment Rule in AGENTS.md

- Initiative: None
- Durable disposition: Complete
- Intended merge outcome: Document the mandatory hosted deployment procedure in `AGENTS.md` so every deployment pulls only CI-built, digest-pinned GHCR images published from `main` by `.github/workflows/deploy-hosted.yml`, never locally built or tunneled images.

## Intent

Prevent ad hoc workstation image builds or host-local registry pushes during hosted deployments by making the GHCR digest-pinned pull-only release rule explicit in `AGENTS.md`.

## Bounded change

- Allowed files:
  - `AGENTS.md`
  - `deploy/hosted/rollout.py`
  - `deploy/hosted/OPERATIONS_RUNBOOK.md`
  - `deploy/hosted/README.md`
  - `scripts/test_hosted_rollout.py`
  - `.commitrail/changes/hosted-deploy-ghcr-rule.md`
- Prohibited changes:
  - No runtime API, database, or workflow changes.

## Acceptance criteria

- `AGENTS.md` explicitly requires pulling `origin/main`, using the digest-pinned GHCR images published by `.github/workflows/deploy-hosted.yml`, pulling only those images on the server, pinning them in `/etc/workstream/release.env`, taking a pre-deploy backup, running `migrate`, and rolling out via `deploy/hosted/compose.py`.
- `AGENTS.md` explicitly prohibits building production release images on a local workstation or pushing them to a host-local registry.

## Risk and review routing

- Risk class: L3 (Process/Documentation Policy)
- Roadmap impact: None — deployment discipline rule in `AGENTS.md` only; no capability or roadmap change.
- Human review focus: Confirm the hosted deployment rule in `AGENTS.md` matches the intended GHCR-only rollout process.

## Evidence

- `check_commitrail_records.py`, `check_markdown_links.py`, and `check_stale_workstream_wording.py` passed.
