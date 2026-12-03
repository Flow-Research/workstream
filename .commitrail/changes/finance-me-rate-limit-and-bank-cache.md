# Rate-Limit Contributor Finance Self-Service Routes & Cache Bank Directory

- Initiative: None
- Durable disposition: Complete
- Intended merge outcome: Contributor self-service Finance routes (`/api/v1/finance/me/*`) enforce per-actor rate limits via `RateControlService` (30/min mutations, 120/min reads) and cache Paystack's NGN bank directory for 10 minutes per API process to prevent outbound Paystack API abuse.

## Intent

Protect outbound Paystack API calls (`GET /bank` and `GET /bank/resolve`) from abuse by authenticated beta/production users without introducing a parallel rate-limiting subsystem.

## Bounded change

- Allowed files:
  - `backend/app/api/deps/finance.py`
  - `backend/app/modules/finance/me_router.py`
  - `backend/tests/finance/test_finance_primitives.py`
  - `.commitrail/changes/finance-me-rate-limit-and-bank-cache.md`
- Prohibited changes:
  - No changes to Paystack webhook authentication, encryption, or payout execution semantics.

## Acceptance criteria

- `require_human_contributor` enforces `ADMIN_MUTATION_SCOPE` (`30/min`) on non-read HTTP methods (`POST`/`DELETE`) and `AUTHORIZATION_READ_SCOPE` (`120/min`) on `GET` requests.
- `GET /api/v1/finance/me/banks` caches non-empty bank directory results on `request.app.state` for 600 seconds.
- Focused unit tests verify both rate-limit scope selection and bank-directory TTL caching.

## Risk and review routing

- Risk class: L1 (API Rate Control & Read Caching)
- Roadmap impact: None — beta security hardening for existing Finance endpoints.
- Human review focus: Confirm empty/error bank responses are never cached and rate limits apply cleanly to both reads and mutations.

## Evidence

- `ruff check`, `pytest backend/tests/finance/test_finance_primitives.py`, `module_boundaries`, `authorization_boundary`, `test_structure_boundary`, `check_commitrail_records.py`, `check_markdown_links.py`, and `check_stale_workstream_wording.py` passed.
