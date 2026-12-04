# Single-Node Python Throughput & Crash-Recovery Hardening

- Initiative: None
- Durable disposition: Complete
- Intended merge outcome: Multiply single-node Python API throughput (multi-worker Uvicorn with `--no-access-log` and `--timeout-keep-alive 35`, Postgres `max_connections=200` + `shared_buffers=256MB`, Caddy `max_conns_per_host 128`, short-circuited no-exporter `ObservabilityMiddleware`, `DEBUG`-level auth verifier metric logging, cached parsed JWK keys, single-flight `/api/v1/ready` lock + cached `expected_schema_revision`, deduplicated actor-lookup queries, and throttled rate-control pruning) and close verified crash/concurrency recovery gaps (idempotent savepoint handling on concurrent Finance webhooks/obligation admissions, `FinancePayoutUnavailableError` handling in transfer initiation, post-lock idempotency replay in Human Review `claim`/`decide`, and `soft_time_limit`/`time_limit` on `concurrency=1` periodic Celery scans).

## Intent

Maximize single-node Python API capacity before horizontal scaling and eliminate verified concurrency/crash recovery edge cases surfaced by live load testing and deep-dive fault audits.

## Bounded change

- Allowed files:
  - `backend/app/adapters/auth/flow.py`
  - `backend/app/adapters/auth/metrics.py`
  - `backend/app/api/deps/authorization.py`
  - `backend/app/api/routes/health.py`
  - `backend/app/core/observability.py`
  - `backend/app/db/schema.py`
  - `backend/app/modules/api_controls/service.py`
  - `backend/app/modules/finance/execution_service.py`
  - `backend/app/modules/finance/outbox_handlers.py`
  - `backend/app/modules/reviews/decision/service.py`
  - `backend/app/modules/reviews/service.py`
  - `backend/app/workers/async_runner.py`
  - `backend/app/workers/finance.py`
  - `backend/app/workers/post_policy.py`
  - `backend/app/workers/project_setup.py`
  - `backend/app/workers/reviews.py`
  - `backend/app/workers/revision_recovery.py`
  - `deploy/hosted/compose.local-data.yml`
  - `deploy/hosted/compose.yml`
  - `deploy/hosted/public.Caddyfile`
  - `.commitrail/changes/single-node-perf-and-crash-resilience.md`
- Prohibited changes:
  - No schema migrations, no changes to Paystack live-mode credentials, and no weakening of authorization, idempotency, or immutable evidence invariants.

## Acceptance criteria

- `/api/v1/ready` uses a per-app `asyncio.Lock` single-flight guard and cached `expected_schema_revision()` so concurrent probes on cache expiry cannot stampede PostgreSQL or re-parse Alembic files on the event loop.
- `ObservabilityMiddleware` short-circuits when no OTLP/custom exporters are configured while preserving full tracing/metrics whenever exporters are attached.
- `FlowAuthVerifier` caches parsed JWK keys across requests, `InProcessAuthVerifierMetrics` logs per-request increments at `DEBUG`, `resolve_authorization_actor` avoids duplicate actor SELECTs, and `RateControlService` throttles `prune_expired` in non-test environments.
- Hosted `compose.yml` runs 2 Uvicorn workers (`--no-access-log --timeout-keep-alive 35`) with `WORKSTREAM_DB_POOL_SIZE=10`/`WORKSTREAM_DB_MAX_OVERFLOW=8`, `compose.local-data.yml` tunes Postgres (`max_connections=200`, `shared_buffers=256MB`, `pids_limit: 256`), and `public.Caddyfile` raises API `max_conns_per_host` to `128`.
- Concurrent duplicate Finance webhook/obligation admissions resolve idempotently via savepoint `IntegrityError` handling; concurrent duplicate Human Review `claim`/`decide` re-check idempotency after row locks; all `concurrency=1` periodic Celery scan tasks enforce `soft_time_limit=120`/`time_limit=180`.

## Risk and review routing

- Risk class: L1 (API Hot Path, Auth/Observability Middleware, Finance/Review Concurrency, Hosted Compose)
- Roadmap impact: None — single-node performance and crash-recovery hardening of existing shipped v0.1 surfaces.
- Human review focus: Verify DB connection budget (`2 workers * 18` + workers <= `max_connections=200`), `ObservabilityMiddleware` exporter guard, and savepoint idempotency replay paths.

## Evidence

- `ruff check`, `module_boundaries.py validate`, `test_hosted_release_config.py`, `test_observability.py`, `test_finance_primitives.py`, `test_token_contract.py`, `check_commitrail_records.py`, `check_markdown_links.py`, and `check_stale_workstream_wording.py` passed.
