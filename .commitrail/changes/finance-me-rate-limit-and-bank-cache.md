# Security, Rate-Limiting & Performance Hardening

- Initiative: None
- Durable disposition: Complete
- Intended merge outcome: Close all verified API security findings (Finance cross-project/system privilege escalation, revoked identity link and suspended actor bypasses, streaming webhook body bounds, pre-form submission ownership gating, bounded ZIP archive inspection, guide upload authorization ordering, canonical rate limiting across all Flow-authenticated routers, HTTP security response headers, `/ready` TTL cache, and Paystack startup telemetry) and all verified database/performance findings (shared lifecycle advisory/row locks, sequence-backed fulfillment ordinals, migration `0016_security_and_perf` with 7 composite/partial indexes, tuned API DB pool/timeouts, worker-process shared Celery `AsyncEngine`, batched N+1 query paths, and SQL-aggregated contributor earnings).

## Intent

Harden the Workstream API, Finance module, database schema, and Celery workers end to end before beta/production traffic without introducing parallel subsystems or duplicating pull requests.

## Bounded change

- Allowed files:
  - `backend/alembic/env.py`
  - `backend/alembic/versions/0016_security_and_perf.py`
  - `backend/app/adapters/artifacts/internal_workers.py`
  - `backend/app/adapters/artifacts/source_cleanup_worker.py`
  - `backend/app/api/deps/api_controls.py`
  - `backend/app/api/deps/authorization.py`
  - `backend/app/api/deps/finance.py`
  - `backend/app/api/router.py`
  - `backend/app/api/routes/artifact_submissions.py`
  - `backend/app/api/routes/auth.py`
  - `backend/app/api/routes/guide_proposals.py`
  - `backend/app/api/routes/health.py`
  - `backend/app/api/routes/reviews.py`
  - `backend/app/core/config.py`
  - `backend/app/db/session.py`
  - `backend/app/main.py`
  - `backend/app/modules/artifacts/guide_documents.py`
  - `backend/app/modules/artifacts/guide_formats.py`
  - `backend/app/modules/artifacts/router.py`
  - `backend/app/modules/authorization/guide_document_upload_authorizations.py`
  - `backend/app/modules/authorization/repository.py`
  - `backend/app/modules/compensation/fulfillment/service.py`
  - `backend/app/modules/finance/admin_router.py`
  - `backend/app/modules/finance/me_router.py`
  - `backend/app/modules/finance/payout_batch_service.py`
  - `backend/app/modules/finance/webhook_router.py`
  - `backend/app/modules/projects/create_router.py`
  - `backend/app/modules/projects/guide_compilation/document_scope.py`
  - `backend/app/modules/projects/guide_mutation_router.py`
  - `backend/app/modules/projects/policy_mutation_router.py`
  - `backend/app/modules/projects/router.py`
  - `backend/app/modules/reviews/decision/service.py`
  - `backend/app/modules/reviews/lifecycle/fence.py`
  - `backend/app/modules/reviews/lifecycle/service.py`
  - `backend/app/modules/tasks/authorized_commands.py`
  - `backend/app/modules/tasks/contributor_reads.py`
  - `backend/app/modules/tasks/router.py`
  - `backend/app/workers/async_runner.py`
  - `backend/app/workers/celery_app.py`
  - `backend/app/workers/finance.py`
  - `backend/app/workers/outbox.py`
  - `backend/app/workers/post_policy.py`
  - `backend/app/workers/project_setup.py`
  - `backend/app/workers/reviews.py`
  - `backend/app/workers/revision_recovery.py`
  - `backend/tests/conftest.py`
  - `backend/tests/finance/test_finance_primitives.py`
  - `backend/tests/finance/test_finance_storage.py`
  - `backend/tests/finance/test_fulfillment_receipt_migration.py`
  - `backend/tests/finance/test_fulfillment_root_migration.py`
  - `backend/tests/finance/test_selected_reward_migration.py`
  - `backend/tests/test_alembic.py`
  - `.commitrail/changes/finance-me-rate-limit-and-bank-cache.md`
- Prohibited changes:
  - No changes to Paystack live-mode credentials or webhook cryptographic verification algorithms.
  - No weakening of authorization, locked lineage, or immutable evidence invariants.

## Acceptance criteria

- Finance admin routes enforce strict system-scope or resource-resolved project-scope `finance_authority` grants and never trust spoofable `?project_id` query parameters.
- Finance, Reviews, and Admin authorization verify both `ActorProfile.status == "active"` and the presented `ActorIdentityLink.status == "active"`.
- Paystack webhook ingestion streams bounded bytes and rejects oversized payloads with `413`; multipart submission intake checks rate limit, `Content-Length`, and active assignment ownership before `request.form()`; ZIP inspection reads bounded 64 KiB chunks; guide upload authorization runs before `media_type`/`byte_count` validation.
- Canonical `RateControlService` rate limits cover all Flow-authenticated routers; baseline HTTP security headers are attached to responses; `/ready` caches successful readiness checks for 2 seconds.
- Normal review acceptances and fulfillment callbacks use shared advisory/row locks while admin phase transitions retain exclusive locks; fulfillment root ordinals use PostgreSQL sequence `compensation_fulfillment_roots_ordinal_seq`; migration `0016_security_and_perf` creates the sequence and 7 composite/partial indexes.
- API DB pool/timeouts are configurable with production defaults; Celery workers reuse a process-scoped event loop and pooled `AsyncEngine`.
- N+1 loops in review chain reads, guide document resolution, bulk task creation, and payout batch release are batched/bounded; contributor earnings summary uses SQL `GROUP BY` aggregation; contributor assignment page subqueries respect the `state` filter.

## Risk and review routing

- Risk class: L1 (API Security, Authorization, Database Migration, Worker Lifecycle)
- Roadmap impact: None — beta/production security and performance hardening of existing shipped v0.1 surfaces without changing capability scope or delivery gates.
- Human review focus: Verify Finance admin project-scope enforcement, active identity-link enforcement, shared vs exclusive lifecycle locking, and forward-only migration `0016_security_and_perf`.

## Evidence

- `ruff check`, `module_boundaries.py validate`, `authorization_boundary.py validate`, `test_structure_boundary.py validate`, `check_commitrail_records.py`, `check_markdown_links.py`, `check_stale_workstream_wording.py`, unit tests (`test_finance_primitives.py`, `test_config.py`), and isolated real-PostgreSQL migration `0001`->`0016` + Finance/Review/Task tests passed.
