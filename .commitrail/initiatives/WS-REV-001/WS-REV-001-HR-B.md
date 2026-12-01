# WS-REV-001-HR-B — Coverage-only evaluation hold and Operator retry extension

- Initiative: `WS-REV-001`
- Durable disposition: `Complete`
- Risk: `L1` — Checker terminal classification, PostgreSQL custody/retry guards, and Operator recovery boundary.
- Intended merge outcome: Completed POST evaluations with `coverage_incomplete` findings and zero genuine failed members classify as `routing_recommendation="not_evaluated"` under **both** `human_review_required=true` and `false`, holding `Task` and `Submission` at `evaluation_pending` without admitting human review, automatic acceptance, or contributor revision. Operator `operations.checker.retry` and discovery accept both `infrastructure_failure` and completed `coverage_incomplete` holds via closed `retry_source_kind`.

## Allowed files

- `.commitrail/initiatives/WS-REV-001/WS-REV-001-HR-B.md`
- `backend/alembic/env.py`
- `backend/alembic/versions/0005_coverage_hold_and_retry.py`
- `backend/app/modules/checkers/execution_results.py`
- `backend/app/modules/checkers/api/execution.py`
- `backend/app/modules/checkers/models.py`
- `backend/app/modules/checkers/checker_retry.py`
- `backend/app/modules/checkers/execution_coordination.py`
- `backend/app/modules/tasks/evaluation_completion_delivery.py`
- Affected tests in `backend/tests/conftest.py`, `backend/tests/test_alembic.py`, `backend/tests/checkers/`, `backend/tests/tasks/`

## Prohibited changes

- Do not rewrite `coverage_incomplete` into `failed` or `infrastructure_failed`.
- Do not allow automatic retries of coverage-only holds; only Operator `operations.checker.retry` may retry them.
- Do not allow retrying ordinary completed `allow_review` or genuine `needs_revision` runs.

## Acceptance criteria

- `classify_result()` and SQL `validate_checker_terminal_custody()` both derive `not_evaluated` for completed coverage-only runs under both `human_review_required=true` and `false`, while genuine failed members still derive `needs_revision`.
- `EvaluationCompletionHandler` ACKs completed `not_evaluated` envelopes without creating TASK routing manifests, REV queues, revision preparations, or acceptance.
- `CheckerRetryService` discovers and retries both `infrastructure_failure` and completed `coverage_incomplete` runs with exact `retry_source_kind` and PostgreSQL `checker_retry_receipt_valid` / `require_checker_failed_supersession_receipt` custody.
- `0005_coverage_hold_and_retry` upgrades from `0004_human_review_foundation` and downgrades cleanly.

## Verification

- Real PostgreSQL `pytest` for `tests/checkers/post_submit/`, `tests/checkers/execution/`, `tests/test_alembic.py`, plus new coverage-hold and coverage-retry proofs.
- `ruff check` and `module_boundaries.py validate`.

## Reviewers

- `security`, `architecture`, `qa`, `test_delta`.

## Human review focus

- Verify Python and SQL terminal route derivation match exactly (`failed > 0 -> needs_revision`, `coverage_incomplete -> not_evaluated`, else `allow_review`).
- Verify `checker_retry_receipt_valid` and `require_checker_failed_supersession_receipt` preserve existing `infrastructure_failure` custody while admitting only exact completed `coverage_incomplete` holds.
