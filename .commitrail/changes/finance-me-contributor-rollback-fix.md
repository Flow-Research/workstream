# Fix `/api/v1/finance/me/*` HTTP 500 on Expired ORM Profile After Rollback

- Initiative: None
- Durable disposition: Complete
- Intended merge outcome: Contributor self-service Finance routes (`/api/v1/finance/me/earnings`, `/api/v1/finance/me/banks`, `/api/v1/finance/me/bank-accounts`) read `ResolvedActor` ORM attributes (including `contact_email`) before rolling back the DB session, preventing SQLAlchemy async `MissingGreenlet` 500s on live requests.

## Intent

Fix the live-drill HTTP 500 regression on `/api/v1/finance/me/*` where `require_human_contributor` called `await session.rollback()` before reading `resolved.profile` and `resolved.identity_link`, expiring those SQLAlchemy ORM instances and raising `MissingGreenlet`, and also read `profile.email` instead of `profile.contact_email`.

## Bounded change

- Allowed files:
  - `backend/app/api/deps/finance.py`
  - `backend/tests/finance/test_finance_primitives.py`
  - `.commitrail/changes/finance-me-contributor-rollback-fix.md`
- Prohibited changes:
  - Do not change authorization rules, service-actor denial, or Finance domain schemas.

## Acceptance criteria

- `require_human_contributor` extracts `actor_id`, `identity_link_id`, `kind`, `service_identity`, `display_name`, and `contact_email` before calling `await session.rollback()`.
- A focused regression test fails if ORM attributes are accessed after `session.rollback()` and verifies `contact_email` populates `FinanceCallerPrincipal.email`.
- `ruff check`, `pytest`, and Commitrail hygiene checks pass.

## Risk and review routing

- Risk class: L1 (API Dependency Bug Fix)
- Roadmap impact: None — production bug fix for contributor self-service Finance endpoints.
- Human review focus: Confirm `session.rollback()` still runs before returning the principal and non-human actors still receive HTTP 403.

## Evidence

- `ruff check`, `pytest backend/tests/finance/test_finance_primitives.py`, `check_commitrail_records.py`, `check_markdown_links.py`, and `check_stale_workstream_wording.py` passed.
