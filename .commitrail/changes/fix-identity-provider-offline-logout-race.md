# Eliminate 1-second notBefore race in offline-refresh identity provider test

- Initiative: None
- Durable disposition: Complete
- Intended merge outcome: `test_garden_offline_refresh_survives_browser_logout_but_not_revocation` in `scripts/test_identity_provider.py` ends every online browser session deterministically without setting user-wide `notBefore`, eliminating the 1-second boundary flake while preserving the exact browser-logout survival and explicit-revocation assertions.

## Intent

Fix a pre-existing 1-second timing flake in `Flow Identity provider / issuer` (`scripts/test_identity_provider.py:267-269`) that causes ~50% intermittent `400` failures across unrelated PRs.

## Current behavior

`test_garden_offline_refresh_survives_browser_logout_but_not_revocation` calls `POST /admin/realms/flow/users/{id}/logout` after obtaining an `offline_access` refresh token. In Keycloak 26, that admin endpoint sets `user.notBefore` to the current epoch second; whenever `login()` and `logout()` straddle a 1-second clock tick (`iat < notBefore`), Keycloak rejects the offline refresh token with `400`.

## Bounded change

### Allowed

- `scripts/test_identity_provider.py` (delete every online session via `GET /admin/realms/flow/users/{id}/sessions` + `DELETE /admin/realms/flow/sessions/{session_id}` and assert zero online sessions remain).
- This Commitrail record (`.commitrail/changes/fix-identity-provider-offline-logout-race.md`).

### Not allowed

- Weakening offline-token revocation checks, Keycloak realm config, or any other identity provider test.

## Design and decisions

- Query `/admin/realms/flow/users/{id}/sessions`, assert at least one online browser session exists, delete every online session via `DELETE /admin/realms/flow/sessions/{id}`, and assert `/users/{id}/sessions` is empty before testing offline refresh survival and subsequent `/protocol/openid-connect/revoke` denial.

## Acceptance criteria

- [x] `scripts/test_identity_provider.py` passes lint and hygiene checks.
- [ ] `Flow Identity provider / issuer` passes cleanly in hosted CI.

## Risk and review routing

- Risk class: L3 (test harness race fix only; zero production or realm config changes)
- Required reviewers: QA
- Human review focus: Confirm online browser sessions are verified non-empty before deletion and empty afterward, and offline revocation remains tested.

## Evidence

| Claim | Command or proof | Result | Remaining uncertainty |
|---|---|---|---|
| Hygiene checks pass | `check_markdown_links.py`, `check_stale_workstream_wording.py`, `check_commitrail_records.py --base-ref origin/main` | Passed locally | Hosted `Flow Identity provider / issuer` run on PR head. |

## Review findings

No roadmap impact (`docs/roadmap_status.md` unchanged).
