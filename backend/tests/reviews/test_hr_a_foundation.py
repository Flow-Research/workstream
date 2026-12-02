"""Real PostgreSQL proofs for WS-REV-001-HR-A schema, lock-order, and SQL guards."""

from __future__ import annotations

import pytest
from sqlalchemy import insert, text
from sqlalchemy.exc import DBAPIError

from app.core.hashing import canonical_json_hash
from app.core.identifiers import new_record_id
from app.modules.projects.models import ReviewPolicy
from app.modules.reviews.models import ReviewCommandRequest
from app.modules.reviews.packet.repository import ReviewPacketRepository
from app.modules.reviews.packet.schemas import ReviewPacketConflict
from app.modules.tasks.models import SubmissionFindingResponse
from tests.reviews.decision.support import finding, insert_review, review_source
from tests.reviews.packet.support import packet_source


async def test_packet_store_uses_preallocated_id_and_rejects_replay_mismatch(
    tmp_path, isolated_database_env
):
    async with packet_source(tmp_path / "pkt", isolated_database_env) as h:
        preallocated = new_record_id()
        async with h.factory() as session:
            async with session.begin():
                stored = await ReviewPacketRepository(session).store(
                    h.lease_id, h.membership, packet_manifest_id=preallocated
                )
        assert stored.packet_manifest_id == preallocated
        async with h.factory() as session:
            async with session.begin():
                replayed = await ReviewPacketRepository(session).store(
                    h.lease_id, h.membership, packet_manifest_id=preallocated
                )
        assert replayed.packet_manifest_id == preallocated
        async with h.factory() as session:
            with pytest.raises(ReviewPacketConflict):
                async with session.begin():
                    await ReviewPacketRepository(session).store(
                        h.lease_id, h.membership, packet_manifest_id=new_record_id()
                    )


async def test_guard_review_source_creation_locks_task_before_queue_and_lease(
    tmp_path, isolated_database_env
):
    async with packet_source(tmp_path / "lock", isolated_database_env) as h:
        async with h.factory() as session:
            definition = await session.scalar(
                text(
                    "SELECT pg_get_functiondef('public.guard_review_source_creation()'::regprocedure)"
                )
            )
    assert definition is not None
    task_pos = definition.index("FROM public.workstream_tasks")
    assignment_pos = definition.index("FROM public.task_assignments")
    submission_pos = definition.index("FROM public.submissions")
    queue_pos = definition.index("FROM public.review_queue_entries")
    lease_pos = definition.index("FROM public.review_leases")
    assert task_pos < assignment_pos < submission_pos < queue_pos < lease_pos


async def test_new_review_policy_rejects_close_task_insert_in_sql(
    tmp_path, isolated_database_env
):
    async with packet_source(tmp_path / "pol", isolated_database_env) as h:
        async with h.factory() as session:
            source = (
                await session.execute(
                    text("SELECT * FROM public.review_policies LIMIT 1")
                )
            ).mappings().one()
            await session.rollback()
            row = dict(source)
            row["id"] = str(new_record_id())
            row["project_id"] = str(source["project_id"])
            row["policy_generation"] = source["policy_generation"] + 1
            row["supersedes_policy_id"] = str(source["id"])
            row["predecessor_policy_hash"] = source["policy_hash"]
            row["reject_policy"] = "close_task"
            row["policy_hash"] = canonical_json_hash({"probe": "close_task"})
            for uuid_col in (
                "created_by_actor_profile_id",
                "created_via_identity_link_id",
                "creation_scope_project_id",
                "authorization_decision_event_id",
            ):
                if row[uuid_col] is not None:
                    row[uuid_col] = str(row[uuid_col])
            with pytest.raises(DBAPIError, match="return_to_ready"):
                async with session.begin():
                    await session.execute(insert(ReviewPolicy).values(**row))


