"""Canonical human review decision writer, exact replay, and review-chain history."""

from __future__ import annotations

import base64
import json
from collections.abc import Awaitable, Callable
from datetime import datetime
from uuid import UUID

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.identifiers import new_record_id
from app.modules.contributions.api.reviewer_participation import (
    ReviewerParticipationPort,
    ReviewerParticipationRequest,
)
from app.modules.outbox.api import OutboxAppendInput, OutboxAppendPort
from app.modules.reviews.api.acceptance import (
    FinalAcceptanceInput,
    FinalAcceptancePort,
    FinalAcceptanceRequest,
)
from app.modules.reviews.api.public import (
    ReviewChainItem,
    ReviewChainPage,
    ReviewDecisionReceipt,
    ReviewDecisionRequestBody,
    ReviewDecisionRevisionSummary,
    ReviewDomainError,
)
from app.modules.reviews.decision.models import (
    FindingResolution,
    Review,
    ReviewDecisionRequest,
    ReviewFinding,
)
from app.modules.reviews.decision.schemas import (
    FindingResolutionInput,
    ReviewFindingInput,
    ReviewSourceInput,
)
from app.modules.reviews.models import ReviewLease, ReviewQueueEntry
from app.modules.reviews.packet.models import ReviewPacketManifest
from app.modules.tasks.api.accepted_effects import TaskAcceptedEffectsRequest
from app.modules.tasks.api.routing_outcome import SUBMISSION_FEEDBACK_EMAIL_EVENT

HumanRevisionHook = Callable[
    [AsyncSession, Review, int, int],
    Awaitable[ReviewDecisionRevisionSummary],
]


def _encode_chain_cursor(
    *,
    project_id: UUID,
    task_id: UUID,
    actor_id: UUID,
    upper_at: datetime,
    last_at: datetime,
    last_id: UUID,
) -> str:
    payload = {
        "v": 1,
        "p": str(project_id),
        "t": str(task_id),
        "a": str(actor_id),
        "u": upper_at.isoformat(),
        "l": [last_at.isoformat(), str(last_id)],
    }
    raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    encoded = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    if len(encoded) > 512:
        raise ValueError("review chain cursor exceeded 512 characters")
    return encoded


def _decode_chain_cursor(
    cursor: str, *, project_id: UUID, task_id: UUID, actor_id: UUID
) -> tuple[datetime, datetime, UUID]:
    if len(cursor) > 512:
        raise ReviewDomainError("review_findings_invalid", "Invalid cursor.", status_code=422)
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        data = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
        if (
            data.get("v") != 1
            or data.get("p") != str(project_id)
            or data.get("t") != str(task_id)
            or data.get("a") != str(actor_id)
        ):
            raise ValueError("cursor scope mismatch")
        upper_at = datetime.fromisoformat(data["u"])
        last_at = datetime.fromisoformat(data["l"][0])
        last_id = UUID(data["l"][1])
        return upper_at, last_at, last_id
    except Exception as exc:
        raise ReviewDomainError(
            "review_findings_invalid", "Invalid review chain cursor.", status_code=422
        ) from exc


