# Enable persistent offline refresh sessions for Workstream CLI

- Initiative: None
- Durable disposition: Complete
- Intended merge outcome: `workstream login` (both browser PKCE and `--device`) requests `offline_access` on `workstream-cli-login`, keeping short-lived 5-minute (`300s`) RS256 access tokens with automatic silent refresh while extending refresh session lifetime from 30m idle / 8h max to 30 days idle / 90 days max (single-use rotating refresh tokens), with immediate server-side RFC 7009 refresh-token revocation on `workstream logout`.

## Intent

Production CLI users and long-running headless agents currently get signed out after 30 minutes of inactivity (online `ssoSessionIdleTimeout`) or 8 hours max (`ssoSessionMaxLifespan`). Granting `offline_access` to `workstream-cli-login` gives production-grade 30-day idle / 90-day max rotating refresh sessions while keeping access tokens strictly capped at 5 minutes (`300s`) and revocable immediately via `workstream logout`.

## Current behavior

1. `deploy/identity/realm_config.py` assigns `offline_access` only to `garden_client(...)`, not `cli_client()` (`workstream-cli-login`).
2. `cli/internal/login/provider.go` requests `["openid", "workstream:access", "workstream-api-audience"]`, rejects `offline_access` in the verified token scope set, and calls `/protocol/openid-connect/logout` on `Logout(...)` instead of `/protocol/openid-connect/revoke`.

## Bounded change

### Allowed

- `deploy/identity/realm_config.py` and `deploy/identity/README.md` (attach `offline_access` to `cli_client()` optional scopes and document the existing-realm scope attachment step).
- `scripts/test_keycloak_configuration.py` and `scripts/test_identity_provider.py` (update offline-access confinement tests to allow `garden-*` and `workstream-cli-login` while keeping all other clients excluded).
- `cli/internal/login/provider.go`, `cli/internal/login/login_test.go`, and `cli/internal/login/device_test.go` (request `offline_access`, accept exact closed scope set `{openid, workstream:access}` or `{openid, workstream:access, offline_access}`, revoke refresh tokens via RFC 7009 `/protocol/openid-connect/revoke` on `Logout`).
- `cli/README.md` (document 5-minute access tokens, 30d idle / 90d max rotating refresh sessions, and `workstream logout` revocation).
- This Commitrail record (`.commitrail/changes/cli-persistent-offline-session.md`).

### Not allowed

- Extending access token lifetime beyond 300s or disabling single-use refresh token rotation (`revokeRefreshToken: true`, `refreshTokenMaxReuse: 0`).
- Assigning `offline_access` to `defaultClientScopes` or to `workstream-mcp-proof`, `workstream-swagger`, `workstream-api-login`, `workstream-mcp`, or `workstream-api`.
- Backend product API or database changes.

## Design and decisions

- **Short access tokens + bounded rotating offline refresh:** Access tokens stay strictly `<= 300s` (enforced by both Keycloak and `Client.verify`); refresh tokens use the realm's existing `persistent_connection_settings()` (`offlineSessionIdleTimeout = 30d`, `offlineSessionMaxLifespan = 90d`, `revokeRefreshToken = true`, `refreshTokenMaxReuse = 0`).
- **Explicit server-side revocation on logout:** `Client.Logout(...)` calls RFC 7009 `POST /protocol/openid-connect/revoke` with `client_id=workstream-cli-login`, `token_type_hint=refresh_token`, `token=<refresh_token>`, revoking both offline and online refresh tokens immediately.

## Acceptance criteria

- [x] `offline_access` is in `optionalClientScopes` only for `workstream-cli-login` and `garden-*` (never `defaultClientScopes`, never other clients), verified by `scripts/test_keycloak_configuration.py` and `scripts/test_identity_provider.py`.
- [x] `cli/internal/login` requests `offline_access`, verifies exact closed scope sets (still rejecting unknown scopes), and revokes refresh tokens via `/protocol/openid-connect/revoke` on `Logout`.
- [x] `go mod verify`, `go mod tidy -diff`, `gofmt`, `go vet ./...`, and `go test ./...` pass in `cli/`.
- [x] Repo hygiene checks (`check_markdown_links.py`, `check_stale_workstream_wording.py`, `check_commitrail_records.py --base-ref origin/main`) pass.

## Risk and review routing

- Risk class: L1 (OAuth session lifetime and revocation)
- Required reviewers: Security, QA
- Human review focus: `cli/internal/login/provider.go` (closed scope validation and RFC 7009 revocation) and `deploy/identity/realm_config.py` (`offline_access` confined to `workstream-cli-login` + `garden-*`).

## Evidence

| Claim | Command or proof | Result | Remaining uncertainty |
|---|---|---|---|
| Keycloak config confines `offline_access` | `python3 -m unittest scripts/test_keycloak_configuration.py` | Passed (17 tests) | Live Keycloak `workstream-cli-login` optional scope attachment after merge. |
| Go CLI tests pass | `go mod verify`, `go mod tidy -diff`, `gofmt`, `go vet ./...`, `go test ./...` in `cli/` | Passed locally | Hosted CI including `Flow Identity provider / issuer`. |
| Repo hygiene checks pass | `check_markdown_links.py`, `check_stale_workstream_wording.py`, `check_commitrail_records.py` | Passed locally | None. |

## Review findings

No roadmap impact (`docs/roadmap_status.md` unchanged) because this tunes OAuth refresh session longevity on the existing standalone CLI login client without adding a new product capability or backend route.
