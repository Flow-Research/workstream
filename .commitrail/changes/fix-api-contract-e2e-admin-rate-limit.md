# Prevent api_contract_e2e.py from tripping its own 30/min admin mutation rate limit

- Initiative: None
- Durable disposition: Complete
- Intended merge outcome: `backend/scripts/api_contract_e2e.py` passes reliably on fast CI runners without hitting `429 rate_limit_exceeded` at the final `POST /api/v1/admin-role-grants` step, while keeping rate-control enforcement active and leaving production defaults in `backend/app/core/config.py` unchanged.

## Intent

Fix a pre-existing CI timing failure in `Backend / full-suite` (`API contract real API e2e`) where `manager_token` exceeds the default `30`/minute `ADMIN_MUTATION_SCOPE` limit when the E2E script completes within a single 60-second window.

## Current behavior

`backend/scripts/api_contract_e2e.py` leaves `WORKSTREAM_API_ADMIN_MUTATION_RATE_LIMIT` at its production default (`30` per 60s). Because the drill issues more than 30 admin mutations under `manager_token`, fast GitHub Actions runners fail deterministically at line 2082 (`POST /api/v1/admin-role-grants`) with `429 rate_limit_exceeded`.

## Bounded change

### Allowed

- `backend/scripts/api_contract_e2e.py` (set `env.setdefault("WORKSTREAM_API_ADMIN_MUTATION_RATE_LIMIT", "120")` in the E2E server environment).
- This Commitrail record (`.commitrail/changes/fix-api-contract-e2e-admin-rate-limit.md`).

### Not allowed

- Changing production defaults in `backend/app/core/config.py` or disabling rate-control enforcement.
- Modifying `exercise_rate_control_contract` (which proves durable `limit=1` rate-limit denial directly).

## Design and decisions

- Set `env.setdefault("WORKSTREAM_API_ADMIN_MUTATION_RATE_LIMIT", "120")` in `build_api_environment()` inside `backend/scripts/api_contract_e2e.py` so rate-control middleware remains fully active on the test server without changing production settings or weakening `exercise_rate_control_contract`.

## Acceptance criteria

- [x] `ruff check` and `ruff format --check` pass on `backend/scripts/api_contract_e2e.py`.
- [x] `check_markdown_links.py`, `check_stale_workstream_wording.py`, and `check_commitrail_records.py --base-ref origin/main` pass.
- [ ] `Backend / full-suite` (`API contract real API e2e`) passes in hosted CI.

## Risk and review routing

- Risk class: L3 (test harness script only; zero production code changes)
- Required reviewers: CI/QA
- Human review focus: Confirm `WORKSTREAM_API_ADMIN_MUTATION_RATE_LIMIT` is overridden only in the E2E script harness and not in production config.

## Evidence

| Claim | Command or proof | Result | Remaining uncertainty |
|---|---|---|---|
| Script lint/format and hygiene pass | `ruff check`, `ruff format --check`, `check_markdown_links.py`, `check_stale_workstream_wording.py`, `check_commitrail_records.py` | Passed locally | Hosted `Backend / full-suite` run on PR head. |

## Review findings

No roadmap impact (`docs/roadmap_status.md` unchanged) because this fixes an E2E harness rate-limit budget in `backend/scripts/api_contract_e2e.py`.
