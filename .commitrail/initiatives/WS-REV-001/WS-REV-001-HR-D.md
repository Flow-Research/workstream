# WS-REV-001-HR-D — Canonical review decision writer, reviewer CON/COMP, human acceptance & reject

- Initiative: `WS-REV-001`
- Durable disposition: `Complete`
- Risk: `L1` — Atomic human decision transaction, reviewer and submitter contribution/award completeness, shared FinalAcceptance human source, human reject reclaim, and exact replay.
- Intended merge outcome: `ReviewDecisionService.decide()` atomically commits immutable `Review`, findings/resolutions, `ReviewDecisionRequest`, lease/queue closure, `completed_review` `ContributionRecord` + complete reviewer award set (via `ReviewerContributionParticipant` and widened `CompensationAwardParticipant`), and the decision's consequence (`accept` through shared `FinalAcceptanceParticipant`; `reject` to `human_review_rejected` / `review_rejected` / `Task.ready`; `needs_revision` to revision/exhaustion with branded `SubmissionFeedbackEmailRequested` email only when revisions remain). Reclaim guards permit fresh assignment after `review_rejected`.

## Allowed files

- `.commitrail/initiatives/WS-REV-001/WS-REV-001-HR-D.md`
- `backend/app/modules/compensation/api/awards.py`
- `backend/app/modules/contributions/api/reviewer_participation.py`
- `backend/app/modules/contributions/records/reviewer_participant.py`
- `backend/app/modules/reviews/acceptance/participant.py`
- `backend/app/modules/reviews/decision/service.py`
- `backend/app/modules/tasks/repository.py`
- `backend/tests/reviews/test_human_review_e2e.py`

## Verification

- Real PostgreSQL `pytest` covering admission, claim, context, Range byte streaming, accept (reviewer + submitter CON/COMP), reject + reclaim, needs_revision + branded email, exact replay, and rollback; `ruff check` and `module_boundaries.py validate`.
