# WS-REV-001-HR-E — Review-rooted TASK revision, cap exhaustion, and finding responses

- Initiative: `WS-REV-001`
- Durable disposition: `Complete`
- Risk: `L1` — Dual-source revision custody (`checker_routing` | `human_review`), cap exhaustion, and finding-response custody on single-request submission intake + upload authorizations.
- Intended merge outcome: `task_revision_preparations`, `task_revision_expirations`, and `task_revision_exhaustions` support the closed `source_kind` XOR union (`checker_routing` | `human_review` + `source_review_id`); `submission_upload_authorizations` and `submission_intake_operations` carry bounded `finding_responses_json` + `finding_responses_sha256`; `POST /api/v1/tasks/{task_id}/submissions` accepts `multipart/form-data` (`finding_responses` JSON + streamed `bundle` ZIP) alongside raw `application/zip`, and `POST /api/v1/tasks/{task_id}/submission-upload-authorizations` accepts optional `finding_responses` JSON for MCP clients; T5 finalization persists immutable `submission_finding_responses` atomically with the successor `Submission`.

## Allowed files

- `.commitrail/initiatives/WS-REV-001/WS-REV-001-HR-E.md`
- `backend/alembic/env.py`
- `backend/alembic/versions/0006_human_revision_and_responses.py`
- `backend/app/modules/tasks/revision/models.py`
- `backend/app/modules/tasks/revision/human_revision.py`
- `backend/app/modules/artifacts/api/submission_upload_authorization.py`
- `backend/app/modules/artifacts/intake/models.py`
- `backend/app/api/submission_intake.py`
- `backend/app/api/routes/artifact_submissions.py`
- `backend/tests/test_alembic.py`, `backend/tests/conftest.py`
