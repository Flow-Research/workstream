# WS-REV-001-HR-C — Durable human-review admission, queue/lease/packet runtime, and ART streaming

- Initiative: `WS-REV-001`
- Durable disposition: `Complete`
- Risk: `L1` — Reviewer queue selection, global single-lease uniqueness, immutable packet binding, authorized artifact streaming with HTTP Range, and non-decision exact replay.
- Intended merge outcome: True-policy passing POST results append `HumanReviewAdmissionRequested` for durable REV admission; `HumanReviewService` implements idempotent admission, concealed `current_work`, locked server-selected `claim` (with preallocated `packet_manifest_id`), `release`, `decline_preference`, Operator `force_release`, `get_context`, and bounded admin queue inspection; `ReviewPacketMembershipService` resolves exact ART packet membership and streams submission ZIP and guide original bytes with single-range HTTP `206`/`416` support.

## Allowed files

- `.commitrail/initiatives/WS-REV-001/WS-REV-001-HR-C.md`
- `backend/app/modules/tasks/api/routing_outcome.py`
- `backend/app/modules/tasks/post_submit_routing/outcome.py`
- `backend/app/modules/artifacts/api/review_packet.py`
- `backend/app/modules/artifacts/review_packet_service.py`
- `backend/app/modules/reviews/schemas.py`
- `backend/app/modules/reviews/service.py`
- `backend/app/modules/reviews/admission_delivery.py`
- `backend/app/adapters/artifacts/` and `backend/app/adapters/reviews/`
- `backend/tests/reviews/test_hr_c_queue_lease_packet.py`

## Prohibited changes

- Do not bypass `ArtifactStore` or expose provider object keys, scratch paths, or reusable signed URLs.
- Do not allow self-review, cross-project lease disclosure, or arbitrary task picking.
- Do not alter false-policy automatic acceptance behavior.

## Acceptance criteria

- `TaskPostSubmitOutcome` appends `HumanReviewAdmissionRequested` when `allow_review` + `human_review_required=True`.
- `HumanReviewService` enforces: one active lease globally per reviewer (`review_lease_conflict`), concealed `none` when active in another project, no self-review, preference window + FIFO ordering, decline without resetting `queued_at`, preallocated `packet_manifest_id`, and exact replay via `review_command_requests`.
- `ReviewPacketMembershipService` resolves complete submission ZIP + ordered guide items and streams exact bytes with single-range HTTP `Range` clamping (`206`) and `416` on invalid ranges.

## Verification

- Real PostgreSQL `pytest` for `tests/reviews/test_hr_c_queue_lease_packet.py`, `ruff check`, and `scripts/module_boundaries.py validate`.

## Reviewers

- `security`, `architecture`, `qa`.

## Human review focus

- Verify lock ordering (`Task -> Assignment -> Submission -> Queue -> Lease`) and global 1-lease uniqueness under concurrency.
- Verify HTTP Range parsing rejects multi-range, suffix-range, and out-of-bounds ranges (`416`) while clamping `end >= total_bytes` to `total_bytes - 1`.
