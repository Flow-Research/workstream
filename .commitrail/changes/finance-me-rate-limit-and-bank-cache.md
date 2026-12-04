# Security, Rate-Limiting & Performance Hardening

- Initiative: None
- Durable disposition: Complete
- Intended merge outcome: Close all verified API security findings (Finance cross-project/system privilege escalation and cross-project concealment, revoked identity link and suspended actor bypasses, streaming webhook body bounds, pre-form submission ownership gating, duplicate `finding_id` schema validation on upload authorization, bounded ZIP archive inspection, guide upload authorization ordering, canonical rate limiting across Flow-authenticated routes via `resolve_authorization_actor`, outermost HTTP security response headers, `/ready` TTL cache, and Paystack startup telemetry) and database/performance findings (migration `0017_security_and_perf` with 9 composite/partial indexes including human-revision deadline and submission lookups, tuned API DB pool/timeouts with SQLSTATE `57014` cleanup-sweep handling, worker-process shared Celery `AsyncEngine`, batched N+1 query paths, and SQL-aggregated contributor earnings).

## Intent

Harden the Workstream API, Finance module, database schema, and Celery workers end to end before beta/production traffic without introducing parallel subsystems or duplicating pull requests.

## Bounded change

- Allowed files:
  - `backend/alembic/env.py`
  - `backend/alembic/versions/0017_security_and_perf.py`
  - `backend/app/adapters/artifacts/__init__.py`
  - `backend/app/adapters/artifacts/source_cleanup_worker.py`
  - `backend/app/api/deps/authorization.py`
  - `backend/app/api/deps/finance.py`
  - `backend/app/api/deps/rate_controls.py`
  - `backend/app/api/routes/artifact_submissions.py`
  - `backend/app/api/routes/health.py`
  - `backend/app/api/routes/reviews.py`
  - `backend/app/core/config.py`
  - `backend/app/db/session.py`
  - `backend/app/main.py`
  - `backend/app/modules/api_controls/service.py`
  - `backend/app/modules/artifacts/api/submission_upload_authorization.py`
  - `backend/app/modules/artifacts/guide_documents.py`
  - `backend/app/modules/artifacts/guide_formats.py`
  - `backend/app/modules/authorization/guide_document_upload_authorizations.py`
  - `backend/app/modules/authorization/repository.py`
  - `backend/app/modules/finance/admin_router.py`
  - `backend/app/modules/finance/me_router.py`
  - `backend/app/modules/finance/payout_batch_service.py`
  - `backend/app/modules/finance/webhook_router.py`
  - `backend/app/modules/projects/guide_compilation/document_scope.py`
  - `backend/app/modules/projects/router.py`
  - `backend/app/modules/reviews/decision/service.py`
  - `backend/app/modules/tasks/authorized_commands.py`
  - `backend/app/modules/tasks/contributor_reads.py`
  - `backend/app/workers/async_runner.py`
  - `backend/app/workers/celery_app.py`
  - `backend/app/workers/finance.py`
  - `backend/app/workers/outbox.py`
  - `backend/app/workers/post_policy.py`
  - `backend/app/workers/project_setup.py`
  - `backend/app/workers/reviews.py`
  - `backend/app/workers/revision_recovery.py`
  - `backend/tests/authentication/test_token_contract.py`
  - `backend/tests/authorization/admin_access/fault_support.py`
  - `backend/tests/authorization/task_locked_context/test_concurrency.py`
  - `backend/tests/authorization/task_reads/test_concurrency.py`
  - `backend/tests/conftest.py`
  - `backend/tests/finance/test_finance_primitives.py`
  - `backend/tests/finance/test_finance_storage.py`
  - `backend/tests/finance/test_fulfillment_receipt_migration.py`
  - `backend/tests/finance/test_fulfillment_root_migration.py`
  - `backend/tests/finance/test_selected_reward_migration.py`
  - `backend/tests/tasks/test_public_submission_upload_authorization.py`
  - `backend/tests/test_alembic.py`
  - `.commitrail/changes/finance-me-rate-limit-and-bank-cache.md`
- Prohibited changes:
  - No changes to Paystack live-mode credentials, webhook cryptographic verification algorithms, or trigger-enforced fulfillment ledger invariants.
  - No weakening of authorization, locked lineage, or immutable evidence invariants.

## Acceptance criteria

- Finance admin routes enforce strict system-scope or resource-resolved project-scope `finance_authority` grants, conceal resources from callers with no `finance_authority` grant, and never trust spoofable `?project_id` query parameters.
- Finance, Reviews, and Admin authorization verify both `ActorProfile.status == "active"` and the presented `ActorIdentityLink.status == "active"`.
- Paystack webhook ingestion streams bounded bytes and rejects oversized payloads with `413`; multipart submission intake checks rate limit, `Content-Length`, and active assignment ownership before `request.form()`; ZIP inspection reads bounded 64 KiB chunks; guide upload authorization runs before `media_type`/`byte_count` validation.
- Canonical `RateControlService` rate limits cover Flow-authenticated routes without double-counting or altering OpenAPI contracts; outermost HTTP security headers cover all API responses including early 400/500 responses; `/ready` caches successful readiness checks for 2 seconds.
- Migration `0017_security_and_perf` creates 9 hot-path composite/partial indexes (including human-review revision deadline expiry and submission lookup indexes). Deployment note: `CREATE INDEX` acquires a `SHARE` lock per table during upgrade (apply during a low-write beta maintenance window; manual revert drops the 9 `ix_*` indexes and restores `alembic_version` to `0016_human_rev_intake_expiry`).
- API DB pool/timeouts are configurable with production defaults; cleanup sweeps treat PostgreSQL SQLSTATE `57014` (`query_canceled`) like `TimeoutError`; Celery workers reuse a process-scoped event loop and pooled `AsyncEngine`.
- N+1 loops in review chain reads, guide document resolution, bulk task creation, and payout batch release are batched/bounded; contributor earnings summary uses SQL `GROUP BY` aggregation; contributor assignment page subqueries respect the `state` filter.

## Risk and review routing

- Risk class: L1 (API Security, Authorization, Database Migration, Worker Lifecycle)
- Roadmap impact: None — beta/production security and performance hardening of existing shipped v0.1 surfaces without changing capability scope or delivery gates.
- Human review focus: Verify Finance admin project-scope enforcement, active identity-link enforcement, rate-limit deduplication in `resolve_authorization_actor`, and forward-only migration `0017_security_and_perf`.

## Evidence

- `ruff check`, `module_boundaries.py validate`, `authorization_boundary.py validate`, `test_structure_boundary.py validate`, `check_commitrail_records.py`, `check_markdown_links.py`, `check_stale_workstream_wording.py`, unit tests (`test_finance_primitives.py`, `test_config.py`, `test_public_submission_upload_authorization.py`), MCP contract drift checks, and isolated real-PostgreSQL migration `0001`->`0017` + Finance/Authorization/Review tests passed.