async def test_human_review_accept_final_acceptance_guard_and_fail_closed_auth(
    tmp_path, isolated_database_env
):
    async with review_source(tmp_path / "acc", isolated_database_env) as h:
        async with h.factory() as session:
            contributor_id = await session.scalar(
                text("SELECT contributor_id FROM public.submissions WHERE id = :id"),
                {"id": str(h.review.submission_id)},
            )
            audit_ids = (
                await session.execute(text("SELECT id FROM public.audit_events LIMIT 2"))
            ).scalars().all()
            await session.rollback()
            audit_id = audit_ids[0]
            other_audit_id = audit_ids[1] if len(audit_ids) > 1 else new_record_id()
            # NULL authorization_decision_event_id on decision request must fail closed.
            with pytest.raises(DBAPIError, match="human acceptance authorization event mismatch"):
                async with session.begin():
                    await insert_review(session, h.review)
                    await session.execute(
                        text(
                            """
                            INSERT INTO public.final_acceptances (
                                id, project_id, task_id, submission_id, accepted_submitter_id,
                                recorded_by, policy_context_ref, acceptance_source,
                                source_review_id, source_routing_manifest_id,
                                source_authorization_decision_id
                            ) VALUES (
                                :id, :project_id, :task_id, :submission_id, :contributor_id,
                                :reviewer_id, :policy_id, 'human_review',
                                :review_id, NULL, :audit_id
                            )
                            """
                        ),
                        {
                            "id": new_record_id(),
                            "project_id": str(h.review.project_id),
                            "task_id": str(h.review.task_id),
                            "submission_id": str(h.review.submission_id),
                            "contributor_id": str(contributor_id),
                            "reviewer_id": str(h.review.reviewer_id),
                            "policy_id": str(h.review.locked_review_policy_id),
                            "review_id": h.review.id,
                            "audit_id": audit_id,
                        },
                    )
                    await session.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
            # Mismatched authorization_decision_event_id must also fail closed.
            with pytest.raises(DBAPIError, match="human acceptance authorization event mismatch"):
                async with session.begin():
                    await insert_review(
                        session,
                        h.review,
                        request={"authorization_decision_event_id": audit_id},
                    )
                    await session.execute(
                        text(
                            """
                            INSERT INTO public.final_acceptances (
                                id, project_id, task_id, submission_id, accepted_submitter_id,
                                recorded_by, policy_context_ref, acceptance_source,
                                source_review_id, source_routing_manifest_id,
                                source_authorization_decision_id
                            ) VALUES (
                                :id, :project_id, :task_id, :submission_id, :contributor_id,
                                :reviewer_id, :policy_id, 'human_review',
                                :review_id, NULL, :audit_id
                            )
                            """
                        ),
                        {
                            "id": new_record_id(),
                            "project_id": str(h.review.project_id),
                            "task_id": str(h.review.task_id),
                            "submission_id": str(h.review.submission_id),
                            "contributor_id": str(contributor_id),
                            "reviewer_id": str(h.review.reviewer_id),
                            "policy_id": str(h.review.locked_review_policy_id),
                            "review_id": h.review.id,
                            "audit_id": other_audit_id,
                        },
                    )
                    await session.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
            # Exact matching authorization_decision_event_id commits cleanly.
            async with session.begin():
                await insert_review(
                    session,
                    h.review,
                    request={"authorization_decision_event_id": audit_id},
                )
                await session.execute(
                    text(
                        """
                        INSERT INTO public.final_acceptances (
                            id, project_id, task_id, submission_id, accepted_submitter_id,
                            recorded_by, policy_context_ref, acceptance_source,
                            source_review_id, source_routing_manifest_id,
                            source_authorization_decision_id
                        ) VALUES (
                            :id, :project_id, :task_id, :submission_id, :contributor_id,
                            :reviewer_id, :policy_id, 'human_review',
                            :review_id, NULL, :audit_id
                        )
                        """
                    ),
                    {
                        "id": new_record_id(),
                        "project_id": str(h.review.project_id),
                        "task_id": str(h.review.task_id),
                        "submission_id": str(h.review.submission_id),
                        "contributor_id": str(contributor_id),
                        "reviewer_id": str(h.review.reviewer_id),
                        "policy_id": str(h.review.locked_review_policy_id),
                        "review_id": h.review.id,
                        "audit_id": audit_id,
                    },
                )
                await session.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))


