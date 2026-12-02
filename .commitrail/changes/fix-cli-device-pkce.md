# Send S256 PKCE parameters in CLI OAuth device authorization flow

- Initiative: None
- Durable disposition: Complete
- Intended merge outcome: `workstream login --device` sends `code_challenge` + `code_challenge_method=S256` on the device authorization POST and `code_verifier` on token polling, matching Keycloak's mandatory S256 PKCE enforcement on `workstream-cli-login` without relaxing Keycloak's PKCE requirement.

## Intent

Live verification against `https://identity.flowresearch.tech/realms/flow/protocol/openid-connect/auth/device` after enabling OAuth 2.0 Device Authorization Grant on `workstream-cli-login` showed that Keycloak enforces `pkce.code.challenge.method = S256` on device authorization requests (`Missing parameter: code_challenge_method`). Sending S256 PKCE from `LoginDevice` satisfies Keycloak while keeping mandatory PKCE intact on `workstream-cli-login`.

## Current behavior

`cli/internal/login/device.go` sends `client_id` and `scope` to `/protocol/openid-connect/auth/device` without `code_challenge` / `code_challenge_method`, and polls `/protocol/openid-connect/token` without `code_verifier`.

## Bounded change

### Allowed

- `cli/internal/login/device.go` (generate PKCE verifier, send `code_challenge` + `code_challenge_method=S256` to `/auth/device`, send `code_verifier` to `/token`).
- `cli/internal/login/device_test.go` (verify S256 PKCE challenge/verifier round-trip and assert `code_verifier` never prints to output).
- This Commitrail record (`.commitrail/changes/fix-cli-device-pkce.md`).

### Not allowed

- Relaxing `pkce.code.challenge.method = S256` in Keycloak.
- Backend or deploy changes.

## Design and decisions

- Use `oauth2.GenerateVerifier()` and `oauth2.S256ChallengeFromVerifier(verifier)` (the same standard library helper used by `browser.go`).

## Acceptance criteria

- [x] `cli/internal/login/device.go` sends `code_challenge_method=S256` and `code_challenge` on `/auth/device` and `code_verifier` on `/token`.
- [x] `device_test.go` fails if PKCE challenge/verifier is missing or mismatched and confirms `code_verifier` never leaks to output.
- [x] `go mod verify`, `go mod tidy -diff`, `gofmt`, `go vet ./...`, and `go test ./...` pass in `cli/`.

## Risk and review routing

- Risk class: L2 (CLI OAuth flow)
- Required reviewers: Security, QA
- Human review focus: `cli/internal/login/device.go` PKCE parameter handling.

## Evidence

| Claim | Command or proof | Result | Remaining uncertainty |
|---|---|---|---|
| Live Keycloak accepts device auth with S256 PKCE | `POST https://identity.flowresearch.tech/realms/flow/protocol/openid-connect/auth/device` with `code_challenge_method=S256` | Returned `200 OK` with `verification_uri` and `user_code` | Live browser approval drill after PR merge. |
| Go CLI tests and checks pass | `go mod verify`, `go mod tidy -diff`, `gofmt`, `go vet ./...`, `go test ./...` in `cli/` | Passed locally | Hosted CI on PR head. |

## Review findings

No roadmap impact (`docs/roadmap_status.md` unchanged).
