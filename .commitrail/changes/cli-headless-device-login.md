# Add headless CLI OAuth device login and opt-in file credential store

- Initiative: None
- Durable disposition: Complete
- Intended merge outcome: Headless and sandboxed environments (containers, remote SSH, AI agents) can authenticate the standalone Workstream CLI via `workstream login --device` (RFC 8628 OAuth 2.0 Device Authorization Grant) and persist sessions via an explicit opt-in `0600` file store (`--store file` or `WORKSTREAM_CREDENTIAL_STORE=file`), while desktop `workstream login` continues to default strictly to browser PKCE + OS keychain with zero silent fallback.

## Intent

Enable headless environments and AI agents running in containers without a browser or OS keychain to authenticate to Flow Identity without pasting bearer tokens into chat, while preserving Workstream's existing token verification, issuer/API-origin binding, consent, and desktop OS-keychain security guarantees.

## Current behavior

1. `cli/internal/login/browser.go` supports only local browser authorization-code + S256 PKCE redirect (`http://127.0.0.1:17843/callback`).
2. `cli/internal/login/session.go` stores sessions exclusively in `zalando/go-keyring` (OS keychain), failing in headless Linux containers where no desktop keyring exists.
3. `deploy/identity/realm_config.py` sets `"oauth2.device.authorization.grant.enabled": "false"` on `workstream-cli-login`, disabling RFC 8628 device authorization.

## Bounded change

### Allowed

- `deploy/identity/realm_config.py`, `deploy/identity/README.md`, and `scripts/test_keycloak_configuration.py` (enable `oauth2.device.authorization.grant.enabled` exclusively on `workstream-cli-login`, document existing-realm update, and assert all other clients remain disabled).
- `cli/internal/login/` (add RFC 8628 device authorization login, explicit `Store` mode selection between OS keychain default and opt-in `0600` file store, and unit tests).
- `cli/internal/command/login.go`, `cli/internal/command/command.go`, and `cli/internal/command/login_test.go` (wire `--device`, `--store`, and `WORKSTREAM_CREDENTIAL_STORE` across `login`, `logout`, `auth token`, and API client resolution).
- `cli/README.md` (document headless device login and `--store file` / `WORKSTREAM_CREDENTIAL_STORE=file`).
- This Commitrail record (`.commitrail/changes/cli-headless-device-login.md`).

### Not allowed

- Silent plaintext fallback when the OS keychain is unavailable (desktop default remains strict OS keychain).
- Weakening JWT/JWKS/RS256/audience/scope/issuer/API-origin verification or adding Workstream-owned password login.
- Enabling Device Authorization Grant on any Keycloak client other than `workstream-cli-login`.
- Backend product API or database schema changes.

## Design and decisions

- **Keycloak client scope:** Enable `"oauth2.device.authorization.grant.enabled": "true"` only on `workstream-cli-login`, preserving `consentRequired: true`, `publicClient: true`, `optionalClientScopes: ["workstream:access", "workstream-api-audience"]`, 300s RS256 access tokens, and single-use refresh token rotation.
- **Device authorization flow (`workstream login --device`):**
  - Validates `device_authorization_endpoint == issuer + "/protocol/openid-connect/auth/device"` from OIDC discovery.
  - Validates that returned `verification_uri` (and optional `verification_uri_complete`) shares the exact trusted issuer origin and HTTPS scheme and contains no control characters before printing instructions to stderr.
  - Polls `token_endpoint` with `grant_type=urn:ietf:params:oauth:grant-type:device_code` and `client_id=workstream-cli-login`, honoring bounded `interval`, `authorization_pending`, `slow_down` (+5s), `expired_token`, `access_denied`, and a bounded deadline (`min(expires_in, 10m)`).
  - Runs the existing `Client.verify(...)` JWT/JWKS/claims verifier before saving the session.
- **Explicit opt-in file credential store:**
  - `StoreModeKeychain` (`"keychain"`, default) vs `StoreModeFile` (`"file"`, opt-in via `--store file` on `login`/`logout`/`auth token` or `WORKSTREAM_CREDENTIAL_STORE=file` across all commands; unknown values fail closed).
  - File store writes the exact same encoded session to `<config_dir>/workstream/session.dat` inside the existing `0700` `ownedPrivate`-checked directory + `0600` flock lock, enforces `0600` regular non-symlink ownership on reads/writes, and uses atomic temp-file + rename so partial writes cannot corrupt credentials.

## Acceptance criteria

- [x] `workstream-cli-login` enables `oauth2.device.authorization.grant.enabled = "true"` and all other Keycloak clients keep it `"false"`, proven by `scripts/test_keycloak_configuration.py`.
- [x] `workstream login --device` completes RFC 8628 device authorization, validates `device_authorization_endpoint` and `verification_uri` origin, handles `authorization_pending`/`slow_down`/`access_denied`/`expired_token`, and verifies JWT/JWKS claims via `Client.verify`.
- [x] `Store` defaults strictly to OS keychain with zero silent fallback; explicit `--store file` / `WORKSTREAM_CREDENTIAL_STORE=file` persists, reads, refreshes, and removes sessions via `0600` private file with symlink/permission rejection.
- [x] `go mod verify`, `go mod tidy -diff`, `gofmt`, `go vet ./...`, `go test ./...`, and `go build` pass in `cli/`.
- [x] Repository hygiene (`check_markdown_links.py`, `check_stale_workstream_wording.py`, `check_commitrail_records.py --base-ref origin/main`) passes; internal security review running before PR ready.

## Risk and review routing

- Risk class: L1 (authentication / credential custody)
- Required reviewers: Security, QA
- Human review focus: `cli/internal/login/device.go` (endpoint/URI origin validation and polling bounds), `cli/internal/login/session.go` (strict opt-in file store permissions/symlink/atomic write guards), and `deploy/identity/realm_config.py` (device grant confined to `workstream-cli-login`).

## Evidence

| Claim | Command or proof | Result | Remaining uncertainty |
|---|---|---|---|
| Keycloak realm config confines device grant to `workstream-cli-login` | `python3 -m unittest scripts/test_keycloak_configuration.py` | Passed (17 tests) | Live Keycloak client update after merge. |
| Go CLI builds and passes all unit/security tests | `go mod verify`, `go mod tidy -diff`, `gofmt`, `go vet ./...`, `go test ./...`, `go build` in `cli/` | Passed locally | Hosted CI + live device login drill. |
| Repo hygiene checks pass | `check_markdown_links.py`, `check_stale_workstream_wording.py`, `check_commitrail_records.py --base-ref origin/main` | Passed locally | None. |

## Review findings

Internal security review identified 3 findings (1 Medium, 2 Low), all fixed before PR publication:
- `SEC-001` (Medium): Disallowed `StoreModeFile` on Windows (`fileStoreSupported = false` in `custody_windows.go`) so Windows credentials remain exclusively in Credential Manager rather than inheriting unchecked NTFS ACLs.
- `SEC-002` (Low): Pinned `validVerificationURI` to exact `/realms/flow/device`, rejected whitespace in URIs, and extended `hasControlChar` to reject non-printable runes and Unicode format/BiDi characters (`unicode.Cf`).
- `SEC-003` (Low): Removed the trailing newline in `saveFile` so `saveFile` and `readFile` agree at the 65536-byte cap.

No roadmap impact (`docs/roadmap_status.md` unchanged) because this extends the existing standalone CLI login surface with a headless OAuth device flow and opt-in file store without adding a new product capability or backend route.
