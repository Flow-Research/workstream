"""Review-rooted human needs_revision preparation and cap-exhaustion handler."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
import json
from uuid import UUID

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.hashing import canonical_json_hash
from app.core.identifiers import new_record_id


@dataclass(frozen=True, slots=True)
class HumanRevisionHookResult:
    """Owner-local summary returned to REV without creating a public cycle."""

    disposition: str
    source_review_id: UUID
    preparation_id: UUID | None
    preparation_sha256: str | None
    exhaustion_id: UUID | None
    next_revision_round: int | None


async def apply_human_needs_revision(
    session: AsyncSession,
    review: object,
    source_round: int,
    max_rounds: int,
) -> HumanRevisionHookResult:
    """Apply cap exhaustion or initial Review-rooted revision transition in caller's txn."""
    review_id = UUID(str(getattr(review, "id")))
    project_id = str(getattr(review, "project_id"))
    task_id = str(getattr(review, "task_id"))
    assignment_id = str(getattr(review, "task_assignment_id"))
    submission_id = str(getattr(review, "submission_id"))
    submission_version = int(getattr(review, "submission_version"))
    completed_at = getattr(review, "completed_at")

    if source_round >= max_rounds:
        now = await session.scalar(select(func.clock_timestamp()))
        assert now is not None
        sub_meta = (
            await session.execute(
                text(
                    "SELECT s.contributor_id, s.locked_revision_policy_id, "
                    "s.locked_revision_policy_generation, s.locked_revision_policy_hash, "
                    "req.authorization_decision_event_id "
                    "FROM public.submissions s "
                    "JOIN public.review_decision_requests req ON req.review_id = :review_id "
                    "WHERE s.id = :id"
                ),
                {"id": submission_id, "review_id": review_id},
            )
        ).mappings().one()
        exhaustion_id = new_record_id()
        outcome_event_id = new_record_id()
        auth_event_id = str(sub_meta["authorization_decision_event_id"])
        event_payload = {
            "project_id": project_id,
            "task_id": task_id,
            "assignment_id": assignment_id,
            "contributor_id": str(sub_meta["contributor_id"]),
            "source_submission_id": submission_id,
            "source_kind": "human_review",
            "source_review_id": str(review_id),
            "exhaustion_receipt_id": str(exhaustion_id),
            "authorization_decision_id": auth_event_id,
            "audit_event_id": auth_event_id,
            "exhausted_at": now.isoformat(),
        }
        event_digest = canonical_json_hash(event_payload)
        await session.execute(
            text(
                """
                INSERT INTO public.outbox_events (
                    event_id, event_type, event_version, aggregate_type,
                    aggregate_id, project_id, correlation_id,
                    idempotency_key, payload, payload_digest
                ) VALUES (
                    :event_id, 'TaskRevisionExhausted', 1, 'task',
                    :task_id, :project_id, :correlation_id,
                    :idempotency_key, CAST(:payload AS jsonb), :payload_digest
                )
                """
            ),
            {
                "event_id": outcome_event_id,
                "task_id": task_id,
                "project_id": project_id,
                "correlation_id": str(review_id),
                "idempotency_key": f"task.revision.exhausted:human_review:{review_id}",
                "payload": json.dumps(event_payload, separators=(",", ":"), sort_keys=True),
                "payload_digest": event_digest,
            },
        )
        await session.execute(
            text(
                """
                INSERT INTO public.task_revision_exhaustions (
                    id, project_id, task_id, assignment_id, contributor_id,
                    source_submission_id, routing_manifest_id,
                    source_kind, source_review_id,
                    revision_round, max_revision_rounds,
                    revision_policy_id, revision_policy_generation,
                    revision_policy_hash, exhausted_at,
                    authorization_decision_id, audit_event_id, outcome_event_id,
                    creation_xid
                ) VALUES (
                    :id, :project_id, :task_id, :assignment_id, :contributor_id,
                    :submission_id, NULL,
                    'human_review', :review_id,
                    :source_round, :max_rounds,
                    :rev_policy_id, :rev_policy_gen,
                    :rev_policy_hash, :exhausted_at,
                    :auth_id, :audit_id, :outcome_event_id,
                    pg_current_xact_id()::text
                )
                """
            ),
            {
                "id": exhaustion_id,
                "project_id": project_id,
                "task_id": task_id,
                "assignment_id": assignment_id,
                "contributor_id": str(sub_meta["contributor_id"]),
                "submission_id": submission_id,
                "review_id": review_id,
                "source_round": source_round,
                "max_rounds": max_rounds,
                "rev_policy_id": str(sub_meta["locked_revision_policy_id"]),
                "rev_policy_gen": int(sub_meta["locked_revision_policy_generation"]),
                "rev_policy_hash": str(sub_meta["locked_revision_policy_hash"]),
                "exhausted_at": now,
                "auth_id": auth_event_id,
                "audit_id": auth_event_id,
                "outcome_event_id": outcome_event_id,
            },
        )
        await session.execute(
            text(
                "UPDATE public.submissions "
                "SET attempt_status = 'rejected', status_reason = 'revision_limit_reached' "
                "WHERE id = :id"
            ),
            {"id": submission_id},
        )
        await session.execute(
            text(
                "UPDATE public.task_assignments "
                "SET status = 'revision_exhausted', released_at = :at WHERE id = :id"
            ),
            {"at": now, "id": assignment_id},
        )
        await session.execute(
            text(
                "UPDATE public.workstream_tasks "
                "SET status = 'ready', assigned_to = NULL WHERE id = :id"
            ),
            {"id": task_id},
        )
        return HumanRevisionHookResult(
            disposition="exhausted",
            source_review_id=review_id,
            preparation_id=None,
            preparation_sha256=None,
            exhaustion_id=exhaustion_id,
            next_revision_round=None,
        )

    # Revisions remain: move Task and Submission to needs_revision and persist preparation.
    sub_meta = (
        await session.execute(
            text(
                "SELECT s.contributor_id, rp.revision_deadline_hours, "
                "req.authorization_decision_event_id "
                "FROM public.submissions s "
                "JOIN public.revision_policies rp ON rp.id = s.locked_revision_policy_id "
                "JOIN public.review_decision_requests req ON req.review_id = :review_id "
                "WHERE s.id = :id"
            ),
            {"id": submission_id, "review_id": review_id},
        )
    ).mappings().one()
    deadline_hours = int(sub_meta["revision_deadline_hours"] or 24)
    deadline_at = completed_at + timedelta(hours=deadline_hours)
    await session.execute(
        text("UPDATE public.submissions SET attempt_status = 'needs_revision' WHERE id = :id"),
        {"id": submission_id},
    )
    await session.execute(
        text("UPDATE public.workstream_tasks SET status = 'needs_revision' WHERE id = :id"),
        {"id": task_id},
    )
    prep_id = new_record_id()
    packet = {
        "domain": "workstream.task_revision_preparation.v1",
        "id": str(prep_id),
        "source_kind": "human_review",
        "source_review_id": str(review_id),
        "submission_id": submission_id,
        "next_revision_round": source_round + 1,
        "max_revision_rounds": max_rounds,
        "requested_at": completed_at.isoformat(),
        "deadline_at": deadline_at.isoformat(),
    }
    prep_digest = canonical_json_hash(packet)
    auth_event_id = str(sub_meta["authorization_decision_event_id"])
    await session.execute(
        text(
            """
            INSERT INTO public.task_revision_preparations (
                id, project_id, task_id, assignment_id, contributor_id,
                submission_id, routing_manifest_id, source_kind, source_review_id,
                predecessor_id, sequence, source_submission_version,
                next_revision_round, max_revision_rounds,
                requested_at, deadline_at, remaining_microseconds,
                creation_xid, outcome, blocked_reason,
                packet, preparation_sha256,
                authorization_decision_id, audit_event_id
            ) VALUES (
                :id, :project_id, :task_id, :assignment_id, :contributor_id,
                :submission_id, NULL, 'human_review', :review_id,
                NULL, 1, :submission_version,
                :next_round, :max_rounds,
                :requested_at, :deadline_at, NULL,
                pg_current_xact_id()::text, 'kept', NULL,
                CAST(:packet AS jsonb), :prep_digest,
                :auth_id, :audit_id
            )
            """
        ),
        {
            "id": prep_id,
            "project_id": project_id,
            "task_id": task_id,
            "assignment_id": assignment_id,
            "contributor_id": str(sub_meta["contributor_id"]),
            "submission_id": submission_id,
            "review_id": review_id,
            "submission_version": submission_version,
            "next_round": source_round + 1,
            "max_rounds": max_rounds,
            "requested_at": completed_at,
            "deadline_at": deadline_at,
            "packet": json.dumps(packet, separators=(",", ":"), sort_keys=True),
            "prep_digest": prep_digest,
            "auth_id": auth_event_id,
            "audit_id": auth_event_id,
        },
    )
    return HumanRevisionHookResult(
        disposition="ready",
        source_review_id=review_id,
        preparation_id=prep_id,
        preparation_sha256=prep_digest,
        exhaustion_id=None,
        next_revision_round=source_round + 1,
    )