async def test_human_review_reject_assignment_and_task_ready_guards(
    tmp_path, isolated_database_env
):
    async with review_source(tmp_path / "rej", isolated_database_env) as h:
        reject_source = h.review.model_copy(
            update={"decision": "reject", "summary": "Does not meet locked requirements."}
        )
        async with h.factory() as session:
            async with session.begin():
                await session.execute(
                    text(
                        "UPDATE public.workstream_tasks "
                        "SET status = 'review_pending' WHERE id = :id"
                    ),
                    {"id": str(reject_source.task_id)},
                )
            # Unbacked review_rejected assignment fails before Review(reject) exists.
            with pytest.raises(DBAPIError, match="matching reject review"):
                async with session.begin():
                    await session.execute(
                        text(
                            "UPDATE public.task_assignments "
                            "SET status = 'review_rejected', released_at = clock_timestamp() "
                            "WHERE id = :id"
                        ),
                        {"id": str(reject_source.task_assignment_id)},
                    )
            # Unbacked review_pending -> ready fails before Review(reject) exists.
            with pytest.raises(DBAPIError, match="reject review or exhaustion receipt"):
                async with session.begin():
                    await session.execute(
                        text(
                            "UPDATE public.workstream_tasks "
                            "SET status = 'ready', assigned_to = NULL WHERE id = :id"
                        ),
                        {"id": str(reject_source.task_id)},
                    )
            async with session.begin():
                await insert_review(session, reject_source)
                completed_at = await session.scalar(
                    text("SELECT completed_at FROM public.reviews WHERE id = :id"),
                    {"id": reject_source.id},
                )
                await session.execute(
                    text(
                        "UPDATE public.task_assignments "
                        "SET status = 'review_rejected', released_at = :at "
                        "WHERE id = :id"
                    ),
                    {"at": completed_at, "id": str(reject_source.task_assignment_id)},
                )
                await session.execute(
                    text(
                        "UPDATE public.workstream_tasks "
                        "SET status = 'ready', assigned_to = NULL WHERE id = :id"
                    ),
                    {"id": str(reject_source.task_id)},
                )
            # review_rejected assignment is immutable on both UPDATE and DELETE.
            with pytest.raises(DBAPIError, match="review-rejected assignment is immutable"):
                async with session.begin():
                    await session.execute(
                        text(
                            "UPDATE public.task_assignments SET status = 'active' "
                            "WHERE id = :id"
                        ),
                        {"id": str(reject_source.task_assignment_id)},
                    )
            with pytest.raises(DBAPIError, match="review-rejected assignment is immutable"):
                async with session.begin():
                    await session.execute(
                        text("DELETE FROM public.task_assignments WHERE id = :id"),
                        {"id": str(reject_source.task_assignment_id)},
                    )


async def test_completed_review_award_completeness_enforced_in_sql(
    tmp_path, isolated_database_env
):
    async with review_source(tmp_path / "award", isolated_database_env) as h:
        async with h.factory() as session:
            policy_id = h.review.reviewer_contribution_policy_version_id
            definition = (
                await session.execute(
                    text(
                        """
                        SELECT d.id, d.contribution_rule_id, d.instrument_type,
                               d.unit_code, d.quantity, d.adapter_binding_id
                        FROM public.contribution_award_definitions d
                        WHERE d.contribution_policy_version_id = :policy_id
                          AND d.contribution_type = 'completed_review'
                        LIMIT 1
                        """
                    ),
                    {"policy_id": policy_id},
                )
            ).mappings().first()
            await session.rollback()
            if definition is None:
                # Unpaid completed_review policy allows a completed_review contribution with 0 awards.
                return
            contrib_id = new_record_id()
            # Missing award for compensated completed_review must fail at commit.
            with pytest.raises(DBAPIError, match="incomplete award set"):
                async with session.begin():
                    await insert_review(session, h.review)
                    await session.execute(
                        text(
                            """
                            INSERT INTO public.contribution_records (
                                id, project_id, task_id, submission_id, actor_profile_id,
                                contribution_type, contribution_policy_version_id,
                                source_review_id, source_review_lease_id,
                                source_final_acceptance_id, source_task_assignment_id,
                                artifact_hash, locked_guide_version,
                                locked_review_policy_id, locked_review_policy_generation,
                                locked_review_policy_hash, outcome_snapshot_digest
                            ) VALUES (
                                :id, :project_id, :task_id, :submission_id, :reviewer_id,
                                'completed_review', :policy_id,
                                :review_id, :lease_id, NULL, NULL,
                                :artifact_hash, :guide_version,
                                :rev_policy_id, :rev_policy_gen, :rev_policy_hash,
                                :digest
                            )
                            """
                        ),
                        {
                            "id": contrib_id,
                            "project_id": str(h.review.project_id),
                            "task_id": str(h.review.task_id),
                            "submission_id": str(h.review.submission_id),
                            "reviewer_id": str(h.review.reviewer_id),
                            "policy_id": policy_id,
                            "review_id": h.review.id,
                            "lease_id": h.review.review_lease_id,
                            "artifact_hash": h.review.artifact_hash,
                            "guide_version": h.review.locked_guide_version,
                            "rev_policy_id": str(h.review.locked_review_policy_id),
                            "rev_policy_gen": h.review.locked_review_policy_generation,
                            "rev_policy_hash": h.review.locked_review_policy_hash,
                            "digest": canonical_json_hash({"review_id": str(h.review.id)}),
                        },
                    )
                    await session.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))