class ReviewDecisionService:
    """Atomic caller-transaction writer for accept, needs_revision, and reject Reviews."""

    def __init__(
        self,
        session: AsyncSession,
        *,
        reviewer_contributions: ReviewerParticipationPort,
        acceptance: FinalAcceptancePort,
        outbox: OutboxAppendPort | None = None,
        human_revision_hook: HumanRevisionHook | None = None,
        feedback_email_enabled: bool = False,
    ) -> None:
        self._session = session
        self._reviewer_contributions = reviewer_contributions
        self._acceptance = acceptance
        self._outbox = outbox
        self._human_revision_hook = human_revision_hook
        self._feedback_email_enabled = feedback_email_enabled

    async def _db_now(self) -> datetime:
        now = await self._session.scalar(select(func.clock_timestamp()))
        assert now is not None
        return now

    async def decide(
        self,
        *,
        lease_id: UUID,
        reviewer_profile_id: UUID,
        idempotency_key: UUID,
        payload: ReviewDecisionRequestBody,
        authorization_decision_event_id: UUID,
        expected_lifecycle_generation: int,
    ) -> tuple[ReviewDecisionReceipt, bool]:
        """Commit one immutable human Review + CON/COMP + TASK/FinalAcceptance consequences."""
        lease_meta = await self._session.get(ReviewLease, lease_id)
        if lease_meta is None or lease_meta.reviewer_id != str(reviewer_profile_id):
            raise ReviewDomainError("review_not_found", "Review lease not found.", status_code=404)
        project_id = UUID(lease_meta.project_id)

        # 1. Check completed decision-request exact replay before live eligibility checks.
        existing_req = await self._session.scalar(
            select(ReviewDecisionRequest).where(
                ReviewDecisionRequest.project_id == str(project_id),
                ReviewDecisionRequest.reviewer_id == str(reviewer_profile_id),
                ReviewDecisionRequest.idempotency_key == idempotency_key,
            )
        )

        # Look up submission/task/packet metadata to compute exact request digest.
        packet = await self._session.scalar(
            select(ReviewPacketManifest).where(
                ReviewPacketManifest.review_lease_id == lease_id,
                ReviewPacketManifest.project_id == str(project_id),
            )
        )
        if packet is None:
            raise ReviewDomainError(
                "review_integrity_unavailable",
                "Immutable review packet manifest is unavailable.",
                status_code=503,
            )

        if existing_req is not None:
            stored_review = await self._session.get(Review, existing_req.review_id)
            if stored_review is None:
                raise ReviewDomainError(
                    "review_integrity_unavailable",
                    "Completed decision request is missing its Review record.",
                    status_code=503,
                )
            if str(stored_review.review_lease_id) != str(lease_id):
                raise ReviewDomainError(
                    "idempotency_conflict",
                    "Idempotency-Key was already used for a different review lease.",
                )
            candidate_digest = self._build_request_digest(
                stored_review=stored_review, payload=payload
            )
            if existing_req.request_digest != candidate_digest:
                raise ReviewDomainError(
                    "idempotency_conflict",
                    "Idempotency-Key was already used with a different decision payload.",
                )
            return await self._reconstruct_receipt(stored_review), True

        # 2. Acquire lifecycle fence BEFORE locking Task -> Assignment -> Submission -> Queue -> Lease
        # on accept so lock order matches the shared auto-acceptance fence order.
        from contextlib import AsyncExitStack

        async with AsyncExitStack() as stack:
            prepared_acceptance = (
                await stack.enter_async_context(
                    self._acceptance.prepare(expected_lifecycle_generation)
                )
                if payload.decision == "accept"
                else None
            )
            return await self._decide_locked(
                lease_id=lease_id,
                lease_meta=lease_meta,
                packet=packet,
                project_id=project_id,
                reviewer_profile_id=reviewer_profile_id,
                idempotency_key=idempotency_key,
                payload=payload,
                authorization_decision_event_id=authorization_decision_event_id,
                expected_lifecycle_generation=expected_lifecycle_generation,
                prepared_acceptance=prepared_acceptance,
            )

    async def _decide_locked(
        self,
        *,
        lease_id: UUID,
        lease_meta: ReviewLease,
        packet: ReviewPacketManifest,
        project_id: UUID,
        reviewer_profile_id: UUID,
        idempotency_key: UUID,
        payload: ReviewDecisionRequestBody,
        authorization_decision_event_id: UUID,
        expected_lifecycle_generation: int,
        prepared_acceptance,
    ) -> tuple[ReviewDecisionReceipt, bool]:
        # Canonical lock order: (Lifecycle Fence) -> Task -> Assignment -> Submission -> Queue -> Lease.
        sub_row = (
            await self._session.execute(
                text(
                    """
                    SELECT
                        t.id AS task_id,
                        t.status AS task_status,
                        t.locked_contribution_policy_version_id AS task_contrib_policy_id,
                        s.id AS submission_id,
                        s.version AS submission_version,
                        s.task_assignment_id,
                        s.contributor_id,
                        s.attempt_status,
                        s.locked_guide_version,
                        s.locked_review_policy_id,
                        s.locked_review_policy_generation,
                        s.locked_review_policy_hash,
                        s.locked_revision_policy_id,
                        s.task_size,
                        s.contribution_award_definition_id,
                        s.artifact_content_id,
                        c.sha256 AS artifact_hash,
                        revp.max_revision_rounds,
                        public.submission_revision_round(s.task_assignment_id, s.version) AS source_round
                    FROM public.submissions s
                    JOIN public.workstream_tasks t ON t.id = s.task_id
                    JOIN public.artifact_contents c ON c.id = s.artifact_content_id
                    JOIN public.revision_policies revp ON revp.id = s.locked_revision_policy_id
                    WHERE s.id = :submission_id
                    FOR UPDATE OF t
                    """
                ),
                {"submission_id": lease_meta.submission_id},
            )
        ).mappings().first()
        if sub_row is None:
            raise ReviewDomainError("review_not_found", "Submission not found.", status_code=404)

        await self._session.execute(
            text("SELECT 1 FROM public.task_assignments WHERE id = :id FOR UPDATE"),
            {"id": str(sub_row["task_assignment_id"])},
        )
        await self._session.execute(
            text("SELECT 1 FROM public.submissions WHERE id = :id FOR UPDATE"),
            {"id": str(sub_row["submission_id"])},
        )
        queue = await self._session.scalar(
            select(ReviewQueueEntry)
            .where(ReviewQueueEntry.id == lease_meta.review_queue_entry_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        lease = await self._session.scalar(
            select(ReviewLease)
            .where(ReviewLease.id == lease_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if queue is None or lease is None:
            raise ReviewDomainError("review_not_found", "Review lease not found.", status_code=404)

        # Already decided under another key, or concurrently under this exact Idempotency-Key?
        already_review = await self._session.scalar(
            select(Review).where(Review.submission_id == lease.submission_id)
        )
        if already_review is not None:
            raced_req = await self._session.scalar(
                select(ReviewDecisionRequest).where(
                    ReviewDecisionRequest.project_id == str(project_id),
                    ReviewDecisionRequest.reviewer_id == str(reviewer_profile_id),
                    ReviewDecisionRequest.idempotency_key == idempotency_key,
                )
            )
            if raced_req is not None:
                stored_review = await self._session.get(Review, raced_req.review_id)
                if stored_review is not None and str(stored_review.review_lease_id) == str(lease_id):
                    candidate_digest = self._build_request_digest(
                        stored_review=stored_review, payload=payload
                    )
                    if raced_req.request_digest != candidate_digest:
                        raise ReviewDomainError(
                            "idempotency_conflict",
                            "Idempotency-Key was already used with a different decision payload.",
                        )
                    return await self._reconstruct_receipt(stored_review), True
            raise ReviewDomainError(
                "review_already_decided",
                "This submission already has a committed Review.",
            )

        now = await self._db_now()
        if lease.status != "active":
            raise ReviewDomainError(
                "review_lease_not_active",
                "This review lease is no longer active.",
            )
        if lease.expires_at <= now:
            raise ReviewDomainError(
                "review_lease_expired",
                "This review lease has expired.",
            )
        if sub_row["task_status"] != "review_pending" or sub_row["attempt_status"] != "review_pending":
            raise ReviewDomainError(
                "review_source_changed",
                "Task or submission is no longer review_pending.",
            )
        if str(sub_row["contributor_id"]) == str(reviewer_profile_id):
            raise ReviewDomainError(
                "review_source_changed",
                "Reviewers cannot review their own submission.",
            )

        # 3. Walk supersedes chain to find predecessor_review_id and inherited open blockers.
        predecessor_review_id, inherited_blockers = await self._resolve_predecessor_chain(
            submission_id=UUID(str(sub_row["submission_id"]))
        )
        res_finding_ids = {r.finding_id for r in payload.resolutions}
        if res_finding_ids != inherited_blockers:
            raise ReviewDomainError(
                "review_findings_invalid",
                "Resolutions must cover the exact set of inherited open blocking findings.",
                status_code=422,
            )
        new_blocking = sum(1 for f in payload.findings if f.finding_kind == "blocking")
        unresolved_inherited = sum(1 for r in payload.resolutions if r.result == "unresolved")
        open_blockers = new_blocking + unresolved_inherited
        if open_blockers > 100:
            raise ReviewDomainError(
                "review_findings_invalid",
                "Resulting open blocking findings cannot exceed 100.",
                status_code=422,
            )
        if payload.decision == "accept" and open_blockers > 0:
            raise ReviewDomainError(
                "review_findings_invalid",
                "Accept decision cannot have new or unresolved blocking findings.",
                status_code=422,
            )
        if payload.decision == "needs_revision" and open_blockers == 0:
            raise ReviewDomainError(
                "review_findings_invalid",
                "needs_revision requires at least one new or unresolved blocking finding.",
                status_code=422,
            )

        # 4. Build ReviewSourceInput with server-allocated UUIDv7 IDs and digests.
        review_id = new_record_id()
        finding_inputs = tuple(
            ReviewFindingInput(
                id=new_record_id(),
                finding_kind=f.finding_kind,
                area=f.area,
                issue=f.issue,
                required_fix=f.required_fix,
            )
            for f in payload.findings
        )
        resolution_inputs = tuple(
            FindingResolutionInput(
                id=new_record_id(),
                finding_id=r.finding_id,
                result=r.result,
                rationale=r.rationale,
            )
            for r in payload.resolutions
        )
        source_input = ReviewSourceInput(
            id=review_id,
            project_id=project_id,
            task_id=UUID(str(sub_row["task_id"])),
            task_assignment_id=UUID(str(sub_row["task_assignment_id"])),
            submission_id=UUID(str(sub_row["submission_id"])),
            submission_version=int(sub_row["submission_version"]),
            review_queue_entry_id=queue.id,
            review_lease_id=lease.id,
            packet_manifest_id=packet.id,
            packet_manifest_digest=packet.packet_manifest_digest,
            artifact_hash=str(sub_row["artifact_hash"]),
            reviewer_id=reviewer_profile_id,
            reviewer_contribution_policy_version_id=lease.reviewer_contribution_policy_version_id,
            locked_guide_version=str(sub_row["locked_guide_version"]),
            locked_review_policy_id=UUID(str(sub_row["locked_review_policy_id"])),
            locked_review_policy_generation=int(sub_row["locked_review_policy_generation"]),
            locked_review_policy_hash=str(sub_row["locked_review_policy_hash"]),
            predecessor_review_id=predecessor_review_id,
            decision=payload.decision,
            summary=payload.summary,
            findings=finding_inputs,
            resolutions=resolution_inputs,
        )

        # 5. Stage immutable Review, findings, resolutions, and ReviewDecisionRequest
        #    while lease/queue are still active (guard_review_source_creation), then close them.
        review_row = Review(
            id=source_input.id,
            project_id=str(source_input.project_id),
            task_id=str(source_input.task_id),
            task_assignment_id=str(source_input.task_assignment_id),
            submission_id=str(source_input.submission_id),
            review_queue_entry_id=source_input.review_queue_entry_id,
            review_lease_id=source_input.review_lease_id,
            packet_manifest_id=source_input.packet_manifest_id,
            reviewer_id=str(source_input.reviewer_id),
            reviewer_contribution_policy_version_id=source_input.reviewer_contribution_policy_version_id,
            locked_review_policy_id=str(source_input.locked_review_policy_id),
            submission_version=source_input.submission_version,
            packet_manifest_digest=source_input.packet_manifest_digest,
            artifact_hash=source_input.artifact_hash,
            locked_guide_version=source_input.locked_guide_version,
            locked_review_policy_generation=source_input.locked_review_policy_generation,
            locked_review_policy_hash=source_input.locked_review_policy_hash,
            predecessor_review_id=source_input.predecessor_review_id,
            decision=source_input.decision,
            summary=source_input.summary,
            finding_count=len(finding_inputs),
            blocking_finding_count=new_blocking,
            resolution_count=len(resolution_inputs),
            aggregate_digest=source_input.aggregate_digest,
        )
        self._session.add(review_row)
        await self._session.flush()

        for order, f in enumerate(finding_inputs):
            self._session.add(
                ReviewFinding(
                    id=f.id,
                    review_id=review_row.id,
                    item_order=order,
                    finding_kind=f.finding_kind,
                    area=f.area,
                    issue=f.issue,
                    required_fix=f.required_fix,
                )
            )
        for order, r in enumerate(resolution_inputs):
            self._session.add(
                FindingResolution(
                    id=r.id,
                    review_id=review_row.id,
                    finding_id=r.finding_id,
                    item_order=order,
                    result=r.result,
                    rationale=r.rationale,
                )
            )
        self._session.add(
            ReviewDecisionRequest(
                id=new_record_id(),
                operation_id=new_record_id(),
                project_id=str(project_id),
                reviewer_id=str(reviewer_profile_id),
                idempotency_key=idempotency_key,
                review_id=review_row.id,
                request_digest=source_input.request_digest,
                authorization_decision_event_id=str(authorization_decision_event_id),
            )
        )
        # Consume lease and close queue.
        lease.status = "consumed"
        lease.close_reason = "review_recorded"
        lease.closed_at = review_row.completed_at
        queue.queue_state = "closed"
        queue.closed_reason = "review_recorded"
        queue.closed_at = review_row.completed_at
        queue.active_lease_id = None
        await self._session.flush()

        # 6. Mandatory CON/COMP reviewer participation (completed_review + exact awards).
        reviewer_con = await self._reviewer_contributions.participate_reviewer(
            ReviewerParticipationRequest(
                project_id=project_id,
                task_id=source_input.task_id,
                submission_id=source_input.submission_id,
                review_id=review_row.id,
                review_lease_id=lease.id,
                reviewer_id=reviewer_profile_id,
                contribution_policy_version_id=lease.reviewer_contribution_policy_version_id,
                artifact_hash=source_input.artifact_hash,
                locked_guide_version=source_input.locked_guide_version,
                locked_review_policy_id=source_input.locked_review_policy_id,
                locked_review_policy_generation=source_input.locked_review_policy_generation,
                locked_review_policy_hash=source_input.locked_review_policy_hash,
                correlation_id=review_row.id,
            )
        )

        # 7. Decision-specific branch consequences.
        final_acceptance_id: UUID | None = None
        submitter_contribution_id: UUID | None = None
        submitter_award_ids: tuple[UUID, ...] = ()
        revision_summary: ReviewDecisionRevisionSummary | None = None

        if payload.decision == "accept":
            assert prepared_acceptance is not None
            acceptance_id = new_record_id()
            acc_result = await prepared_acceptance.participate(
                FinalAcceptanceRequest(
                    acceptance=FinalAcceptanceInput(
                        id=acceptance_id,
                        project_id=project_id,
                        task_id=source_input.task_id,
                        submission_id=source_input.submission_id,
                        accepted_submitter_id=UUID(str(sub_row["contributor_id"])),
                        recorded_by=reviewer_profile_id,
                        policy_context_ref=source_input.locked_review_policy_id,
                        acceptance_source="human_review",
                        source_review_id=review_row.id,
                        source_routing_manifest_id=None,
                        source_authorization_decision_id=authorization_decision_event_id,
                    ),
                    task_effects=TaskAcceptedEffectsRequest(
                        project_id=project_id,
                        task_id=source_input.task_id,
                        assignment_id=source_input.task_assignment_id,
                        submission_id=source_input.submission_id,
                        submission_version=source_input.submission_version,
                        contributor_id=UUID(str(sub_row["contributor_id"])),
                        expected_task_status="review_pending",
                        contribution_policy_version_id=UUID(
                            str(sub_row["task_contrib_policy_id"])
                        ),
                        task_size=str(sub_row["task_size"]),
                        contribution_award_definition_id=(
                            UUID(str(sub_row["contribution_award_definition_id"]))
                            if sub_row["contribution_award_definition_id"] is not None
                            else None
                        ),
                        content_id=UUID(str(sub_row["artifact_content_id"])),
                        content_sha256=source_input.artifact_hash,
                        final_acceptance_id=acceptance_id,
                    ),
                    correlation_id=review_row.id,
                    expected_generation=expected_lifecycle_generation,
                )
            )
            final_acceptance_id = acc_result.acceptance.id
            submitter_contribution_id = acc_result.participation.contribution.id
            submitter_award_ids = tuple(
                a.id
                for a in sorted(
                    acc_result.participation.awards,
                    key=lambda x: (x.instrument_type, str(x.id)),
                )
            )
            submission_outcome = "accepted"
            submission_reason = None
            assignment_status = "completed"
            task_status = "accepted"

        elif payload.decision == "reject":
            await self._session.execute(
                text(
                    "UPDATE public.submissions "
                    "SET attempt_status = 'rejected', status_reason = 'human_review_rejected' "
                    "WHERE id = :id"
                ),
                {"id": str(source_input.submission_id)},
            )
            await self._session.execute(
                text(
                    "UPDATE public.task_assignments "
                    "SET status = 'review_rejected', released_at = :at WHERE id = :id"
                ),
                {"at": review_row.completed_at, "id": str(source_input.task_assignment_id)},
            )
            await self._session.execute(
                text(
                    "UPDATE public.workstream_tasks "
                    "SET status = 'ready', assigned_to = NULL WHERE id = :id"
                ),
                {"id": str(source_input.task_id)},
            )
            submission_outcome = "rejected"
            submission_reason = "human_review_rejected"
            assignment_status = "review_rejected"
            task_status = "ready"

        else:  # needs_revision
            source_round = int(sub_row["source_round"])
            max_rounds = int(sub_row["max_revision_rounds"])
            if self._human_revision_hook is not None:
                hook_res = await self._human_revision_hook(
                    self._session, review_row, source_round, max_rounds
                )
                revision_summary = ReviewDecisionRevisionSummary(
                    disposition=hook_res.disposition,
                    source_review_id=hook_res.source_review_id,
                    preparation_id=hook_res.preparation_id,
                    preparation_sha256=hook_res.preparation_sha256,
                    exhaustion_id=hook_res.exhaustion_id,
                    next_revision_round=hook_res.next_revision_round,
                )
                if revision_summary.disposition == "exhausted":
                    submission_outcome = "rejected"
                    submission_reason = "revision_limit_reached"
                    assignment_status = "revision_exhausted"
                    task_status = "ready"
                else:
                    submission_outcome = "needs_revision"
                    submission_reason = None
                    assignment_status = "active"
                    task_status = "needs_revision"
            else:
                await self._session.execute(
                    text(
                        "UPDATE public.submissions SET attempt_status = 'needs_revision' WHERE id = :id"
                    ),
                    {"id": str(source_input.submission_id)},
                )
                await self._session.execute(
                    text(
                        "UPDATE public.workstream_tasks SET status = 'needs_revision' WHERE id = :id"
                    ),
                    {"id": str(source_input.task_id)},
                )
                submission_outcome = "needs_revision"
                submission_reason = None
                assignment_status = "active"
                task_status = "needs_revision"

            # Emit branded email notification ONLY on human needs_revision (when revisions remain).
            # No email on human_review_rejected or human cap exhaustion.
            if (
                submission_outcome == "needs_revision"
                and self._feedback_email_enabled
                and self._outbox is not None
            ):
                await self._outbox.append(
                    OutboxAppendInput(
                        event_type=SUBMISSION_FEEDBACK_EMAIL_EVENT,
                        event_version=1,
                        aggregate_type="submission",
                        aggregate_id=source_input.submission_id,
                        project_id=project_id,
                        correlation_id=str(review_row.id),
                        idempotency_key=f"human-review-needs-revision-email:{review_row.id}",
                        payload={
                            "project_id": str(project_id),
                            "task_id": str(source_input.task_id),
                            "assignment_id": str(source_input.task_assignment_id),
                            "submission_id": str(source_input.submission_id),
                            "submission_version": source_input.submission_version,
                            "review_id": str(review_row.id),
                            "outcome": "needs_revision",
                            "source": "human_review",
                        },
                    )
                )

        await self._session.flush()
        return (
            ReviewDecisionReceipt(
                review_id=review_row.id,
                decision=payload.decision,
                submission_id=source_input.submission_id,
                submission_version=source_input.submission_version,
                lease_id=lease.id,
                completed_at=review_row.completed_at,
                reviewer_contribution_id=reviewer_con.contribution_record_id,
                reviewer_award_ids=reviewer_con.award_ids,
                final_acceptance_id=final_acceptance_id,
                submitter_contribution_id=submitter_contribution_id,
                submitter_award_ids=submitter_award_ids,
                submission_outcome=submission_outcome,
                submission_reason=submission_reason,
                assignment_status=assignment_status,
                task_status=task_status,
                revision=revision_summary,
            ),
            False,
        )

    async def _resolve_predecessor_chain(
        self, *, submission_id: UUID
    ) -> tuple[UUID | None, set[UUID]]:
        """Walk supersedes_submission_id to find nearest prior Review and its open blockers."""
        row = (
            await self._session.execute(
                text(
                    """
                    WITH RECURSIVE chain(sub_id, depth) AS (
                        SELECT s.supersedes_submission_id, 1
                        FROM public.submissions s
                        WHERE s.id = :submission_id
                          AND s.supersedes_submission_id IS NOT NULL
                        UNION ALL
                        SELECT s.supersedes_submission_id, c.depth + 1
                        FROM chain c
                        JOIN public.submissions s ON s.id = c.sub_id
                        WHERE s.supersedes_submission_id IS NOT NULL
                    )
                    SELECT r.id AS review_id
                    FROM chain c
                    JOIN public.reviews r ON r.submission_id = c.sub_id
                    ORDER BY c.depth ASC
                    LIMIT 1
                    """
                ),
                {"submission_id": str(submission_id)},
            )
        ).mappings().first()
        if row is None:
            return None, set()
        predecessor_id = UUID(str(row["review_id"]))
        open_rows = (
            await self._session.execute(
                text(
                    """
                    SELECT id FROM public.review_findings
                    WHERE review_id = :rid AND finding_kind = 'blocking'
                    UNION
                    SELECT finding_id FROM public.finding_resolutions
                    WHERE review_id = :rid AND result = 'unresolved'
                    """
                ),
                {"rid": predecessor_id},
            )
        ).scalars().all()
        return predecessor_id, {UUID(str(fid)) for fid in open_rows}

    @staticmethod
    def _build_request_digest(
        *, stored_review: Review, payload: ReviewDecisionRequestBody
    ) -> str:
        """Compute canonical request_digest matching ReviewSourceInput.request_digest."""
        source = ReviewSourceInput(
            id=stored_review.id,
            project_id=UUID(stored_review.project_id),
            task_id=UUID(stored_review.task_id),
            task_assignment_id=UUID(stored_review.task_assignment_id),
            submission_id=UUID(stored_review.submission_id),
            submission_version=stored_review.submission_version,
            review_queue_entry_id=stored_review.review_queue_entry_id,
            review_lease_id=stored_review.review_lease_id,
            packet_manifest_id=stored_review.packet_manifest_id,
            packet_manifest_digest=stored_review.packet_manifest_digest,
            artifact_hash=stored_review.artifact_hash,
            reviewer_id=UUID(stored_review.reviewer_id),
            reviewer_contribution_policy_version_id=stored_review.reviewer_contribution_policy_version_id,
            locked_guide_version=stored_review.locked_guide_version,
            locked_review_policy_id=UUID(stored_review.locked_review_policy_id),
            locked_review_policy_generation=stored_review.locked_review_policy_generation,
            locked_review_policy_hash=stored_review.locked_review_policy_hash,
            predecessor_review_id=stored_review.predecessor_review_id,
            decision=payload.decision,
            summary=payload.summary,
            findings=tuple(
                ReviewFindingInput(
                    id=new_record_id(),
                    finding_kind=f.finding_kind,
                    area=f.area,
                    issue=f.issue,
                    required_fix=f.required_fix,
                )
                for f in payload.findings
            ),
            resolutions=tuple(
                FindingResolutionInput(
                    id=new_record_id(),
                    finding_id=r.finding_id,
                    result=r.result,
                    rationale=r.rationale,
                )
                for r in payload.resolutions
            ),
        )
        return source.request_digest

    async def _reconstruct_receipt(self, review: Review) -> ReviewDecisionReceipt:
        """Deterministically reconstruct ReviewDecisionReceipt from immutable consequence rows."""
        rev_con_id = await self._session.scalar(
            text("SELECT id FROM public.contribution_records WHERE source_review_id = :rid"),
            {"rid": review.id},
        )
        if rev_con_id is None:
            raise ReviewDomainError(
                "review_integrity_unavailable",
                "Completed Review is missing its reviewer ContributionRecord.",
                status_code=503,
            )
        rev_awards = (
            await self._session.execute(
                text(
                    "SELECT id FROM public.compensation_awards "
                    "WHERE contribution_record_id = :cid "
                    "ORDER BY instrument_type ASC, id ASC"
                ),
                {"cid": rev_con_id},
            )
        ).scalars().all()

        final_acceptance_id: UUID | None = None
        submitter_contribution_id: UUID | None = None
        submitter_award_ids: tuple[UUID, ...] = ()
        revision_summary: ReviewDecisionRevisionSummary | None = None

        if review.decision == "accept":
            acc_id = await self._session.scalar(
                text("SELECT id FROM public.final_acceptances WHERE source_review_id = :rid"),
                {"rid": review.id},
            )
            if acc_id is None:
                raise ReviewDomainError(
                    "review_integrity_unavailable",
                    "Accept Review is missing its FinalAcceptance.",
                    status_code=503,
                )
            final_acceptance_id = UUID(str(acc_id))
            sub_con_id = await self._session.scalar(
                text(
                    "SELECT id FROM public.contribution_records "
                    "WHERE source_final_acceptance_id = :aid"
                ),
                {"aid": final_acceptance_id},
            )
            if sub_con_id is None:
                raise ReviewDomainError(
                    "review_integrity_unavailable",
                    "FinalAcceptance is missing its submitter ContributionRecord.",
                    status_code=503,
                )
            submitter_contribution_id = UUID(str(sub_con_id))
            sub_awards = (
                await self._session.execute(
                    text(
                        "SELECT id FROM public.compensation_awards "
                        "WHERE contribution_record_id = :cid "
                        "ORDER BY instrument_type ASC, id ASC"
                    ),
                    {"cid": submitter_contribution_id},
                )
            ).scalars().all()
            submitter_award_ids = tuple(UUID(str(a)) for a in sub_awards)
            submission_outcome = "accepted"
            submission_reason = None
            assignment_status = "completed"
            task_status = "accepted"
        elif review.decision == "reject":
            submission_outcome = "rejected"
            submission_reason = "human_review_rejected"
            assignment_status = "review_rejected"
            task_status = "ready"
        else:
            # Check for Review-rooted exhaustion vs initial preparation.
            exhaustion = (
                await self._session.execute(
                    text(
                        "SELECT id FROM public.task_revision_exhaustions "
                        "WHERE source_submission_id = :sid LIMIT 1"
                    ),
                    {"sid": review.submission_id},
                )
            ).mappings().first()
            if exhaustion is not None:
                submission_outcome = "rejected"
                submission_reason = "revision_limit_reached"
                assignment_status = "revision_exhausted"
                task_status = "ready"
                revision_summary = ReviewDecisionRevisionSummary(
                    disposition="exhausted",
                    source_review_id=review.id,
                    preparation_id=None,
                    preparation_sha256=None,
                    exhaustion_id=UUID(str(exhaustion["id"])),
                    next_revision_round=None,
                )
            else:
                prep = (
                    await self._session.execute(
                        text(
                            "SELECT id, preparation_sha256, outcome, next_revision_round "
                            "FROM public.task_revision_preparations "
                            "WHERE submission_id = :sid AND sequence = 1 LIMIT 1"
                        ),
                        {"sid": review.submission_id},
                    )
                ).mappings().first()
                submission_outcome = "needs_revision"
                submission_reason = None
                assignment_status = "active"
                task_status = "needs_revision"
                if prep is not None:
                    revision_summary = ReviewDecisionRevisionSummary(
                        disposition="context_blocked" if prep["outcome"] == "blocked" else "ready",
                        source_review_id=review.id,
                        preparation_id=UUID(str(prep["id"])),
                        preparation_sha256=str(prep["preparation_sha256"]),
                        exhaustion_id=None,
                        next_revision_round=int(prep["next_revision_round"]),
                    )

        return ReviewDecisionReceipt(
            review_id=review.id,
            decision=review.decision,
            submission_id=UUID(review.submission_id),
            submission_version=review.submission_version,
            lease_id=review.review_lease_id,
            completed_at=review.completed_at,
            reviewer_contribution_id=UUID(str(rev_con_id)),
            reviewer_award_ids=tuple(UUID(str(a)) for a in rev_awards),
            final_acceptance_id=final_acceptance_id,
            submitter_contribution_id=submitter_contribution_id,
            submitter_award_ids=submitter_award_ids,
            submission_outcome=submission_outcome,
            submission_reason=submission_reason,
            assignment_status=assignment_status,
            task_status=task_status,
            revision=revision_summary,
        )

    async def get_review_chain(
        self,
        *,
        task_id: UUID,
        project_id: UUID,
        caller_profile_id: UUID,
        limit: int = 20,
        cursor: str | None = None,
        assignment_filter: set[UUID] | None = None,
    ) -> ReviewChainPage:
        """Return bounded keyset-paginated ReviewChainPage for an authorized task."""
        now = await self._db_now()
        if cursor is not None:
            upper_at, last_at, last_id = _decode_chain_cursor(
                cursor, project_id=project_id, task_id=task_id, actor_id=caller_profile_id
            )
        else:
            upper_at, last_at, last_id = now, None, None

        stmt = select(Review).where(
            Review.project_id == str(project_id),
            Review.task_id == str(task_id),
            Review.completed_at <= upper_at,
        )
        if assignment_filter is not None:
            stmt = stmt.where(
                Review.task_assignment_id.in_([str(aid) for aid in assignment_filter])
            )
        if last_at is not None and last_id is not None:
            stmt = stmt.where(
                (Review.completed_at > last_at)
                | ((Review.completed_at == last_at) & (Review.id > last_id))
            )
        rows = (
            await self._session.scalars(
                stmt.order_by(Review.completed_at.asc(), Review.id.asc()).limit(limit + 1)
            )
        ).all()

        page_rows = rows[:limit]
        findings_by_review: dict[UUID, list[ReviewFinding]] = {}
        resolutions_by_review: dict[UUID, list[FindingResolution]] = {}
        responses_by_submission: dict[str, list[dict]] = {}
        if page_rows:
            review_ids = [rev.id for rev in page_rows]
            submission_ids = list({rev.submission_id for rev in page_rows})
            all_findings = (
                await self._session.scalars(
                    select(ReviewFinding)
                    .where(ReviewFinding.review_id.in_(review_ids))
                    .order_by(ReviewFinding.review_id.asc(), ReviewFinding.item_order.asc())
                )
            ).all()
            for f in all_findings:
                findings_by_review.setdefault(f.review_id, []).append(f)

            all_resolutions = (
                await self._session.scalars(
                    select(FindingResolution)
                    .where(FindingResolution.review_id.in_(review_ids))
                    .order_by(FindingResolution.review_id.asc(), FindingResolution.item_order.asc())
                )
            ).all()
            for r in all_resolutions:
                resolutions_by_review.setdefault(r.review_id, []).append(r)

            all_responses = (
                await self._session.execute(
                    text(
                        "SELECT id, submission_id, finding_id, item_order, response_text, created_at "
                        "FROM public.submission_finding_responses "
                        "WHERE submission_id = ANY(:sids) "
                        "ORDER BY submission_id ASC, item_order ASC"
                    ),
                    {"sids": submission_ids},
                )
            ).mappings().all()
            for resp in all_responses:
                responses_by_submission.setdefault(str(resp["submission_id"]), []).append(resp)

        items: list[ReviewChainItem] = []
        for rev in page_rows:
            f_rows = findings_by_review.get(rev.id, ())
            r_rows = resolutions_by_review.get(rev.id, ())
            resp_rows = responses_by_submission.get(str(rev.submission_id), ())
            items.append(
                ReviewChainItem(
                    review_id=rev.id,
                    submission_id=UUID(rev.submission_id),
                    submission_version=rev.submission_version,
                    assignment_id=UUID(rev.task_assignment_id),
                    reviewer_id=UUID(rev.reviewer_id),
                    decision=rev.decision,
                    summary=rev.summary,
                    completed_at=rev.completed_at,
                    findings=tuple(
                        {
                            "finding_id": str(f.id),
                            "item_order": f.item_order,
                            "finding_kind": f.finding_kind,
                            "area": f.area,
                            "issue": f.issue,
                            "required_fix": f.required_fix,
                        }
                        for f in f_rows
                    ),
                    resolutions=tuple(
                        {
                            "resolution_id": str(r.id),
                            "finding_id": str(r.finding_id),
                            "item_order": r.item_order,
                            "result": r.result,
                            "rationale": r.rationale,
                        }
                        for r in r_rows
                    ),
                    responses=tuple(
                        {
                            "response_id": str(resp["id"]),
                            "finding_id": str(resp["finding_id"]),
                            "item_order": resp["item_order"],
                            "response": resp["response_text"],
                            "created_at": resp["created_at"].isoformat(),
                        }
                        for resp in resp_rows
                    ),
                )
            )
        next_cursor = None
        if len(rows) > limit and page_rows:
            last = page_rows[-1]
            next_cursor = _encode_chain_cursor(
                project_id=project_id,
                task_id=task_id,
                actor_id=caller_profile_id,
                upper_at=upper_at,
                last_at=last.completed_at,
                last_id=last.id,
            )
        return ReviewChainPage(items=tuple(items), next_cursor=next_cursor)
