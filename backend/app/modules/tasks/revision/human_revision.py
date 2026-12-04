"""Review-rooted human needs_revision preparation and cap-exhaustion handler."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
import json
import logging
from uuid import UUID

from sqlalchemy import func, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.hashing import canonical_json_hash
from app.core.identifiers import new_record_id

logger = logging.getLogger(__name__)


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
                "req.authorization_decision_event_id, "
                "g.id AS guide_id, g.activation_operation_id, "
                "g.mutation_generation, g.updated_at, "
                "gmir.operation_generation AS activation_generation, "
                "gmir.response_json AS activation_response_json, "
                "t.locked_guide_version, t.locked_guide_source_snapshot_id, "
                "t.locked_guide_source_snapshot_hash, "
                "t.locked_effective_project_submission_artifact_policy_id, "
                "t.locked_effective_project_submission_artifact_policy_hash, "
                "t.locked_pre_submit_checker_policy_id, "
                "t.locked_pre_submit_checker_bundle_hash, "
                "t.locked_post_submit_checker_policy_id, "
                "t.locked_post_submit_checker_policy_version, "
                "t.locked_post_submit_checker_policy_hash, "
                "t.locked_post_submit_checker_policy_body, "
                "t.locked_review_policy_id, t.locked_review_policy_generation, "
                "t.locked_review_policy_hash, "
                "t.locked_revision_policy_id, t.locked_revision_policy_generation, "
                "t.locked_revision_policy_hash, "
                "t.locked_contribution_policy_version_id, "
                "public.reward_selection_facts("
                "t.project_id, s.contribution_policy_version_id, "
                "s.task_size, s.contribution_award_definition_id"
                ") AS reward_selection_facts "
                "FROM public.submissions s "
                "JOIN public.workstream_tasks t ON t.id = s.task_id "
                "JOIN public.project_guides g "
                "  ON g.project_id = t.project_id AND g.version = t.locked_guide_version "
                "LEFT JOIN public.guide_mutation_idempotency_records gmir "
                "  ON gmir.operation_id = g.activation_operation_id "
                "  AND gmir.project_id = g.project_id "
                "  AND gmir.resource_id = g.id "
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
    lineage = {
        "locked_guide_version": str(sub_meta["locked_guide_version"]),
        "locked_guide_source_snapshot_id": str(sub_meta["locked_guide_source_snapshot_id"]),
        "locked_guide_source_snapshot_hash": str(sub_meta["locked_guide_source_snapshot_hash"]),
        "locked_effective_project_submission_artifact_policy_id": str(
            sub_meta["locked_effective_project_submission_artifact_policy_id"]
        ),
        "locked_effective_project_submission_artifact_policy_hash": str(
            sub_meta["locked_effective_project_submission_artifact_policy_hash"]
        ),
        "locked_pre_submit_checker_policy_id": str(sub_meta["locked_pre_submit_checker_policy_id"]),
        "locked_pre_submit_checker_bundle_hash": str(
            sub_meta["locked_pre_submit_checker_bundle_hash"]
        ),
        "locked_post_submit_checker_policy_id": str(sub_meta["locked_post_submit_checker_policy_id"]),
        "locked_post_submit_checker_policy_version": str(
            sub_meta["locked_post_submit_checker_policy_version"]
        ),
        "locked_post_submit_checker_policy_hash": str(
            sub_meta["locked_post_submit_checker_policy_hash"]
        ),
        "locked_review_policy_id": str(sub_meta["locked_review_policy_id"]),
        "locked_review_policy_generation": int(sub_meta["locked_review_policy_generation"]),
        "locked_review_policy_hash": str(sub_meta["locked_review_policy_hash"]),
        "locked_revision_policy_id": str(sub_meta["locked_revision_policy_id"]),
        "locked_revision_policy_generation": int(sub_meta["locked_revision_policy_generation"]),
        "locked_revision_policy_hash": str(sub_meta["locked_revision_policy_hash"]),
        "locked_contribution_policy_version_id": str(
            sub_meta["locked_contribution_policy_version_id"]
        ),
    }
    activation_response = sub_meta["activation_response_json"]
    if isinstance(activation_response, str):
        activation_response = json.loads(activation_response)
    effective_at = (
        activation_response.get("effective_at")
        if isinstance(activation_response, dict)
        else None
    )
    snap = {
        "guide_id": str(sub_meta["guide_id"]),
        "activation_operation_id": str(
            sub_meta["activation_operation_id"] or sub_meta["guide_id"]
        ),
        "activation_generation": max(
            1, int(sub_meta["activation_generation"] or sub_meta["mutation_generation"] or 1)
        ),
        "activated_at": str(
            effective_at or (sub_meta["updated_at"] or completed_at).isoformat()
        ),
        "lineage": lineage,
    }
    post_policy_body = sub_meta["locked_post_submit_checker_policy_body"]
    target_post_policy_json = (
        json.dumps(post_policy_body, separators=(",", ":"), sort_keys=True)
        if not isinstance(post_policy_body, str)
        else post_policy_body
    )
    reward_selection = sub_meta["reward_selection_facts"]
    if isinstance(reward_selection, str):
        reward_selection = json.loads(reward_selection)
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
        "candidate": {
            "prior": snap,
            "target": snap,
            "prior_reward_selection": reward_selection,
            "target_reward_selection": reward_selection,
            "target_post_policy_json": target_post_policy_json,
            "max_revision_rounds": max_rounds,
            "revision_deadline_hours": deadline_hours,
            "target_max_revision_rounds": max_rounds,
        },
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


async def expire_due_human_revisions(
    session: AsyncSession,
    *,
    batch_size: int = 100,
) -> int:
    """Expire overdue human-review needs_revision windows atomically in canonical lock order."""
    now = await session.scalar(select(func.clock_timestamp()))
    assert now is not None
    candidates = (
        await session.execute(
            text(
                """
                SELECT p.id, p.project_id, p.task_id, p.assignment_id, p.contributor_id,
                       p.submission_id, p.source_review_id, p.preparation_sha256,
                       p.deadline_at, p.authorization_decision_id, p.audit_event_id
                FROM public.task_revision_preparations p
                JOIN public.workstream_tasks t ON t.id = p.task_id
                JOIN public.task_assignments a ON a.id = p.assignment_id
                WHERE p.source_kind = 'human_review'
                  AND p.deadline_at IS NOT NULL
                  AND p.deadline_at <= :now
                  AND t.status = 'needs_revision'
                  AND a.status = 'active'
                  AND a.released_at IS NULL
                  AND NOT EXISTS (
                      SELECT 1 FROM public.task_revision_expirations e
                      WHERE e.source_review_id = p.source_review_id
                  )
                  AND NOT EXISTS (
                      SELECT 1 FROM public.task_revision_preparations child
                      WHERE child.predecessor_id = p.id
                  )
                  AND NOT EXISTS (
                      SELECT 1 FROM public.submissions later
                      WHERE later.task_id = p.task_id
                        AND later.version > p.source_submission_version
                  )
                  AND t.active_submission_operation_id IS NULL
                ORDER BY p.deadline_at ASC, p.id ASC
                LIMIT :limit
                """
            ),
            {"now": now, "limit": batch_size},
        )
    ).mappings().all()
    expired_count = 0
    for row in candidates:
        try:
            async with session.begin_nested():
                if await _expire_one_human_revision(session, row):
                    expired_count += 1
        except SQLAlchemyError:
            logger.exception(
                "Skipping failing human-review revision expiry candidate",
                extra={"preparation_id": str(row["id"]), "task_id": str(row["task_id"])},
            )
    return expired_count


async def _expire_one_human_revision(session: AsyncSession, row) -> bool:
    """Expire one overdue human-review preparation inside the caller's savepoint."""
    if True:
        # Canonical lock order: Task -> Assignment -> Submission -> Preparation.
        task_row = (
            await session.execute(
                text(
                    "SELECT status, assigned_to, active_submission_operation_id "
                    "FROM public.workstream_tasks WHERE id = :id FOR UPDATE SKIP LOCKED"
                ),
                {"id": str(row["task_id"])},
            )
        ).mappings().first()
        if (
            task_row is None
            or task_row["status"] != "needs_revision"
            or str(task_row["assigned_to"]) != str(row["contributor_id"])
            or task_row["active_submission_operation_id"] is not None
        ):
            return False
        assign_row = (
            await session.execute(
                text(
                    "SELECT status, released_at FROM public.task_assignments "
                    "WHERE id = :id FOR UPDATE"
                ),
                {"id": str(row["assignment_id"])},
            )
        ).mappings().first()
        if assign_row is None or assign_row["status"] != "active" or assign_row["released_at"] is not None:
            return False
        latest_sub = (
            await session.execute(
                text(
                    "SELECT id FROM public.submissions WHERE task_id = :task_id "
                    "ORDER BY version DESC LIMIT 1 FOR UPDATE"
                ),
                {"task_id": str(row["task_id"])},
            )
        ).mappings().first()
        if latest_sub is None or str(latest_sub["id"]) != str(row["submission_id"]):
            return False
        existing_exp = await session.scalar(
            text(
                "SELECT id FROM public.task_revision_expirations "
                "WHERE source_review_id = :review_id"
            ),
            {"review_id": row["source_review_id"]},
        )
        if existing_exp is not None:
            return False
        successor_prep = await session.scalar(
            text(
                "SELECT id FROM public.task_revision_preparations "
                "WHERE predecessor_id = :prep_id LIMIT 1"
            ),
            {"prep_id": row["id"]},
        )
        if successor_prep is not None:
            return False
        expired_at = await session.scalar(select(func.clock_timestamp()))
        assert expired_at is not None
        if expired_at < row["deadline_at"]:
            return False

        expiration_id = new_record_id()
        outcome_event_id = new_record_id()
        event_payload = {
            "project_id": str(row["project_id"]),
            "task_id": str(row["task_id"]),
            "assignment_id": str(row["assignment_id"]),
            "contributor_id": str(row["contributor_id"]),
            "source_submission_id": str(row["submission_id"]),
            "source_kind": "human_review",
            "source_review_id": str(row["source_review_id"]),
            "expiration_receipt_id": str(expiration_id),
            "deadline_at": row["deadline_at"].isoformat(),
            "expired_at": expired_at.isoformat(),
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
                    :event_id, 'TaskRevisionExpired', 1, 'task',
                    :task_id, :project_id, :correlation_id,
                    :idempotency_key, CAST(:payload AS jsonb), :payload_digest
                )
                """
            ),
            {
                "event_id": outcome_event_id,
                "task_id": str(row["task_id"]),
                "project_id": str(row["project_id"]),
                "correlation_id": str(row["source_review_id"]),
                "idempotency_key": f"task.revision.expired:human_review:{row['source_review_id']}",
                "payload": json.dumps(event_payload, separators=(",", ":"), sort_keys=True),
                "payload_digest": event_digest,
            },
        )
        await session.execute(
            text(
                """
                INSERT INTO public.task_revision_expirations (
                    id, project_id, task_id, assignment_id, contributor_id,
                    source_submission_id, routing_manifest_id,
                    source_kind, source_review_id,
                    root_preparation_id, root_preparation_sha256,
                    head_preparation_id, head_preparation_sha256,
                    deadline_at, expired_at,
                    delivery_event_id, outcome_event_id,
                    authorization_decision_id, authority_context,
                    audit_event_id, creation_xid
                ) VALUES (
                    :id, :project_id, :task_id, :assignment_id, :contributor_id,
                    :submission_id, NULL,
                    'human_review', :review_id,
                    :prep_id, :prep_sha,
                    :prep_id, :prep_sha,
                    :deadline_at, :expired_at,
                    NULL, :outcome_event_id,
                    :auth_id, CAST(:authority_context AS jsonb),
                    :audit_id, pg_current_xact_id()::text
                )
                """
            ),
            {
                "id": expiration_id,
                "project_id": str(row["project_id"]),
                "task_id": str(row["task_id"]),
                "assignment_id": str(row["assignment_id"]),
                "contributor_id": str(row["contributor_id"]),
                "submission_id": str(row["submission_id"]),
                "review_id": row["source_review_id"],
                "prep_id": row["id"],
                "prep_sha": str(row["preparation_sha256"]),
                "deadline_at": row["deadline_at"],
                "expired_at": expired_at,
                "outcome_event_id": outcome_event_id,
                "auth_id": str(row["authorization_decision_id"]),
                "authority_context": json.dumps(
                    {
                        "source_kind": "human_review",
                        "source_review_id": str(row["source_review_id"]),
                        "preparation_id": str(row["id"]),
                    },
                    separators=(",", ":"),
                    sort_keys=True,
                ),
                "audit_id": str(row["audit_event_id"]),
            },
        )
        await session.execute(
            text(
                "UPDATE public.submissions "
                "SET attempt_status = 'rejected', status_reason = 'revision_deadline_expired' "
                "WHERE id = :id"
            ),
            {"id": str(row["submission_id"])},
        )
        await session.execute(
            text(
                "UPDATE public.task_assignments "
                "SET status = 'revision_expired', released_at = :at WHERE id = :id"
            ),
            {"at": expired_at, "id": str(row["assignment_id"])},
        )
        await session.execute(
            text(
                "UPDATE public.workstream_tasks "
                "SET status = 'ready', assigned_to = NULL WHERE id = :id"
            ),
            {"id": str(row["task_id"])},
        )
        return True
    return False