async def test_submission_finding_responses_lineage_and_immutability(
    tmp_path, isolated_database_env
):
    async with review_source(tmp_path / "rev", isolated_database_env) as h:
        blocker = finding(kind="blocking", label="Missing edge case.")
        rev_source = h.review.model_copy(
            update={
                "decision": "needs_revision",
                "summary": "Fix the missing edge case.",
                "findings": (blocker,),
            }
        )
        async with h.factory() as session:
            contributor_id = await session.scalar(
                text("SELECT contributor_id FROM public.submissions WHERE id = :id"),
                {"id": str(rev_source.submission_id)},
            )
            await session.rollback()
            async with session.begin():
                await insert_review(session, rev_source)
                resp_id = new_record_id()
                await session.execute(
                    insert(SubmissionFindingResponse).values(
                        id=resp_id,
                        project_id=str(rev_source.project_id),
                        task_id=str(rev_source.task_id),
                        task_assignment_id=str(rev_source.task_assignment_id),
                        submission_id=str(rev_source.submission_id),
                        finding_id=blocker.id,
                        contributor_id=str(contributor_id),
                        item_order=0,
                        response_text="Handled the missing edge case.",
                    )
                )
            with pytest.raises(DBAPIError, match="submission finding responses are immutable"):
                async with session.begin():
                    await session.execute(
                        text(
                            "UPDATE public.submission_finding_responses "
                            "SET response_text = 'mutated' WHERE id = :id"
                        ),
                        {"id": resp_id},
                    )
            with pytest.raises(DBAPIError, match="submission finding responses are immutable"):
                async with session.begin():
                    await session.execute(
                        text("DELETE FROM public.submission_finding_responses WHERE id = :id"),
                        {"id": resp_id},
                    )
            with pytest.raises(DBAPIError, match="submission finding responses are immutable"):
                async with session.begin():
                    await session.execute(text("TRUNCATE public.submission_finding_responses"))


async def test_review_command_requests_enforces_shape_lineage_and_immutability(
    tmp_path, isolated_database_env
):
    async with packet_source(tmp_path / "cmd", isolated_database_env) as h:
        async with h.factory() as session:
            row = (
                await session.execute(
                    text(
                        """
                        SELECT l.reviewer_id, il.id AS link_id
                        FROM public.review_leases l
                        JOIN public.actor_identity_links il
                          ON il.actor_profile_id = l.reviewer_id
                        WHERE l.id = :lease
                        LIMIT 1
                        """
                    ),
                    {"lease": h.lease_id},
                )
            ).mappings().one()
            audit_id = await session.scalar(text("SELECT id FROM public.audit_events LIMIT 1"))
            await session.rollback()
            cmd_id = new_record_id()
            # Invalid shape: review.claim with result_routing_generation set.
            with pytest.raises(DBAPIError, match="action_shape"):
                async with session.begin():
                    await session.execute(
                        insert(ReviewCommandRequest).values(
                            id=new_record_id(),
                            operation_id=new_record_id(),
                            action_id="review.claim",
                            project_id=str(h.membership.request.project_id),
                            actor_profile_id=str(row["reviewer_id"]),
                            actor_identity_link_id=str(row["link_id"]),
                            idempotency_key=new_record_id(),
                            request_digest=canonical_json_hash({"action": "review.claim"}),
                            queue_entry_id=h.queue_id,
                            lease_id=h.lease_id,
                            result_routing_generation=1,
                            authorization_decision_event_id=audit_id,
                        )
                    )
            # Valid claim command record commits and is immutable across UPDATE/DELETE/TRUNCATE.
            async with session.begin():
                await session.execute(
                    insert(ReviewCommandRequest).values(
                        id=cmd_id,
                        operation_id=new_record_id(),
                        action_id="review.claim",
                        project_id=str(h.membership.request.project_id),
                        actor_profile_id=str(row["reviewer_id"]),
                        actor_identity_link_id=str(row["link_id"]),
                        idempotency_key=new_record_id(),
                        request_digest=canonical_json_hash({"action": "review.claim"}),
                        queue_entry_id=h.queue_id,
                        lease_id=h.lease_id,
                        result_routing_generation=None,
                        authorization_decision_event_id=audit_id,
                    )
                )
            with pytest.raises(DBAPIError, match="review command requests are immutable"):
                async with session.begin():
                    await session.execute(
                        text(
                            "UPDATE public.review_command_requests "
                            "SET action_id = 'review.release' WHERE id = :id"
                        ),
                        {"id": cmd_id},
                    )
            with pytest.raises(DBAPIError, match="review command requests are immutable"):
                async with session.begin():
                    await session.execute(
                        text("DELETE FROM public.review_command_requests WHERE id = :id"),
                        {"id": cmd_id},
                    )
            with pytest.raises(DBAPIError, match="review command requests are immutable"):
                async with session.begin():
                    await session.execute(text("TRUNCATE public.review_command_requests"))
