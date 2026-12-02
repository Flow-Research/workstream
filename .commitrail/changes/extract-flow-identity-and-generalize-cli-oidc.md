# Extract Flow Identity Hosting and Generalize Workstream OIDC Consumers

- **Initiative:** None
- **Status:** Complete
- **Risk Class:** L1 (Auth consumer + hosted deployment boundary)

## Intent
Move all Flow Identity (Keycloak) hosting, configuration, themes, Java SPI, and provider tests out of the Workstream repository into the dedicated `Flow-Research/flow-identity` repository, and generalize Workstream's CLI and MCP OIDC consumers so they stop hardcoding Keycloak-specific paths (`/realms/flow`, `/protocol/openid-connect/certs`) and `RS256`-only verification.

## Scope
- **Allowed files:**
  - `cli/internal/login/provider.go`, `cli/internal/login/login_test.go`
  - `mcp_server/workstream_mcp/adapters/keycloak.py`
  - `deploy/identity/**` (removed; transferred to `Flow-Research/flow-identity`)
  - `deploy/hosted/compose.identity.yml`, `deploy/hosted/bootstrap-identity.py` (removed)
  - `deploy/hosted/compose.py`, `deploy/hosted/preflight.py`, `deploy/hosted/initialize-local-data.py`, `deploy/hosted/public.Caddyfile`, `deploy/hosted/release.env.example`
  - `.github/workflows/identity.yml`, `.github/requirements/identity-browser.*`
  - `scripts/test_identity_*.py`, `scripts/test_keycloak_configuration.py`, `scripts/identity_*.py` (removed)
  - `scripts/test_hosted_release_config.py`, `scripts/test_hosted_local_data_initialization.py`, `scripts/test_public_ingress.py`
- **Prohibited changes:**
  - Do not weaken PKCE S256, same-origin HTTPS discovery, audience/scope validation, or key-size bounds in CLI or MCP.
  - Do not alter Workstream backend `ActorProfile` or `ActorIdentityLink` schemas in this PR.

## Acceptance Criteria
- CLI (`cli/internal/login/provider.go`) accepts any clean HTTPS issuer URL via same-origin OIDC discovery and verifies `RS256`, `ES256`, and `EdDSA` tokens (proved by `TestStandardRootIssuerAndEdDSASigningKey`).
- MCP (`mcp_server/workstream_mcp/adapters/keycloak.py`) verifies `RS256`, `ES256`, and `EdDSA` with strict `alg`/`kty` pairing.
- Workstream no longer builds, bootstraps, or hosts Keycloak; all transferred identity assets live in `Flow-Research/flow-identity`.
- Existing Workstream CLI, MCP OAuth, hosted local-data, and hosted release-config tests pass.

## Verification & Human Review Focus
- `cd cli && go test ./internal/login ./internal/command`
- `PYTHONPATH=mcp_server:packages/external-services pytest --noconftest mcp_server/tests/test_oauth_provider.py -q`
- `python3 -m unittest scripts.test_hosted_local_data_initialization.HostedLocalDataInitializationTests scripts.test_hosted_release_config -q`
- **Human focus:** Verify `sameOriginHTTPS` discovery guard in `cli/internal/login/provider.go`, `alg`/`kty` pairing in `mcp_server/workstream_mcp/adapters/keycloak.py`, and that no Workstream hosted service lost non-Keycloak guards in `deploy/hosted/preflight.py`.
