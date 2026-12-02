# WS-REV-001-HR01 — End-to-end human contribution-review lifecycle (HR-A through HR-F)

- Initiative: WS-REV-001
- Durable disposition: Complete
- Intended merge outcome: Deliver the full human contribution-review lifecycle (`HR-A`..`HR-F`) across backend API, Alembic migrations (`0004`..`0006`), Celery workers, Go CLI, and MCP for projects with locked `human_review_required=true`, while preserving `human_review_required=false` automatic acceptance and all authorization, locked-lineage, atomicity, and immutable-evidence guarantees.

## Intent

Complete the locked `human_review_required=true` branch of Workstream's governed work loop: coverage-only `not_evaluated` Operator hold and retry (`HR-B`), durable queue admission, exclusive review leases, and immutable review-packet streaming including T5 sealed-source HTTP `206` Range reads (`HR-C`), atomic `accept` / `needs_revision` / `reject` decisions with shared `FinalAcceptance` and reviewer `completed_review` contributions (`HR-D`), dual-source human-review revision custody and contributor `finding_responses` intake (`HR-E`), and public/Operator HTTP routes, Celery workers, Go CLI commands, MCP tools, and scoped branded email notifications (`HR-F`).

## Bounded change

### Allowed

- Backend migrations `0004_human_review_foundation`, `0005_coverage_hold_and_retry`, `0006_human_revision_responses` and supporting backend modules under `backend/app/`.
- Review-packet streaming under `backend/app/modules/artifacts/review_packet_service.py` and `backend/app/adapters/artifacts/__init__.py`.
- Go CLI review commands under `cli/internal/command/review.go`, `cli/internal/api/`, and `cli/README.md`.
- MCP server review tools and HTTP gateway under `mcp_server/workstream_mcp/` and `mcp_server/tests/`.
- Backend unit, integration, and live HTTP Go CLI + MCP E2E tests under `backend/tests/`.
- Documentation reconciliation in `docs/roadmap_status.md`, `.commitrail/INDEX.md`, `.commitrail/initiatives/WS-REV-001/OVERVIEW.md`, and this record.

### Not allowed

- Weakening or bypassing `human_review_required=false` automatic acceptance, `joint_lifecycle_release_control`, fail-closed project-role authorization, or immutable evidence custody.
- Fabricating a `Review` or reviewer contribution on automatic acceptance.
- Sending email notifications on human `reject` or human revision-cap exhaustion.
- Adding backward-compatibility layers or parallel legacy implementations.

## Acceptance criteria

- [x] Alembic migrations `0004`..`0006` upgrade cleanly from `0001_v01_baseline` and pass `backend/tests/test_alembic.py`.
- [x] Foundation, coverage hold/retry, review policy, and full E2E backend tests pass against isolated PostgreSQL.
- [x] Live HTTP E2E drill (`backend/tests/reviews/test_human_review_http_cli_mcp.py`) exercises all 9 Go CLI review commands and MCP `WorkstreamGateway` (`206` Range packet read, `review_chain`, `review_current`) against real `uvicorn` + PostgreSQL.
- [x] Go CLI (`go test ./...`) and MCP server (`pytest --ignore=tests/integration`) tests pass.
- [x] Repo hygiene (`check_stale_workstream_wording.py`, `check_markdown_links.py`, `check_stale_review_contracts.py`, `check_commitrail_records.py --base-ref origin/main`), `ruff check`, and `module_boundaries.py validate` pass.

## Risk and review routing

- Risk class: L1 (authorization, lifecycle fence, database migrations, review decision & contribution atomicity, artifact streaming, CLI/MCP contract surface)
- Required reviewers: Security, Architecture, QA, Test-Delta
- Human review focus: `backend/app/api/routes/reviews.py`, `backend/app/modules/reviews/`, `backend/app/modules/artifacts/review_packet_service.py`, and Alembic migrations `0004`..`0006`.

## Evidence

| Claim | Command or proof | Result | Remaining uncertainty |
|---|---|---|---|
| Backend review/checker/policy/alembic tests | `run_isolated_tests.py` + `pytest` on `tests/reviews/`, `tests/checkers/test_hr_b_coverage_hold.py`, `tests/projects/review_policy/`, `tests/test_alembic.py` | Passed | Full GitHub Actions CI run on PR. |
| Live HTTP Go CLI + MCP E2E | `pytest -s tests/reviews/test_human_review_http_cli_mcp.py` | Passed (all 9 CLI commands + 3 MCP gateway calls) | Hosted live flow requires admin transition of `joint_lifecycle_release_control` to `live`. |
| Go CLI & MCP suites | `go test ./...` in `cli/`, `pytest --ignore=tests/integration` in `mcp_server/` | Passed (Go CLI + 938 MCP tests) | None. |
| Lint, module boundaries, repo hygiene | `ruff check`, `module_boundaries.py validate`, `check_stale_workstream_wording.py`, `check_markdown_links.py`, `check_stale_review_contracts.py`, `check_commitrail_records.py --base-ref origin/main` | Passed | None. |
