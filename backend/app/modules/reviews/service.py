"""Core human-review queue admission, selection, lease, packet, and context service."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import case, func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.hashing import canonical_json_hash
from app.core.identifiers import new_record_id
from app.modules.artifacts.api.review_packet import (
    ReviewPacketMembershipPort,
    ReviewPacketMembershipRequest,
    ReviewPacketMembershipUnavailable,
)
from app.modules.reviews.api.public import (
    AdminReviewQueueItem,
    AdminReviewQueuePage,
    CurrentReviewWork,
    CurrentReviewWorkActiveLease,
    CurrentReviewWorkNone,
    CurrentReviewWorkOffer,
    LeaseReleaseReceipt,
    PreferenceReceipt,
    ReviewContext,
    ReviewDomainError,
    ReviewLeaseReceipt,
    ReviewLeaseSummary,
    ReviewOffer,
)
from app.modules.reviews.models import (
    ReviewCommandRequest,
    ReviewLease,
    ReviewQueueEntry,
)
from app.modules.reviews.packet.models import ReviewPacketGuideItem, ReviewPacketManifest
from app.modules.reviews.packet.repository import ReviewPacketRepository
from app.modules.reviews.repository import ReviewQueueRepository
from app.modules.reviews.schemas import (
    ReviewAdmissionReservationInput,
    ReviewLeaseInput,
    ReviewQueueEntryInput,
    ReviewRoutingMode,
    ReviewRoutingReason,
)


@dataclass(frozen=True, slots=True)
class AuthorizedPacketTarget:
    """Verified active-lease packet member target for ART byte streaming."""

    project_id: UUID
    packet_manifest_id: UUID
    binding_id: UUID
    logical_role: str
    media_type: str
    filename: str


class HumanReviewService:
    """Caller-transaction service for human review admission, selection, leases, and context."""

    def __init__(
        self,
        session: AsyncSession,
        *,
        packet_membership: ReviewPacketMembershipPort | None = None,
    ) -> None:
        self._session = session
        self._queue_repo = ReviewQueueRepository(session)
        self._packet_repo = ReviewPacketRepository(session)
        self._packet_membership = packet_membership

    async def _db_now(self) -> datetime:
        now = await self._session.scalar(select(func.clock_timestamp()))
        assert now is not None
        return now

    async def admit_from_routing_manifest(self, routing_manifest_id: UUID) -> UUID | None:
        """Idempotently admit one true-policy allow_review submission into the review queue."""
        row = (
            await self._session.execute(
                text(
                    """
                    SELECT
                        m.id AS manifest_id,
                        m.project_id,
                        m.task_id,
                        m.assignment_id,
                        m.submission_id,
                        m.submission_version,
                        m.checker_run_id,
                        m.contributor_id,
                        m.routing_recommendation,
                        m.human_review_required,
                        t.status AS task_status,
                        s.attempt_status,
                        rp.review_preference_window_seconds
                    FROM public.task_post_submit_routing_manifests m
                    JOIN public.workstream_tasks t ON t.id = m.task_id
                    JOIN public.submissions s ON s.id = m.submission_id
                    JOIN public.review_policies rp ON rp.id = s.locked_review_policy_id
                    WHERE m.id = :manifest_id
                    FOR UPDATE OF t
                    """
                ),
                {"manifest_id": str(routing_manifest_id)},
            )
        ).mappings().first()
        if row is None:
            return None
        if (
            row["routing_recommendation"] != "allow_review"
            or not row["human_review_required"]
            or row["task_status"] != "review_pending"
            or row["attempt_status"] != "review_pending"
        ):
            return None

        # Already decided or accepted? No new queue entry.
        existing_terminal = await self._session.scalar(
            text(
                "SELECT 1 FROM public.reviews WHERE submission_id = :sid "
                "UNION ALL SELECT 1 FROM public.final_acceptances WHERE submission_id = :sid "
                "LIMIT 1"
            ),
            {"sid": str(row["submission_id"])},
        )
        if existing_terminal is not None:
            return None

        existing_queue = await self._session.scalar(
            select(ReviewQueueEntry).where(
                ReviewQueueEntry.submission_id == str(row["submission_id"])
            )
        )
        if existing_queue is not None:
            return existing_queue.id

        # Check for preferred reviewer: nearest prior needs_revision Review in this assignment
        # whose reviewer still holds an active project reviewer grant (and is not the contributor).
        preferred_reviewer_id = await self._session.scalar(
            text(
                """
                SELECT r.reviewer_id
                FROM public.reviews r
                JOIN public.project_role_grants g
                  ON g.project_id = r.project_id
                 AND g.actor_profile_id = r.reviewer_id
                 AND g.role = 'reviewer'
                 AND g.status = 'active'
                JOIN public.actor_profiles p
                  ON p.id = r.reviewer_id
                 AND p.status = 'active'
                 AND p.actor_kind = 'human'
                WHERE r.task_assignment_id = :assignment_id
                  AND r.project_id = :project_id
                  AND r.decision = 'needs_revision'
                  AND r.reviewer_id <> :contributor_id
                ORDER BY r.completed_at DESC, r.id DESC
                LIMIT 1
                """
            ),
            {
                "assignment_id": str(row["assignment_id"]),
                "project_id": str(row["project_id"]),
                "contributor_id": str(row["contributor_id"]),
            },
        )
        now = await self._db_now()
        if preferred_reviewer_id is not None:
            routing_mode = ReviewRoutingMode.PREFERRED
            routing_reason = ReviewRoutingReason.REVISION_RETURN
            preference_expires_at = now + timedelta(
                seconds=int(row["review_preference_window_seconds"])
            )
            preferred_str = str(preferred_reviewer_id)
        else:
            routing_mode = ReviewRoutingMode.OPEN
            routing_reason = ReviewRoutingReason.FIRST_SUBMISSION
            preference_expires_at = None
            preferred_str = None

        request_digest = canonical_json_hash(
            {
                "domain": "workstream.review_admission.v1",
                "routing_manifest_id": str(routing_manifest_id),
                "submission_id": str(row["submission_id"]),
                "checker_run_id": str(row["checker_run_id"]),
            }
        )
        reservation = await self._queue_repo.reserve_admission(
            ReviewAdmissionReservationInput(
                id=new_record_id(),
                idempotency_key=routing_manifest_id,
                operation_id=new_record_id(),
                request_digest=request_digest,
                project_id=str(row["project_id"]),
                task_id=str(row["task_id"]),
                submission_id=str(row["submission_id"]),
                submission_version=int(row["submission_version"]),
                admitting_checker_run_id=str(row["checker_run_id"]),
            )
        )
        if (
            reservation.record.status == "committed"
            and reservation.record.review_queue_entry_id is not None
        ):
            return reservation.record.review_queue_entry_id

        queue_id = new_record_id()
        await self._queue_repo.add_queue_entry(
            ReviewQueueEntryInput(
                id=queue_id,
                project_id=str(row["project_id"]),
                task_id=str(row["task_id"]),
                submission_id=str(row["submission_id"]),
                submission_version=int(row["submission_version"]),
                admitting_checker_run_id=str(row["checker_run_id"]),
                routing_mode=routing_mode,
                routing_reason=routing_reason,
                preferred_reviewer_id=preferred_str,
                preference_expires_at=preference_expires_at,
            )
        )
        await self._queue_repo.commit_admission(
            reservation_id=reservation.record.id, queue_entry_id=queue_id
        )
        return queue_id

    async def current_work(
        self, *, project_id: UUID, reviewer_profile_id: UUID
    ) -> CurrentReviewWork:
        """Return active_lease, one server-selected offer, or none (concealing other projects)."""
        now = await self._db_now()
        active_lease = await self._session.scalar(
            select(ReviewLease).where(
                ReviewLease.reviewer_id == str(reviewer_profile_id),
                ReviewLease.status == "active",
                ReviewLease.expires_at > now,
            )
        )
        if active_lease is not None:
            if active_lease.project_id != str(project_id):
                # Conceal foreign-project active lease without disclosing details.
                return CurrentReviewWorkNone()
            packet = await self._session.scalar(
                select(ReviewPacketManifest).where(
                    ReviewPacketManifest.review_lease_id == active_lease.id
                )
            )
            if packet is None:
                return CurrentReviewWorkNone()
            return CurrentReviewWorkActiveLease(
                lease=ReviewLeaseSummary(
                    lease_id=active_lease.id,
                    project_id=UUID(active_lease.project_id),
                    queue_entry_id=active_lease.review_queue_entry_id,
                    task_id=UUID(active_lease.task_id),
                    submission_id=UUID(active_lease.submission_id),
                    submission_version=active_lease.submission_version,
                    packet_manifest_id=packet.id,
                    claimed_at=active_lease.claimed_at,
                    expires_at=active_lease.expires_at,
                )
            )

        candidate = await self._select_next_offer_row(
            project_id=project_id, reviewer_profile_id=reviewer_profile_id, now=now
        )
        if candidate is None:
            return CurrentReviewWorkNone()
        is_preferred_for_caller = (
            candidate["routing_mode"] == "preferred"
            and candidate["preferred_reviewer_id"] == str(reviewer_profile_id)
            and candidate["preference_expires_at"] is not None
            and candidate["preference_expires_at"] > now
        )
        return CurrentReviewWorkOffer(
            offer=ReviewOffer(
                project_id=UUID(str(candidate["project_id"])),
                queue_entry_id=UUID(str(candidate["id"])),
                task_id=UUID(str(candidate["task_id"])),
                submission_id=UUID(str(candidate["submission_id"])),
                submission_version=int(candidate["submission_version"]),
                queued_at=candidate["queued_at"],
                routing_mode="preferred" if is_preferred_for_caller else "open",
                preference_expires_at=(
                    candidate["preference_expires_at"] if is_preferred_for_caller else None
                ),
            )
        )

    async def _select_next_offer_row(
        self, *, project_id: UUID, reviewer_profile_id: UUID, now: datetime
    ) -> dict[str, Any] | None:
        row = (
            await self._session.execute(
                text(
                    """
                    SELECT
                        q.id,
                        q.project_id,
                        q.task_id,
                        q.submission_id,
                        q.submission_version,
                        q.first_queued_at AS queued_at,
                        q.routing_mode,
                        q.preferred_reviewer_id,
                        q.preference_expires_at
                    FROM public.review_queue_entries q
                    JOIN public.workstream_tasks t ON t.id = q.task_id
                    JOIN public.submissions s ON s.id = q.submission_id
                    WHERE q.project_id = :project_id
                      AND q.queue_state = 'pending'
                      AND t.status = 'review_pending'
                      AND s.attempt_status = 'review_pending'
                      AND s.contributor_id <> :reviewer_id
                      AND (
                          q.routing_mode = 'open'
                          OR (
                              q.routing_mode = 'preferred'
                              AND q.preferred_reviewer_id = :reviewer_id
                              AND q.preference_expires_at > :now
                          )
                          OR (
                              q.routing_mode = 'preferred'
                              AND q.preference_expires_at <= :now
                          )
                      )
                    ORDER BY
                        CASE
                            WHEN q.routing_mode = 'preferred'
                             AND q.preferred_reviewer_id = :reviewer_id
                             AND q.preference_expires_at > :now
                            THEN 0 ELSE 1
                        END ASC,
                        q.first_queued_at ASC,
                        q.id ASC
                    LIMIT 1
                    """
                ),
                {
                    "project_id": str(project_id),
                    "reviewer_id": str(reviewer_profile_id),
                    "now": now,
                },
            )
        ).mappings().first()
        return dict(row) if row is not None else None

    async def claim(
        self,
        *,
        project_id: UUID,
        queue_entry_id: UUID,
        reviewer_profile_id: UUID,
        identity_link_id: UUID,
        idempotency_key: UUID,
        authorization_decision_event_id: UUID,
    ) -> tuple[ReviewLeaseReceipt, bool]:
        """Claim the exact server-selected offer, freeze its packet, and record exact replay."""
        request_digest = canonical_json_hash(
            {
                "action": "review.claim",
                "project_id": str(project_id),
                "queue_entry_id": str(queue_entry_id),
                "reviewer_id": str(reviewer_profile_id),
            }
        )
        existing_cmd = await self._session.scalar(
            select(ReviewCommandRequest).where(
                ReviewCommandRequest.project_id == str(project_id),
                ReviewCommandRequest.actor_profile_id == str(reviewer_profile_id),
                ReviewCommandRequest.action_id == "review.claim",
                ReviewCommandRequest.idempotency_key == idempotency_key,
            )
        )
        if existing_cmd is not None:
            if existing_cmd.request_digest != request_digest:
                raise ReviewDomainError(
                    "idempotency_conflict",
                    "Idempotency-Key was already used with a different review claim request.",
                )
            lease = await self._session.get(ReviewLease, existing_cmd.lease_id)
            packet = await self._session.scalar(
                select(ReviewPacketManifest).where(
                    ReviewPacketManifest.review_lease_id == existing_cmd.lease_id
                )
            )
            if lease is None or packet is None:
                raise ReviewDomainError(
                    "review_integrity_unavailable",
                    "Retained claim receipt is missing lease or packet evidence.",
                    status_code=503,
                )
            return (
                ReviewLeaseReceipt(
                    lease_id=lease.id,
                    project_id=UUID(lease.project_id),
                    queue_entry_id=lease.review_queue_entry_id,
                    task_id=UUID(lease.task_id),
                    submission_id=UUID(lease.submission_id),
                    submission_version=lease.submission_version,
                    packet_manifest_id=packet.id,
                    claimed_at=lease.claimed_at,
                    expires_at=lease.expires_at,
                    status="active",
                ),
                True,
            )

        # Look up target queue/task IDs unlocked first, then lock in canonical order:
        # Task -> Assignment -> Submission -> Queue.
        queue_meta = (
            await self._session.execute(
                text(
                    """
                    SELECT q.id, q.project_id, q.task_id, q.submission_id,
                           q.submission_version, q.admitting_checker_run_id,
                           s.task_assignment_id, s.contributor_id,
                           s.locked_guide_version, s.locked_review_policy_id
                    FROM public.review_queue_entries q
                    JOIN public.submissions s ON s.id = q.submission_id
                    WHERE q.id = :queue_id AND q.project_id = :project_id
                    """
                ),
                {"queue_id": queue_entry_id, "project_id": str(project_id)},
            )
        ).mappings().first()
        if queue_meta is None:
            raise ReviewDomainError("review_not_found", "Review queue entry not found.", status_code=404)

        if str(queue_meta["contributor_id"]) == str(reviewer_profile_id):
            raise ReviewDomainError(
                "review_offer_changed",
                "Reviewers cannot claim their own submission.",
                status_code=409,
            )

        now = await self._db_now()
        # Expire any overdue active lease for this reviewer BEFORE locking the target queue
        # so we never hold Queue(A) while locking Queue(B).
        stale_candidate = (
            await self._session.execute(
                select(ReviewLease.review_queue_entry_id, ReviewLease.id, ReviewLease.expires_at).where(
                    ReviewLease.reviewer_id == str(reviewer_profile_id),
                    ReviewLease.status == "active",
                )
            )
        ).first()
        if stale_candidate is not None:
            if stale_candidate.expires_at <= now:
                await self._expire_lease_queue_first(
                    queue_entry_id=stale_candidate.review_queue_entry_id,
                    lease_id=stale_candidate.id,
                    now=now,
                )
            else:
                raced_cmd = await self._session.scalar(
                    select(ReviewCommandRequest).where(
                        ReviewCommandRequest.project_id == str(project_id),
                        ReviewCommandRequest.actor_profile_id == str(reviewer_profile_id),
                        ReviewCommandRequest.action_id == "review.claim",
                        ReviewCommandRequest.idempotency_key == idempotency_key,
                    )
                )
                if raced_cmd is not None:
                    if raced_cmd.request_digest != request_digest:
                        raise ReviewDomainError(
                            "idempotency_conflict",
                            "Idempotency-Key was already used with a different review claim request.",
                        )
                    raced_lease = await self._session.get(ReviewLease, raced_cmd.lease_id)
                    raced_packet = await self._session.scalar(
                        select(ReviewPacketManifest).where(
                            ReviewPacketManifest.review_lease_id == raced_cmd.lease_id
                        )
                    )
                    if raced_lease is not None and raced_packet is not None:
                        return (
                            ReviewLeaseReceipt(
                                lease_id=raced_lease.id,
                                project_id=UUID(raced_lease.project_id),
                                queue_entry_id=raced_lease.review_queue_entry_id,
                                task_id=UUID(raced_lease.task_id),
                                submission_id=UUID(raced_lease.submission_id),
                                submission_version=raced_lease.submission_version,
                                packet_manifest_id=raced_packet.id,
                                claimed_at=raced_lease.claimed_at,
                                expires_at=raced_lease.expires_at,
                                status="active",
                            ),
                            True,
                        )
                raise ReviewDomainError(
                    "review_lease_conflict",
                    "Reviewer already holds an active review lease.",
                )

        # Canonical lock order: Task -> Assignment -> Submission -> Queue.
        await self._session.execute(
            text("SELECT 1 FROM public.workstream_tasks WHERE id = :id FOR UPDATE"),
            {"id": str(queue_meta["task_id"])},
        )
        await self._session.execute(
            text("SELECT 1 FROM public.task_assignments WHERE id = :id FOR UPDATE"),
            {"id": str(queue_meta["task_assignment_id"])},
        )
        await self._session.execute(
            text("SELECT 1 FROM public.submissions WHERE id = :id FOR UPDATE"),
            {"id": str(queue_meta["submission_id"])},
        )
        queue = await self._session.scalar(
            select(ReviewQueueEntry)
            .where(
                ReviewQueueEntry.id == queue_entry_id,
                ReviewQueueEntry.project_id == str(project_id),
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if queue is None or queue.queue_state != "pending":
            raced_cmd = await self._session.scalar(
                select(ReviewCommandRequest).where(
                    ReviewCommandRequest.project_id == str(project_id),
                    ReviewCommandRequest.actor_profile_id == str(reviewer_profile_id),
                    ReviewCommandRequest.action_id == "review.claim",
                    ReviewCommandRequest.idempotency_key == idempotency_key,
                )
            )
            if raced_cmd is not None:
                if raced_cmd.request_digest != request_digest:
                    raise ReviewDomainError(
                        "idempotency_conflict",
                        "Idempotency-Key was already used with a different review claim request.",
                    )
                raced_lease = await self._session.get(ReviewLease, raced_cmd.lease_id)
                raced_packet = await self._session.scalar(
                    select(ReviewPacketManifest).where(
                        ReviewPacketManifest.review_lease_id == raced_cmd.lease_id
                    )
                )
                if raced_lease is not None and raced_packet is not None:
                    return (
                        ReviewLeaseReceipt(
                            lease_id=raced_lease.id,
                            project_id=UUID(raced_lease.project_id),
                            queue_entry_id=raced_lease.review_queue_entry_id,
                            task_id=UUID(raced_lease.task_id),
                            submission_id=UUID(raced_lease.submission_id),
                            submission_version=raced_lease.submission_version,
                            packet_manifest_id=raced_packet.id,
                            claimed_at=raced_lease.claimed_at,
                            expires_at=raced_lease.expires_at,
                            status="active",
                        ),
                        True,
                    )
            raise ReviewDomainError(
                "review_offer_changed",
                "Offered review queue entry is no longer available.",
            )

        # Refresh DB clock after acquiring row locks so preference/lease checks use current time.
        now = await self._db_now()

        # Expire stale preference if needed without resetting queued_at.
        if (
            queue.routing_mode == "preferred"
            and queue.preference_expires_at is not None
            and queue.preference_expires_at <= now
        ):
            queue.routing_mode = "open"
            queue.preferred_reviewer_id = None
            queue.preference_expires_at = None
            queue.routing_generation += 1
            await self._session.flush()

        # Re-verify no active unexpired lease was created concurrently.
        existing_active = await self._session.scalar(
            select(ReviewLease.id).where(
                ReviewLease.reviewer_id == str(reviewer_profile_id),
                ReviewLease.status == "active",
                ReviewLease.expires_at > now,
            )
        )
        if existing_active is not None:
            raise ReviewDomainError(
                "review_lease_conflict",
                "Reviewer already holds an active review lease.",
            )

        # Re-select under locks to confirm server-selected offer still matches.
        selected = await self._select_next_offer_row(
            project_id=project_id, reviewer_profile_id=reviewer_profile_id, now=now
        )
        if selected is None or UUID(str(selected["id"])) != queue_entry_id:
            raise ReviewDomainError(
                "review_offer_changed",
                "Offered review queue entry is no longer the server-selected offer.",
            )

        # Resolve locked lease duration, contribution policy, and guide context from Submission.
        policy_ctx = (
            await self._session.execute(
                text(
                    """
                    SELECT
                        rp.review_lease_duration_seconds,
                        cr.result_id AS checker_result_id,
                        g.id AS guide_id,
                        g.version AS guide_version,
                        g.contribution_policy_version_id,
                        s.locked_guide_source_snapshot_id AS source_snapshot_id,
                        sr.id AS project_setup_run_id,
                        sr.setup_generation AS setup_generation
                    FROM public.submissions s
                    JOIN public.review_policies rp ON rp.id = s.locked_review_policy_id
                    JOIN public.checker_runs cr ON cr.id = :checker_run_id
                    JOIN public.project_guides g
                      ON g.project_id = :project_id AND g.version = s.locked_guide_version
                    JOIN public.project_setup_runs sr
                      ON sr.guide_id = g.id AND sr.project_id = g.project_id
                    WHERE s.id = :submission_id
                    ORDER BY sr.setup_generation DESC, sr.created_at DESC
                    LIMIT 1
                    """
                ),
                {
                    "project_id": str(project_id),
                    "submission_id": str(queue_meta["submission_id"]),
                    "checker_run_id": str(queue_meta["admitting_checker_run_id"]),
                },
            )
        ).mappings().first()
        if (
            policy_ctx is None
            or policy_ctx["contribution_policy_version_id"] is None
            or policy_ctx["checker_result_id"] is None
            or policy_ctx["source_snapshot_id"] is None
        ):
            raise ReviewDomainError(
                "review_source_changed",
                "Locked guide or reviewer contribution policy context is unavailable.",
            )

        if self._packet_membership is None:
            raise ReviewDomainError(
                "review_artifact_unavailable",
                "Artifact packet membership resolver is not configured.",
                status_code=503,
            )

        membership_req = ReviewPacketMembershipRequest(
            project_id=project_id,
            task_id=UUID(str(queue_meta["task_id"])),
            submission_id=UUID(str(queue_meta["submission_id"])),
            submission_version=int(queue_meta["submission_version"]),
            checker_run_id=UUID(str(queue_meta["admitting_checker_run_id"])),
            result_id=UUID(str(policy_ctx["checker_result_id"])),
            guide_id=UUID(str(policy_ctx["guide_id"])),
            guide_version=str(policy_ctx["guide_version"]),
            source_snapshot_id=UUID(str(policy_ctx["source_snapshot_id"])),
            project_setup_run_id=UUID(str(policy_ctx["project_setup_run_id"])),
            setup_generation=int(policy_ctx["setup_generation"]),
        )
        try:
            membership = await self._packet_membership.resolve_membership(membership_req)
        except ReviewPacketMembershipUnavailable as exc:
            raise ReviewDomainError(
                "review_artifact_unavailable",
                "Required packet artifacts are unavailable.",
                status_code=503,
                retryable=True,
            ) from exc

        prior_attempts = (
            await self._session.scalar(
                select(func.coalesce(func.max(ReviewLease.attempt_generation), 0)).where(
                    ReviewLease.review_queue_entry_id == queue.id
                )
            )
            or 0
        )
        lease_id = new_record_id()
        packet_id = new_record_id()
        now = await self._db_now()
        expires_at = now + timedelta(seconds=int(policy_ctx["review_lease_duration_seconds"]))
        try:
            lease = await self._queue_repo.add_lease(
                ReviewLeaseInput(
                    id=lease_id,
                    review_queue_entry_id=queue.id,
                    project_id=str(project_id),
                    task_id=str(queue.task_id),
                    submission_id=str(queue.submission_id),
                    submission_version=queue.submission_version,
                    reviewer_id=str(reviewer_profile_id),
                    reviewer_contribution_policy_version_id=UUID(
                        str(policy_ctx["contribution_policy_version_id"])
                    ),
                    attempt_generation=int(prior_attempts) + 1,
                    expires_at=expires_at,
                )
            )
        except IntegrityError as exc:
            raise ReviewDomainError(
                "review_lease_conflict",
                "Review queue or reviewer already has an active lease.",
            ) from exc

        queue.queue_state = "leased"
        queue.active_lease_id = lease.id
        await self._session.flush()

        packet = await self._packet_repo.store(
            lease.id, membership, packet_manifest_id=packet_id
        )

        self._session.add(
            ReviewCommandRequest(
                id=new_record_id(),
                operation_id=new_record_id(),
                action_id="review.claim",
                project_id=str(project_id),
                actor_profile_id=str(reviewer_profile_id),
                actor_identity_link_id=str(identity_link_id),
                idempotency_key=idempotency_key,
                request_digest=request_digest,
                queue_entry_id=queue.id,
                lease_id=lease.id,
                result_routing_generation=None,
                authorization_decision_event_id=str(authorization_decision_event_id),
            )
        )
        await self._session.flush()
        return (
            ReviewLeaseReceipt(
                lease_id=lease.id,
                project_id=project_id,
                queue_entry_id=queue.id,
                task_id=UUID(lease.task_id),
                submission_id=UUID(lease.submission_id),
                submission_version=lease.submission_version,
                packet_manifest_id=packet.packet_manifest_id,
                claimed_at=lease.claimed_at,
                expires_at=lease.expires_at,
                status="active",
            ),
            False,
        )

    async def release(
        self,
        *,
        lease_id: UUID,
        reviewer_profile_id: UUID,
        identity_link_id: UUID,
        reason: str,
        idempotency_key: UUID,
        authorization_decision_event_id: UUID,
        force: bool = False,
    ) -> tuple[LeaseReleaseReceipt, bool]:
        """Release an active review lease (owner manual_release or Operator admin_override)."""
        action_id = "review.lease.force_release" if force else "review.release"
        close_reason = "admin_override" if force else "manual_release"

        lease_meta = await self._session.get(ReviewLease, lease_id)
        if lease_meta is None:
            raise ReviewDomainError("review_not_found", "Review lease not found.", status_code=404)
        if not force and lease_meta.reviewer_id != str(reviewer_profile_id):
            raise ReviewDomainError("review_not_found", "Review lease not found.", status_code=404)

        project_id = UUID(lease_meta.project_id)
        request_digest = canonical_json_hash(
            {
                "action": action_id,
                "lease_id": str(lease_id),
                "actor_id": str(reviewer_profile_id),
                "reason": reason,
            }
        )
        existing_cmd = await self._session.scalar(
            select(ReviewCommandRequest).where(
                ReviewCommandRequest.project_id == str(project_id),
                ReviewCommandRequest.actor_profile_id == str(reviewer_profile_id),
                ReviewCommandRequest.action_id == action_id,
                ReviewCommandRequest.idempotency_key == idempotency_key,
            )
        )
        if existing_cmd is not None:
            if existing_cmd.request_digest != request_digest:
                raise ReviewDomainError(
                    "idempotency_conflict",
                    "Idempotency-Key was already used with a different lease release request.",
                )
            await self._session.refresh(lease_meta)
            return (
                LeaseReleaseReceipt(
                    lease_id=lease_meta.id,
                    status="revoked" if force else "released",
                    close_reason=close_reason,
                    closed_at=lease_meta.closed_at or existing_cmd.completed_at,
                ),
                True,
            )

        # Canonical lock order: Queue -> Lease.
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
        if lease is None or queue is None:
            raise ReviewDomainError("review_not_found", "Review lease not found.", status_code=404)
        if lease.status != "active":
            raise ReviewDomainError(
                "review_lease_not_active",
                "This review lease is no longer active.",
            )

        now = await self._db_now()
        lease.status = "revoked" if force else "released"
        lease.close_reason = close_reason
        lease.closed_at = now
        if queue.queue_state == "leased" and queue.active_lease_id == lease.id:
            queue.queue_state = "pending"
            queue.active_lease_id = None
        await self._session.flush()

        self._session.add(
            ReviewCommandRequest(
                id=new_record_id(),
                operation_id=new_record_id(),
                action_id=action_id,
                project_id=str(project_id),
                actor_profile_id=str(reviewer_profile_id),
                actor_identity_link_id=str(identity_link_id),
                idempotency_key=idempotency_key,
                request_digest=request_digest,
                queue_entry_id=queue.id,
                lease_id=lease.id,
                result_routing_generation=None,
                authorization_decision_event_id=str(authorization_decision_event_id),
            )
        )
        await self._session.flush()
        return (
            LeaseReleaseReceipt(
                lease_id=lease.id,
                status=lease.status,
                close_reason=close_reason,
                closed_at=now,
            ),
            False,
        )

    async def decline_preference(
        self,
        *,
        queue_entry_id: UUID,
        reviewer_profile_id: UUID,
        identity_link_id: UUID,
        idempotency_key: UUID,
        authorization_decision_event_id: UUID,
    ) -> tuple[PreferenceReceipt, bool]:
        """Decline reviewer preference without resetting queued_at."""
        queue = await self._session.scalar(
            select(ReviewQueueEntry)
            .where(ReviewQueueEntry.id == queue_entry_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if queue is None:
            raise ReviewDomainError("review_not_found", "Review queue entry not found.", status_code=404)
        project_id = UUID(queue.project_id)
        request_digest = canonical_json_hash(
            {
                "action": "review.decline_preference",
                "queue_entry_id": str(queue_entry_id),
                "reviewer_id": str(reviewer_profile_id),
            }
        )
        existing_cmd = await self._session.scalar(
            select(ReviewCommandRequest).where(
                ReviewCommandRequest.project_id == str(project_id),
                ReviewCommandRequest.actor_profile_id == str(reviewer_profile_id),
                ReviewCommandRequest.action_id == "review.decline_preference",
                ReviewCommandRequest.idempotency_key == idempotency_key,
            )
        )
        if existing_cmd is not None:
            if existing_cmd.request_digest != request_digest:
                raise ReviewDomainError(
                    "idempotency_conflict",
                    "Idempotency-Key was already used with a different decline request.",
                )
            return (
                PreferenceReceipt(
                    queue_entry_id=queue.id,
                    routing_mode="open",
                    routing_generation=int(existing_cmd.result_routing_generation or queue.routing_generation),
                    queued_at=queue.first_queued_at,
                ),
                True,
            )

        if (
            queue.queue_state != "pending"
            or queue.routing_mode != "preferred"
            or queue.preferred_reviewer_id != str(reviewer_profile_id)
        ):
            raise ReviewDomainError(
                "review_offer_changed",
                "No active preference for this reviewer on the selected queue entry.",
            )

        queue.routing_mode = "open"
        queue.preferred_reviewer_id = None
        queue.preference_expires_at = None
        queue.routing_generation += 1
        await self._session.flush()

        self._session.add(
            ReviewCommandRequest(
                id=new_record_id(),
                operation_id=new_record_id(),
                action_id="review.decline_preference",
                project_id=str(project_id),
                actor_profile_id=str(reviewer_profile_id),
                actor_identity_link_id=str(identity_link_id),
                idempotency_key=idempotency_key,
                request_digest=request_digest,
                queue_entry_id=queue.id,
                lease_id=None,
                result_routing_generation=queue.routing_generation,
                authorization_decision_event_id=str(authorization_decision_event_id),
            )
        )
        await self._session.flush()
        return (
            PreferenceReceipt(
                queue_entry_id=queue.id,
                routing_mode="open",
                routing_generation=queue.routing_generation,
                queued_at=queue.first_queued_at,
            ),
            False,
        )

    async def verify_active_lease_for_packet(
        self,
        *,
        lease_id: UUID,
        reviewer_profile_id: UUID,
        ingest_id: UUID | None = None,
    ) -> AuthorizedPacketTarget:
        """Verify active unexpired lease and exact packet member before ART byte streaming."""
        now = await self._db_now()
        lease = await self._session.get(ReviewLease, lease_id)
        if lease is None or lease.reviewer_id != str(reviewer_profile_id):
            raise ReviewDomainError("review_not_found", "Review lease not found.", status_code=404)
        if lease.status != "active":
            raise ReviewDomainError(
                "review_lease_not_active", "This review lease is no longer active."
            )
        if lease.expires_at <= now:
            raise ReviewDomainError(
                "review_lease_expired", "This review lease has expired."
            )
        packet = await self._session.scalar(
            select(ReviewPacketManifest).where(
                ReviewPacketManifest.review_lease_id == lease.id,
                ReviewPacketManifest.project_id == lease.project_id,
            )
        )
        if packet is None:
            raise ReviewDomainError(
                "review_artifact_unavailable",
                "Immutable review packet manifest is unavailable.",
                status_code=503,
            )
        if ingest_id is None:
            return AuthorizedPacketTarget(
                project_id=UUID(packet.project_id),
                packet_manifest_id=packet.id,
                binding_id=UUID(packet.submission_binding_id),
                logical_role="submission_bundle_original",
                media_type=packet.submission_media_type,
                filename=f"submission-v{packet.submission_version}.zip",
            )
        item = await self._session.scalar(
            select(ReviewPacketGuideItem).where(
                ReviewPacketGuideItem.packet_id == packet.id,
                ReviewPacketGuideItem.ingest_id == str(ingest_id),
            )
        )
        if item is None:
            raise ReviewDomainError(
                "review_not_found", "Guide item not found in this review packet.", status_code=404
            )
        binding_id = await self._session.scalar(
            text(
                "SELECT b.id FROM public.artifact_bindings b "
                "WHERE b.project_id = :project_id "
                "AND b.resource_type = 'guide_source_item' "
                "AND b.resource_id = :source_item_id "
                "AND b.logical_role = 'guide_source_original' "
                "ORDER BY b.created_at DESC, b.id DESC LIMIT 1"
            ),
            {"project_id": packet.project_id, "source_item_id": item.source_item_id},
        )
        if binding_id is None:
            raise ReviewDomainError(
                "review_artifact_unavailable",
                "Guide item artifact binding is unavailable.",
                status_code=503,
            )
        return AuthorizedPacketTarget(
            project_id=UUID(packet.project_id),
            packet_manifest_id=packet.id,
            binding_id=UUID(str(binding_id)),
            logical_role="guide_source_original",
            media_type=item.media_type,
            filename=f"guide-item-{item.item_order}",
        )

    async def get_context(
        self, *, lease_id: UUID, reviewer_profile_id: UUID
    ) -> ReviewContext:
        """Build the immutable ReviewContext snapshot for an active unexpired lease."""
        now = await self._db_now()
        lease = await self._session.get(ReviewLease, lease_id)
        if lease is None or lease.reviewer_id != str(reviewer_profile_id):
            raise ReviewDomainError("review_not_found", "Review lease not found.", status_code=404)
        if lease.status != "active":
            raise ReviewDomainError(
                "review_lease_not_active", "This review lease is no longer active."
            )
        if lease.expires_at <= now:
            raise ReviewDomainError(
                "review_lease_expired", "This review lease has expired."
            )

        queue = await self._session.get(ReviewQueueEntry, lease.review_queue_entry_id)
        packet = await self._session.scalar(
            select(ReviewPacketManifest).where(
                ReviewPacketManifest.review_lease_id == lease.id
            )
        )
        if queue is None or packet is None:
            raise ReviewDomainError(
                "review_integrity_unavailable",
                "Review queue or packet metadata is missing.",
                status_code=503,
            )

        guide_items = (
            await self._session.scalars(
                select(ReviewPacketGuideItem)
                .where(ReviewPacketGuideItem.packet_id == packet.id)
                .order_by(ReviewPacketGuideItem.item_order)
            )
        ).all()

        core = (
            await self._session.execute(
                text(
                    """
                    SELECT
                        t.id AS task_id,
                        t.project_id,
                        t.title,
                        t.description,
                        t.acceptance_criteria,
                        t.status AS task_status,
                        s.id AS submission_id,
                        s.version AS submission_version,
                        s.task_assignment_id,
                        s.contributor_id,
                        COALESCE(s.locked_at, s.submitted_at) AS committed_at,
                        s.locked_guide_version,
                        s.locked_review_policy_id,
                        s.locked_review_policy_generation,
                        s.locked_review_policy_hash,
                        s.locked_revision_policy_id,
                        rp.human_review_required,
                        rp.reject_policy AS stored_reject_policy,
                        rp.review_lease_duration_seconds,
                        rp.review_preference_window_seconds,
                        revp.max_revision_rounds,
                        revp.revision_deadline_hours,
                        public.submission_revision_round(s.task_assignment_id, s.version) AS revision_round
                    FROM public.submissions s
                    JOIN public.workstream_tasks t ON t.id = s.task_id
                    JOIN public.review_policies rp ON rp.id = s.locked_review_policy_id
                    JOIN public.revision_policies revp ON revp.id = s.locked_revision_policy_id
                    WHERE s.id = :submission_id
                    """
                ),
                {"submission_id": lease.submission_id},
            )
        ).mappings().one()

        awards = (
            await self._session.execute(
                text(
                    """
                    SELECT r.compensation_mode, d.instrument_type, d.unit_code, d.quantity
                    FROM public.contribution_rules r
                    LEFT JOIN public.contribution_award_definitions d
                      ON d.contribution_rule_id = r.id
                    WHERE r.contribution_policy_version_id = :policy_version_id
                      AND r.contribution_type = 'completed_review'
                    ORDER BY d.instrument_type ASC NULLS LAST, d.id ASC NULLS LAST
                    """
                ),
                {"policy_version_id": lease.reviewer_contribution_policy_version_id},
            )
        ).mappings().all()

        checker_findings = (
            await self._session.execute(
                text(
                    """
                    SELECT check_id, code, level, path, line
                    FROM public.checker_result_findings
                    WHERE checker_run_id = :run_id
                    ORDER BY member_order ASC, finding_order ASC
                    """
                ),
                {"run_id": packet.checker_run_id},
            )
        ).mappings().all()

        # Nearest prior Review in this continuing assignment and contributor finding responses.
        prior_review = (
            await self._session.execute(
                text(
                    """
                    SELECT id, submission_id, submission_version, decision, summary, completed_at
                    FROM public.reviews
                    WHERE task_assignment_id = :assignment_id
                      AND submission_version < :version
                    ORDER BY submission_version DESC, completed_at DESC
                    LIMIT 1
                    """
                ),
                {
                    "assignment_id": str(core["task_assignment_id"]),
                    "version": int(core["submission_version"]),
                },
            )
        ).mappings().first()

        outstanding_findings: list[dict[str, Any]] = []
        responses: list[dict[str, Any]] = []
        if prior_review is not None:
            finding_rows = (
                await self._session.execute(
                    text(
                        """
                        SELECT f.id, f.review_id, f.item_order, f.finding_kind,
                               f.area, f.issue, f.required_fix
                        FROM public.review_findings f
                        JOIN public.reviews r ON r.id = f.review_id
                        WHERE r.task_assignment_id = :assignment_id
                          AND r.submission_version < :version
                          AND f.finding_kind = 'blocking'
                          AND NOT EXISTS (
                              SELECT 1
                              FROM public.finding_resolutions res
                              JOIN public.reviews rr ON rr.id = res.review_id
                              WHERE res.finding_id = f.id
                                AND rr.submission_version < :version
                                AND res.result IN ('resolved', 'not_applicable')
                          )
                        ORDER BY r.submission_version ASC, f.item_order ASC
                        """
                    ),
                    {
                        "assignment_id": str(core["task_assignment_id"]),
                        "version": int(core["submission_version"]),
                    },
                )
            ).mappings().all()
            outstanding_findings = [
                {
                    "finding_id": str(f["id"]),
                    "review_id": str(f["review_id"]),
                    "item_order": f["item_order"],
                    "finding_kind": f["finding_kind"],
                    "area": f["area"],
                    "issue": f["issue"],
                    "required_fix": f["required_fix"],
                }
                for f in finding_rows
            ]
            resp_rows = (
                await self._session.execute(
                    text(
                        """
                        SELECT id, finding_id, item_order, response_text, created_at
                        FROM public.submission_finding_responses
                        WHERE submission_id = :submission_id
                        ORDER BY item_order ASC
                        """
                    ),
                    {"submission_id": lease.submission_id},
                )
            ).mappings().all()
            responses = [
                {
                    "response_id": str(r["id"]),
                    "finding_id": str(r["finding_id"]),
                    "item_order": r["item_order"],
                    "response": r["response_text"],
                    "created_at": r["created_at"].isoformat(),
                }
                for r in resp_rows
            ]

        return ReviewContext(
            lease={
                "lease_id": str(lease.id),
                "reviewer_id": lease.reviewer_id,
                "claimed_at": lease.claimed_at.isoformat(),
                "expires_at": lease.expires_at.isoformat(),
                "status": lease.status,
            },
            queue={
                "queue_entry_id": str(queue.id),
                "queued_at": queue.first_queued_at.isoformat(),
                "routing_mode": queue.routing_mode,
                "routing_generation": queue.routing_generation,
            },
            task={
                "task_id": str(core["task_id"]),
                "project_id": str(core["project_id"]),
                "title": core["title"],
                "description": core["description"],
                "acceptance_criteria": core["acceptance_criteria"],
                "status": core["task_status"],
            },
            submission={
                "submission_id": str(core["submission_id"]),
                "version": int(core["submission_version"]),
                "assignment_id": str(core["task_assignment_id"]),
                "contributor_id": str(core["contributor_id"]),
                "committed_at": core["committed_at"].isoformat(),
                "revision_round": int(core["revision_round"]),
            },
            guide={
                "guide_id": packet.guide_id,
                "guide_version": packet.guide_version,
                "members": [
                    {
                        "ingest_id": item.ingest_id,
                        "item_order": item.item_order,
                        "label": f"guide-item-{item.item_order}",
                        "media_type": item.media_type,
                    }
                    for item in guide_items
                ],
            },
            policies={
                "review_policy_id": str(core["locked_review_policy_id"]),
                "review_policy_generation": int(core["locked_review_policy_generation"]),
                "review_policy_hash": core["locked_review_policy_hash"],
                "human_review_required": bool(core["human_review_required"]),
                "stored_reject_policy": core["stored_reject_policy"],
                "effective_rejection_behavior": "return_to_ready",
                "max_revision_rounds": int(core["max_revision_rounds"]),
                "revision_deadline_hours": int(core["revision_deadline_hours"]),
            },
            compensation={
                "contribution_policy_version_id": str(
                    lease.reviewer_contribution_policy_version_id
                ),
                "mode": awards[0]["compensation_mode"] if awards else "unpaid",
                "awards": [
                    {
                        "instrument_type": a["instrument_type"],
                        "unit_code": a["unit_code"],
                        "quantity": str(a["quantity"]),
                    }
                    for a in awards
                    if a["instrument_type"] is not None
                ],
            },
            checker={
                "checker_run_id": packet.checker_run_id,
                "routing_recommendation": "allow_review",
                "findings": [dict(f) for f in checker_findings],
            },
            packet={
                "packet_manifest_id": str(packet.id),
                "submission_media_type": packet.submission_media_type,
                "guide_item_count": len(guide_items),
            },
            history={
                "prior_review": (
                    {
                        "review_id": str(prior_review["id"]),
                        "submission_id": str(prior_review["submission_id"]),
                        "submission_version": int(prior_review["submission_version"]),
                        "decision": prior_review["decision"],
                        "summary": prior_review["summary"],
                        "completed_at": prior_review["completed_at"].isoformat(),
                    }
                    if prior_review is not None
                    else None
                ),
                "outstanding_blocking_findings": outstanding_findings,
                "contributor_responses": responses,
            },
            revision=(
                {
                    "round": int(core["revision_round"]),
                    "max_revision_rounds": int(core["max_revision_rounds"]),
                }
                if int(core["revision_round"]) > 0
                else None
            ),
        )

    async def list_admin_queue(
        self, *, project_id: UUID, limit: int = 50
    ) -> AdminReviewQueuePage:
        """Bounded project-scoped queue inspection for covered management/Operators."""
        rows = (
            await self._session.scalars(
                select(ReviewQueueEntry)
                .where(ReviewQueueEntry.project_id == str(project_id))
                .order_by(
                    case(
                        (ReviewQueueEntry.queue_state.in_(("pending", "leased")), 0),
                        else_=1,
                    ).asc(),
                    ReviewQueueEntry.first_queued_at.asc(),
                    ReviewQueueEntry.id.asc(),
                )
                .limit(limit)
            )
        ).all()
        return AdminReviewQueuePage(
            project_id=project_id,
            items=tuple(
                AdminReviewQueueItem(
                    queue_entry_id=q.id,
                    task_id=UUID(q.task_id),
                    submission_id=UUID(q.submission_id),
                    submission_version=q.submission_version,
                    queue_state=q.queue_state,
                    routing_mode=q.routing_mode,
                    preferred_reviewer_id=(
                        UUID(q.preferred_reviewer_id) if q.preferred_reviewer_id else None
                    ),
                    preference_expires_at=q.preference_expires_at,
                    active_lease_id=q.active_lease_id,
                    queued_at=q.first_queued_at,
                    closed_at=q.closed_at,
                    closed_reason=q.closed_reason,
                )
                for q in rows
            ),
            next_cursor=None,
        )

    async def expire_due_leases(self, *, batch_size: int = 100) -> int:
        """Expire active leases past PostgreSQL clock_timestamp() using canonical Queue -> Lease lock order."""
        now = await self._db_now()
        candidates = (
            await self._session.execute(
                select(ReviewLease.review_queue_entry_id, ReviewLease.id)
                .where(ReviewLease.status == "active", ReviewLease.expires_at <= now)
                .order_by(ReviewLease.expires_at.asc(), ReviewLease.id.asc())
                .limit(batch_size)
            )
        ).all()
        count = 0
        for row in candidates:
            if await self._expire_lease_queue_first(
                queue_entry_id=row.review_queue_entry_id,
                lease_id=row.id,
                now=now,
                skip_locked=True,
            ):
                count += 1
        return count

    async def expire_due_preferences(self, *, batch_size: int = 100) -> int:
        """Open preferred queue entries past preference_expires_at without resetting queued_at."""
        now = await self._db_now()
        queues = (
            await self._session.scalars(
                select(ReviewQueueEntry)
                .where(
                    ReviewQueueEntry.queue_state == "pending",
                    ReviewQueueEntry.routing_mode == "preferred",
                    ReviewQueueEntry.preference_expires_at <= now,
                )
                .order_by(ReviewQueueEntry.preference_expires_at.asc(), ReviewQueueEntry.id.asc())
                .limit(batch_size)
                .with_for_update(skip_locked=True)
            )
        ).all()
        for queue in queues:
            queue.routing_mode = "open"
            queue.preferred_reviewer_id = None
            queue.preference_expires_at = None
            queue.routing_generation += 1
        if queues:
            await self._session.flush()
        return len(queues)

    async def _expire_lease_queue_first(
        self,
        *,
        queue_entry_id: UUID,
        lease_id: UUID,
        now: datetime,
        skip_locked: bool = False,
    ) -> bool:
        """Lock Queue -> Lease in canonical order before expiring an overdue active lease."""
        queue = await self._session.scalar(
            select(ReviewQueueEntry)
            .where(ReviewQueueEntry.id == queue_entry_id)
            .with_for_update(skip_locked=skip_locked)
            .execution_options(populate_existing=True)
        )
        if queue is None:
            return False
        lease = await self._session.scalar(
            select(ReviewLease)
            .where(ReviewLease.id == lease_id)
            .with_for_update(skip_locked=skip_locked)
            .execution_options(populate_existing=True)
        )
        if lease is None or lease.status != "active" or lease.expires_at > now:
            return False
        lease.status = "expired"
        lease.close_reason = "lease_expired"
        lease.closed_at = now
        if queue.queue_state == "leased" and queue.active_lease_id == lease.id:
            queue.queue_state = "pending"
            queue.active_lease_id = None
        await self._session.flush()
        return True
