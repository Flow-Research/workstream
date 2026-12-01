# WS-REV-001-HR-F — Public Review HTTP Routes, Workers, Go CLI, MCP Tools & Lifecycle Readiness

- Initiative: WS-REV-001
- Disposition: Complete
- Risk class: L1 (public HTTP/CLI/MCP surface, outbox/worker topology, lifecycle readiness)

## Intent

Expose the complete human contribution-review lifecycle across the public FastAPI API, durable Celery workers, Go CLI, and MCP server, and make `JointLifecycleController` readiness source-aware for both `task_post_submit_route` and `human_review` `FinalAcceptance` rows.

## Delivered Scope

- **Backend Public & Operator Routes** (`backend/app/api/routes/reviews.py`, mounted in `backend/app/api/router.py`):
  - `GET /api/v1/reviews/current`
  - `POST /api/v1/reviews/claim`
  - `POST /api/v1/reviews/leases/{lease_id}/release`
  - `POST /api/v1/reviews/queues/{queue_entry_id}/decline-preference`
  - `GET /api/v1/reviews/leases/{lease_id}/context`
  - `GET /api/v1/reviews/leases/{lease_id}/packet/submission` (full 200 and single `Range` 206/416)
  - `GET /api/v1/reviews/leases/{lease_id}/packet/guide-items/{ingest_id}` (full 200 and single `Range` 206/416)
  - `POST /api/v1/reviews/leases/{lease_id}/decision`
  - `GET /api/v1/tasks/{task_id}/review-chain`
  - `GET /api/v1/admin/projects/{project_id}/reviews/queue`
  - `POST /api/v1/admin/reviews/leases/{lease_id}/force-release`
- **Workers & Outbox**:
  - Registered `HumanReviewAdmissionRequested` -> `human_review_admission_handler` in `backend/app/adapters/outbox/__init__.py`.
  - Added `backend/app/workers/reviews.py` (`workstream.reviews.expire_leases_and_preferences`) routed on `workstream.outbox_scan` and scheduled every 60 seconds in `backend/app/workers/celery_app.py`.
  - Extended `TaskSubmissionFeedbackEmailHandler` (`backend/app/modules/tasks/post_submit_routing/feedback_email.py`) to send branded HTML + plaintext email **only** for human `needs_revision` when revisions remain (never on `human_review_rejected` or human cap exhaustion), and updated reviewer welcome email CLI hints in `backend/app/modules/authorization/welcome_email.py`.
- **Lifecycle Readiness**:
  - Updated `JointLifecycleController` (`backend/app/modules/reviews/lifecycle/service.py`) to verify `FinalAcceptance` rows for both `task_post_submit_route` and `human_review` sources.
- **Go CLI (`cli/`)**:
  - Added `workstream review` (`current`, `claim`, `context`, `download-submission`, `download-guide`, `release`, `decline-preference`, `decide`, `chain`) and `workstream operations review` (`queue`, `force-release`) in `cli/internal/api/reviews.go` and `cli/internal/command/review.go`.
  - Added `--finding-responses-file` (`multipart/form-data`) support to `workstream task submit`.
- **MCP Server (`mcp_server/`)**:
  - Added `workstream_review_current`, `workstream_review_claim`, `workstream_review_context`, `workstream_review_release`, `workstream_review_decline_preference`, `workstream_review_decide`, `workstream_review_chain`, and bounded 1 MiB `Range` 206 `workstream_review_packet_read` in `mcp_server/workstream_mcp/tools/reviews.py` and `http_gateway.py`.

## Verification

- Real PostgreSQL Alembic migration & schema fingerprint suite (`backend/tests/test_alembic.py`: 23 passed).
- Real PostgreSQL human-review E2E tests (`backend/tests/reviews/test_human_review_e2e.py`).
- Backend `ruff check app/` and `scripts/module_boundaries.py validate`.
- Go CLI unit tests (`cd cli && go test ./...`).
- MCP server unit tests (`cd mcp_server && pytest --ignore=tests/integration -q`).
