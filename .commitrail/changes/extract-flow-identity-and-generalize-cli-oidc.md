# Extract Flow Identity Hosting and Generalize Workstream OIDC Consumers

- Initiative: None
- Durable disposition: Complete
- Intended merge outcome: All Flow Identity (Keycloak) hosting, themes, Java SPI, realm config, and provider tests move to `Flow-Research/flow-identity`; Workstream CLI, MCP, and backend verify standard same-origin HTTPS OIDC issuers (`RS256`, `ES256`, `EdDSA`) and optional RFC 8693 `act`/delegation claims, with a contributor-preserving `actor_identity_links` migration script.

## Intent

Remove Workstream-owned Keycloak hosting so Flow Identity is owned independently by `Flow-Research/flow-identity`, while generalizing Workstream's CLI, MCP, and backend token consumers for the portable Flow Identity Issuer (`https://identity.flowresearch.tech`).

## Bounded change

### Allowed

- `cli/internal/login/provider.go`, `cli/internal/login/device.go`, `cli/internal/login/login_test.go`
- `mcp_server/workstream_mcp/adapters/keycloak.py`
- `backend/app/schemas/auth.py`, `backend/app/adapters/auth/flow.py`, `backend/scripts/migrate_actor_identity_links.py`
- `deploy/identity/**` (removed; transferred to `Flow-Research/flow-identity`)
- `deploy/hosted/compose.identity.yml`, `deploy/hosted/bootstrap-identity.py` (removed)
- `deploy/hosted/compose.py`, `deploy/hosted/preflight.py`, `deploy/hosted/initialize-local-data.py`, `deploy/hosted/public.Caddyfile`, `deploy/hosted/release.env.example`
- `.github/workflows/identity.yml`, `.github/requirements/identity-browser.*`
- `scripts/test_identity_*.py`, `scripts/test_keycloak_configuration.py`, `scripts/identity_browser_runner.py`, `scripts/identity_mail_fixture.py` (removed)
- `scripts/test_hosted_release_config.py`, `scripts/test_hosted_local_data_initialization.py`, `scripts/test_public_ingress.py`
- This Commitrail record (`.commitrail/changes/extract-flow-identity-and-generalize-cli-oidc.md`)

### Not allowed

- Weakening PKCE S256, same-origin HTTPS discovery, audience/scope validation, or key-size bounds in CLI, MCP, or backend.
- Altering Workstream `ActorProfile` or `ActorIdentityLink` database schemas.

## Acceptance criteria

- [x] CLI (`cli/internal/login/provider.go`, `device.go`) accepts standard same-origin HTTPS OIDC discovery and verifies `RS256`, `ES256`, and `EdDSA` tokens.
- [x] MCP (`mcp_server/workstream_mcp/adapters/keycloak.py`) verifies `RS256`, `ES256`, and `EdDSA` with strict `alg`/`kty` pairing.
- [x] Backend (`backend/app/schemas/auth.py`, `backend/app/adapters/auth/flow.py`) parses optional RFC 8693 `act.sub`, `delegation_id`, and `space_id` claims.
- [x] `backend/scripts/migrate_actor_identity_links.py` preserves `actor_profile_id` and aborts on any `actor_profile_id` conflict.
- [x] Workstream no longer builds, bootstraps, or hosts Keycloak; transferred assets live in `Flow-Research/flow-identity`.

## Risk and review routing

- Risk class: L1 (authentication consumer + hosted deployment boundary)
- Required reviewers: Security, QA
- Human review focus: `sameOriginHTTPS` discovery/device guards in `cli/internal/login/`, `alg`/`kty` pairing in `mcp_server/workstream_mcp/adapters/keycloak.py`, conflict abort in `backend/scripts/migrate_actor_identity_links.py`, and non-Keycloak hosted guards in `deploy/hosted/preflight.py`.

## Evidence

- `cd cli && go test ./internal/login ./internal/command`
- `PYTHONPATH=mcp_server:packages/external-services pytest --noconftest mcp_server/tests/test_oauth_provider.py -q`
- `python3 -m unittest scripts.test_hosted_local_data_initialization.HostedLocalDataInitializationTests scripts.test_hosted_release_config -q`
- `python3 scripts/check_commitrail_records.py --base-ref origin/main`
