# Normalize Root Issuer Trailing Slash in MCP Healthcheck

- Initiative: None
- Durable disposition: Complete
- Intended merge outcome: `mcp_server/workstream_mcp/healthcheck.py` normalizes trailing slashes when comparing `authorization_servers` against `WORKSTREAM_MCP_TOKEN_ISSUER`, so root issuer URLs like `https://identity.flowresearch.tech` (which Pydantic `AnyHttpUrl` serializes with a trailing `/`) pass container readiness checks.

## Intent

Fix a false-negative healthcheck failure in `workstream-mcp` when `WORKSTREAM_MCP_TOKEN_ISSUER` is a root HTTPS URL (`https://identity.flowresearch.tech`) without a path segment.

## Bounded change

### Allowed

- `mcp_server/workstream_mcp/healthcheck.py`
- `.commitrail/changes/fix-mcp-healthcheck-root-issuer.md`

### Not allowed

- Weakening resource URL or 401 challenge checks in `healthcheck.py`.

## Acceptance criteria

- [x] `healthcheck.py` accepts `["https://identity.flowresearch.tech/"]` when `WORKSTREAM_MCP_TOKEN_ISSUER=https://identity.flowresearch.tech` and continues rejecting mismatched origins or paths.

## Risk and review routing

- Risk class: L0 (small readiness check bugfix)
- Required reviewers: QA
- Human review focus: `mcp_server/workstream_mcp/healthcheck.py` normalization check.

## Evidence

- `python3 scripts/check_commitrail_records.py --base-ref origin/main`
- `PYTHONPATH=mcp_server:packages/external-services pytest --noconftest mcp_server/tests/test_oauth_provider.py -q`
