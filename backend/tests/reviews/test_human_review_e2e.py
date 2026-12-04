"""End-to-end real-PostgreSQL proofs for HR-C, HR-D, HR-E, and HR-F."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
import json
from uuid import UUID

import pytest
from sqlalchemy import text

from app.adapters.reviews import (
    expire_due_review_work,
    human_review_admission_handler,
    human_review_service,
    review_chain_reader,
    review_decision_service,
)
from app.core.hashing import canonical_json_hash
from app.core.identifiers import new_record_id
from app.main import create_app
from app.modules.artifacts.review_packet_service import (
    ReviewPacketRangeInvalid,
    parse_single_byte_range,
)
from app.modules.outbox.api import OutboxClaim, OutboxEventEnvelope
from app.modules.reviews.api.public import (
    ClientReviewFindingInput,
    ReviewDecisionRequestBody,
    ReviewDomainError,
)
from tests.authentication.fixtures import (
    auth_database_env as auth_database_env,
    clear_settings_cache as clear_settings_cache,
    rsa_signing_material as rsa_signing_material,
)
from tests.authorization.admin_access.fixtures import (
    admin_access as admin_access,
    signed_access as signed_access,
)
from tests.reviews.lifecycle.fixtures import (
    live_acceptance_lifecycle as live_acceptance_lifecycle,
)
from tests.tasks.post_submit_routing.outcome_support import (
    apply_outcome,
    authorized_routing_source,
)


async def _seed_reviewer(session, *, project_id: UUID) -> tuple[UUID, UUID, UUID]:
    """Grant the existing distinct human manager actor an active reviewer grant for the test."""
    from app.modules.authorization.models import ProjectRoleGrant, ProjectRoleQualificationSnapshot

    sample = (
        await session.execute(
            text(
                "SELECT granted_by_actor_profile_id, granted_by_admin_role_grant_id "
                "FROM public.project_role_grants WHERE project_id = :pid LIMIT 1"
            ),
            {"pid": str(project_id)},
        )
    ).mappings().one()
    sample_qual = (
        await session.execute(
            text(
                "SELECT skills_snapshot, reputation_snapshot "
                "FROM public.project_role_qualification_snapshots LIMIT 1"
            )
        )
    ).mappings().one()
    reviewer_id = UUID(str(sample["granted_by_actor_profile_id"]))
    manager_grant_id = UUID(str(sample["granted_by_admin_role_grant_id"]))
    link_id = await session.scalar(
        text(
            "SELECT id FROM public.actor_identity_links "
            "WHERE actor_profile_id = :aid LIMIT 1"
        ),
        {"aid": str(reviewer_id)},
    )
    auth_event_id = await session.scalar(
        text("SELECT id FROM public.audit_events WHERE project_id = :pid LIMIT 1"),
        {"pid": str(project_id)},
    )
    assert link_id is not None and auth_event_id is not None
    snapshot = ProjectRoleQualificationSnapshot(
        id=new_record_id(),
        project_id=str(project_id),
        actor_profile_id=str(reviewer_id),
        requested_role="reviewer",
        skills_snapshot=sample_qual["skills_snapshot"],
        reputation_snapshot=sample_qual["reputation_snapshot"],
        prior_project_work_refs=[],
        external_expertise_refs=[],
        captured_by_actor_profile_id=str(reviewer_id),
        captured_by_admin_role_grant_id=manager_grant_id,
    )
    session.add(snapshot)
    await session.flush()
    session.add(
        ProjectRoleGrant(
            id=new_record_id(),
            project_id=str(project_id),
            actor_profile_id=str(reviewer_id),
            role="reviewer",
            status="active",
            version=1,
            grant_method="manual",
            qualification_snapshot_id=snapshot.id,
            granted_by_actor_profile_id=str(reviewer_id),
            granted_by_admin_role_grant_id=manager_grant_id,
            grant_reason="E2E human review test grant",
        )
    )
    await session.flush()
    return reviewer_id, UUID(str(link_id)), UUID(str(auth_event_id))


async def _admit_and_claim(h) -> tuple[UUID, UUID, UUID, UUID, UUID]:
    """Run real POST routing -> HumanReviewAdmissionHandler -> reviewer offer -> claim."""
    async with h.factory() as session:
        async with session.begin():
            await apply_outcome(session, h, generation=None)
            reviewer_id, link_id, auth_event_id = await _seed_reviewer(
                session, project_id=h.request.project_id
            )

    # Deliver HumanReviewAdmissionRequested via the real outbox handler.
    async with h.factory() as session:
        ev = (
            await session.execute(
                text(
                    "SELECT event_id, event_type, event_version, aggregate_type, aggregate_id, "
                    "project_id, correlation_id, causation_event_id, idempotency_key, "
                    "payload::text AS payload_json, occurred_at "
                    "FROM public.outbox_events "
                    "WHERE event_type = 'HumanReviewAdmissionRequested' "
                    "AND aggregate_id = :sid LIMIT 1"
                ),
                {"sid": str(h.request.submission_id)},
            )
        ).mappings().one()
    now = datetime.now(UTC)
    envelope = OutboxEventEnvelope(
        claim=OutboxClaim(
            event_id=UUID(str(ev["event_id"])),
            project_id=UUID(str(ev["project_id"])),
            payload_digest=canonical_json_hash(json.loads(ev["payload_json"])),
            claim_generation=1,
            claim_owner="e2e-test",
            claimed_at=now,
            claim_expires_at=now + timedelta(minutes=5),
        ),
        event_type=ev["event_type"],
        event_version=ev["event_version"],
        aggregate_type=ev["aggregate_type"],
        aggregate_id=UUID(str(ev["aggregate_id"])),
        correlation_id=ev["correlation_id"],
        causation_event_id=(
            UUID(str(ev["causation_event_id"])) if ev["causation_event_id"] else None
        ),
        idempotency_key=ev["idempotency_key"],
        payload_json=ev["payload_json"],
        occurred_at=ev["occurred_at"],
    )
    handler = human_review_admission_handler(h.factory)
    outcome = await handler(envelope)
    assert outcome.value == "acknowledge"

    # Offer is visible in current_work.
    async with h.factory() as session:
        cur = await human_review_service(session).current_work(
            project_id=h.request.project_id, reviewer_profile_id=reviewer_id
        )
        assert cur.selection == "offer"
        assert cur.offer is not None
        queue_entry_id = cur.offer.queue_entry_id

    # Claim locks lease + immutable review packet.
    async with h.factory() as session:
        async with session.begin():
            lease_receipt, replayed = await human_review_service(session).claim(
                reviewer_profile_id=reviewer_id,
                identity_link_id=link_id,
                queue_entry_id=queue_entry_id,
                project_id=h.request.project_id,
                idempotency_key=new_record_id(),
                authorization_decision_event_id=auth_event_id,
            )
    assert not replayed
    return reviewer_id, link_id, auth_event_id, lease_receipt.lease_id, lease_receipt.packet_manifest_id


def test_parse_single_byte_range_handles_standard_clamping_and_invalid():
    assert parse_single_byte_range("bytes=0-9", 100) == (0, 9)
    assert parse_single_byte_range("bytes=50-500", 100) == (50, 99)
    with pytest.raises(ReviewPacketRangeInvalid):
        parse_single_byte_range("bytes=90-", 100)
    with pytest.raises(ReviewPacketRangeInvalid):
        parse_single_byte_range("bytes=-10", 100)
    with pytest.raises(ReviewPacketRangeInvalid):
        parse_single_byte_range("bytes=100-110", 100)
    with pytest.raises(ReviewPacketRangeInvalid):
        parse_single_byte_range("bytes=0-1,2-3", 100)


def test_public_review_routes_mounted_in_openapi():
    app = create_app()
    paths = app.openapi()["paths"]
    expected = {
        "/api/v1/reviews/current",
        "/api/v1/reviews/claim",
        "/api/v1/reviews/leases/{lease_id}/release",
        "/api/v1/reviews/queues/{queue_entry_id}/decline-preference",
        "/api/v1/reviews/leases/{lease_id}/context",
        "/api/v1/reviews/leases/{lease_id}/packet/submission",
        "/api/v1/reviews/leases/{lease_id}/packet/guide-items/{ingest_id}",
        "/api/v1/reviews/leases/{lease_id}/decision",
        "/api/v1/tasks/{task_id}/review-chain",
        "/api/v1/admin/projects/{project_id}/reviews/queue",
        "/api/v1/admin/reviews/leases/{lease_id}/force-release",
    }
    missing = expected - set(paths.keys())
    assert not missing, f"Missing OpenAPI review routes: {missing}"


@pytest.mark.usefixtures("live_acceptance_lifecycle")
async def test_human_review_accept_flow_records_both_contributions_and_replays(
    tmp_path, isolated_database_env
):
    """Full accept path: POST -> admission -> offer -> claim -> context -> accept -> both CON + replay + chain + LIVE readiness."""
    async with authorized_routing_source(
        tmp_path / "accept_e2e", isolated_database_env, human_review_required=True
    ) as h:
        reviewer_id, _link_id, auth_event_id, lease_id, packet_id = await _admit_and_claim(h)
        task_id = h.request.task_id
        project_id = h.request.project_id

        # 1. Context read succeeds for active lease holder.
        async with h.factory() as session:
            ctx = await human_review_service(session).get_context(
                lease_id=lease_id, reviewer_profile_id=reviewer_id
            )
            assert ctx.lease["lease_id"] == str(lease_id)
            assert ctx.task["task_id"] == str(task_id)
            assert ctx.submission["submission_id"] == str(h.request.submission_id)
            assert ctx.packet["packet_manifest_id"] == str(packet_id)

        # 2. Current work returns active_lease.
        async with h.factory() as session:
            current = await human_review_service(session).current_work(
                project_id=project_id, reviewer_profile_id=reviewer_id
            )
            assert current.selection == "active_lease"
            assert current.lease.lease_id == lease_id

        # 3. Submit accept decision.
        idem_key = new_record_id()
        body = ReviewDecisionRequestBody(
            decision="accept",
            summary="Work satisfies all guide criteria.",
            findings=[],
        )
        async with h.factory() as session:
            async with session.begin():
                gen = await session.scalar(
                    text("SELECT generation FROM public.joint_lifecycle_release_control LIMIT 1")
                )
                receipt, replayed = await review_decision_service(
                    session, feedback_email_enabled=True
                ).decide(
                    lease_id=lease_id,
                    reviewer_profile_id=reviewer_id,
                    idempotency_key=idem_key,
                    payload=body,
                    authorization_decision_event_id=auth_event_id,
                    expected_lifecycle_generation=int(gen or 0),
                )
        assert not replayed
        assert receipt.decision == "accept"
        assert receipt.reviewer_contribution_id is not None
        assert receipt.final_acceptance_id is not None
        assert receipt.submitter_contribution_id is not None
        assert receipt.task_status == "accepted"
        assert receipt.submission_outcome == "accepted"

        # 4. Exact idempotent replay returns identical receipt.
        async with h.factory() as session:
            async with session.begin():
                gen = await session.scalar(
                    text("SELECT generation FROM public.joint_lifecycle_release_control LIMIT 1")
                )
                replay_receipt, replayed2 = await review_decision_service(
                    session, feedback_email_enabled=True
                ).decide(
                    lease_id=lease_id,
                    reviewer_profile_id=reviewer_id,
                    idempotency_key=idem_key,
                    payload=body,
                    authorization_decision_event_id=auth_event_id,
                    expected_lifecycle_generation=int(gen or 0),
                )
        assert replayed2
        assert replay_receipt.review_id == receipt.review_id
        assert replay_receipt.final_acceptance_id == receipt.final_acceptance_id

        # 5. No feedback email emitted on accept.
        async with h.factory() as session:
            email_count = await session.scalar(
                text(
                    "SELECT count(*) FROM public.outbox_events "
                    "WHERE event_type = 'SubmissionFeedbackEmailRequested' "
                    "AND aggregate_id = :sid"
                ),
                {"sid": str(h.request.submission_id)},
            )
            assert int(email_count or 0) == 0

        # 6. Review chain returns the committed review.
        async with h.factory() as session:
            chain = await review_chain_reader(session).get_review_chain(
                task_id=task_id,
                project_id=project_id,
                caller_profile_id=reviewer_id,
                limit=20,
            )
            assert len(chain.items) == 1
            assert chain.items[0].review_id == receipt.review_id
            assert chain.items[0].decision == "accept"

        # 7. Verify committed human_review FinalAcceptance satisfies LIVE readiness query.
        async with h.factory() as session:
            unverified = await session.scalar(
                text(
                    "SELECT EXISTS (SELECT 1 FROM public.final_acceptances fa "
                    "WHERE fa.id = :fa_id AND (fa.acceptance_source <> 'human_review' "
                    "OR fa.source_review_id IS NULL OR fa.source_authorization_decision_id IS NULL))"
                ),
                {"fa_id": receipt.final_acceptance_id},
            )
            assert unverified is False


async def test_human_review_reject_returns_task_to_ready_with_no_email(
    tmp_path, isolated_database_env
):
    """Reject path: reviewer CON committed, submission human_review_rejected, assignment review_rejected, task ready, NO email."""
    async with authorized_routing_source(
        tmp_path / "reject_e2e", isolated_database_env, human_review_required=True
    ) as h:
        reviewer_id, _link_id, auth_event_id, lease_id, _packet_id = await _admit_and_claim(h)
        body = ReviewDecisionRequestBody(
            decision="reject",
            summary="Submission does not address the task specification.",
            findings=[
                ClientReviewFindingInput(
                    finding_kind="blocking",
                    area="correctness",
                    issue="Submitted archive solves a different problem.",
                    required_fix="Implement the exact task specification.",
                )
            ],
        )
        async with h.factory() as session:
            async with session.begin():
                gen = await session.scalar(
                    text("SELECT generation FROM public.joint_lifecycle_release_control LIMIT 1")
                )
                receipt, replayed = await review_decision_service(
                    session, feedback_email_enabled=True
                ).decide(
                    lease_id=lease_id,
                    reviewer_profile_id=reviewer_id,
                    idempotency_key=new_record_id(),
                    payload=body,
                    authorization_decision_event_id=auth_event_id,
                    expected_lifecycle_generation=int(gen or 0),
                )
        assert not replayed
        assert receipt.decision == "reject"
        assert receipt.reviewer_contribution_id is not None
        assert receipt.final_acceptance_id is None
        assert receipt.submission_outcome == "rejected"
        assert receipt.submission_reason == "human_review_rejected"
        assert receipt.assignment_status == "review_rejected"
        assert receipt.task_status == "ready"

        async with h.factory() as session:
            email_count = await session.scalar(
                text(
                    "SELECT count(*) FROM public.outbox_events "
                    "WHERE event_type = 'SubmissionFeedbackEmailRequested' "
                    "AND aggregate_id = :sid"
                ),
                {"sid": str(h.request.submission_id)},
            )
            assert int(email_count or 0) == 0
            released_ok = await session.scalar(
                text(
                    "SELECT public.task_revision_released_assignment_current(:aid, :sid)"
                ),
                {"aid": str(h.request.assignment_id), "sid": str(h.request.submission_id)},
            )
            assert released_ok is True


async def _extra_audit_events(factory, exclude_id: UUID, limit: int) -> list[UUID]:
    async with factory() as session:
        rows = (
            await session.execute(
                text(
                    "SELECT id FROM public.audit_events "
                    "WHERE id <> :used ORDER BY created_at DESC LIMIT :lim"
                ),
                {"used": str(exclude_id), "lim": limit},
            )
        ).scalars().all()
        await session.rollback()
    return [UUID(str(r)) for r in rows]


async def _reclaim_lease(h, *, reviewer_id: UUID, link_id: UUID, queue_id: UUID, auth_id: UUID):
    async with h.factory() as session:
        async with session.begin():
            lease, _ = await human_review_service(session).claim(
                reviewer_profile_id=reviewer_id,
                identity_link_id=link_id,
                queue_entry_id=queue_id,
                project_id=h.request.project_id,
                idempotency_key=new_record_id(),
                authorization_decision_event_id=auth_id,
            )
    return lease


async def _submit_decision(
    h, *, lease_id: UUID, reviewer_id: UUID, auth_id: UUID, body: ReviewDecisionRequestBody,
    idempotency_key: UUID | None = None, feedback_email_enabled: bool = True,
):
    async with h.factory() as session:
        async with session.begin():
            gen = await session.scalar(
                text("SELECT generation FROM public.joint_lifecycle_release_control LIMIT 1")
            )
            return await review_decision_service(
                session, feedback_email_enabled=feedback_email_enabled
            ).decide(
                lease_id=lease_id,
                reviewer_profile_id=reviewer_id,
                idempotency_key=idempotency_key or new_record_id(),
                payload=body,
                authorization_decision_event_id=auth_id,
                expected_lifecycle_generation=int(gen or 0),
            )


async def test_human_review_needs_revision_emits_branded_email_and_release_requeues(
    tmp_path, isolated_database_env
):
    """Voluntary release re-queues cleanly; re-claim + needs_revision below cap emits branded email."""
    async with authorized_routing_source(
        tmp_path / "rev_open", isolated_database_env, human_review_required=True
    ) as h:
        reviewer_id, link_id, auth_event_id, lease_id, _packet_id = await _admit_and_claim(h)
        release_auth_id, reclaim_auth_id, decide_auth_id = await _extra_audit_events(
            h.factory, auth_event_id, 3
        )

        async with h.factory() as session:
            async with session.begin():
                rel, replayed = await human_review_service(session).release(
                    lease_id=lease_id,
                    reviewer_profile_id=reviewer_id,
                    identity_link_id=link_id,
                    reason="Stepping away temporarily",
                    idempotency_key=new_record_id(),
                    authorization_decision_event_id=release_auth_id,
                )
        assert not replayed and rel.status == "released"
        async with h.factory() as session:
            with pytest.raises(ReviewDomainError) as exc_info:
                await human_review_service(session).get_context(
                    lease_id=lease_id, reviewer_profile_id=reviewer_id
                )
            assert exc_info.value.status_code == 409

        async with h.factory() as session:
            async with session.begin():
                sweep = await expire_due_review_work(session)
        assert sweep["expired_leases"] == 0

        async with h.factory() as session:
            cur2 = await human_review_service(session).current_work(
                project_id=h.request.project_id, reviewer_profile_id=reviewer_id
            )
            assert cur2.selection == "offer" and cur2.offer is not None
            reclaim_queue_id = cur2.offer.queue_entry_id
        lease2 = await _reclaim_lease(
            h, reviewer_id=reviewer_id, link_id=link_id,
            queue_id=reclaim_queue_id, auth_id=reclaim_auth_id,
        )
        body = ReviewDecisionRequestBody(
            decision="needs_revision",
            summary="Missing unit test for edge case.",
            findings=[
                ClientReviewFindingInput(
                    finding_kind="blocking",
                    area="completeness",
                    issue="Missing edge-case test for empty payload handling.",
                    required_fix="Add a unit test covering empty payload handling.",
                )
            ],
        )
        receipt, _ = await _submit_decision(
            h, lease_id=lease2.lease_id, reviewer_id=reviewer_id,
            auth_id=decide_auth_id, body=body,
        )
        assert receipt.decision == "needs_revision"
        assert receipt.submission_outcome == "needs_revision"
        assert receipt.task_status == "needs_revision"
        assert receipt.revision is not None and receipt.revision.disposition == "ready"
        assert receipt.revision.preparation_id is not None

        async with h.factory() as session:
            prep_row = (
                await session.execute(
                    text(
                        "SELECT id, preparation_sha256 FROM public.task_revision_preparations "
                        "WHERE source_kind = 'human_review' AND source_review_id = :rid"
                    ),
                    {"rid": receipt.review_id},
                )
            ).mappings().one()
            assert UUID(str(prep_row["id"])) == receipt.revision.preparation_id
            assert prep_row["preparation_sha256"] == receipt.revision.preparation_sha256
            row = (
                await session.execute(
                    text(
                        "SELECT payload::text AS payload_json FROM public.outbox_events "
                        "WHERE event_type = 'SubmissionFeedbackEmailRequested' AND aggregate_id = :sid"
                    ),
                    {"sid": str(h.request.submission_id)},
                )
            ).mappings().one()
            payload = json.loads(row["payload_json"])
            assert payload["source"] == "human_review" and payload["outcome"] == "needs_revision"


async def test_human_review_guards_force_release_and_expiry(
    tmp_path, isolated_database_env, monkeypatch
) -> None:
    """Prove cross-project concealment, Operator force_release, self-review guard, and overdue expiry."""
    async with authorized_routing_source(
        tmp_path / "rev_inv", isolated_database_env, human_review_required=True,
    ) as h:
        reviewer_id, link_id, auth_event_id, lease1_id, _ = await _admit_and_claim(h)
        claim_auth_1, claim_auth_2, force_auth = await _extra_audit_events(
            h.factory, auth_event_id, 3
        )
        async with h.factory() as session:
            sub_contributor = await session.scalar(
                text("SELECT contributor_id FROM public.submissions WHERE id = :sid"),
                {"sid": str(h.request.submission_id)},
            )
            other = await human_review_service(session).current_work(
                project_id=new_record_id(), reviewer_profile_id=reviewer_id,
            )
            assert other.selection == "none"
            admin_page = await human_review_service(session).list_admin_queue(
                project_id=h.request.project_id, limit=50
            )
            assert len(admin_page.items) == 1
            queue_id = admin_page.items[0].queue_entry_id

        async with h.factory() as session:
            async with session.begin():
                forced, _ = await human_review_service(session).release(
                    lease_id=lease1_id, reviewer_profile_id=reviewer_id, identity_link_id=link_id,
                    reason="Operator handoff test", idempotency_key=new_record_id(),
                    authorization_decision_event_id=force_auth, force=True,
                )
        assert forced.status == "revoked" and forced.close_reason == "admin_override"

        async with h.factory() as session:
            self_cur = await human_review_service(session).current_work(
                project_id=h.request.project_id, reviewer_profile_id=UUID(str(sub_contributor)),
            )
            assert self_cur.selection == "none"
        async with h.factory() as session:
            async with session.begin():
                with pytest.raises(ReviewDomainError) as self_exc:
                    await human_review_service(session).claim(
                        reviewer_profile_id=UUID(str(sub_contributor)), identity_link_id=link_id,
                        queue_entry_id=queue_id, project_id=h.request.project_id,
                        idempotency_key=new_record_id(), authorization_decision_event_id=claim_auth_1,
                    )
                assert self_exc.value.code == "review_offer_changed"

        lease2 = await _reclaim_lease(
            h, reviewer_id=reviewer_id, link_id=link_id, queue_id=queue_id, auth_id=claim_auth_2,
        )
        from app.modules.reviews.service import HumanReviewService

        future_now = lease2.expires_at + timedelta(seconds=5)

        async def _future_db_now(_self):
            return future_now

        with monkeypatch.context() as mp:
            mp.setattr(HumanReviewService, "_db_now", _future_db_now)
            async with h.factory() as session:
                async with session.begin():
                    sweep = await expire_due_review_work(session)
        assert sweep["expired_leases"] == 1


async def test_human_review_cap_exhaustion_and_idempotency_conflict(
    tmp_path, isolated_database_env
) -> None:
    """Prove human revision cap exhaustion emits zero emails and idempotency key conflict fails."""
    async with authorized_routing_source(
        tmp_path / "rev_cap", isolated_database_env,
        human_review_required=True, max_revision_rounds=0,
    ) as h:
        reviewer_id, _link_id, auth_event_id, lease_id, _ = await _admit_and_claim(h)
        (decide_auth,) = await _extra_audit_events(h.factory, auth_event_id, 1)
        decide_key = new_record_id()
        body = ReviewDecisionRequestBody(
            decision="needs_revision",
            summary="Still missing required proof at cap.",
            findings=[
                ClientReviewFindingInput(
                    finding_kind="blocking",
                    area="correctness",
                    issue="Proof remains incomplete after final round.",
                    required_fix="Provide complete proof.",
                )
            ],
        )
        receipt, _ = await _submit_decision(
            h, lease_id=lease_id, reviewer_id=reviewer_id,
            auth_id=decide_auth, body=body, idempotency_key=decide_key,
        )
        assert receipt.decision == "needs_revision"
        assert receipt.task_status == "ready"
        assert receipt.assignment_status == "revision_exhausted"
        assert receipt.submission_outcome == "rejected"
        assert receipt.submission_reason == "revision_limit_reached"
        assert receipt.revision is not None and receipt.revision.disposition == "exhausted"
        assert receipt.revision.exhaustion_id is not None

        async with h.factory() as session:
            exh_count = await session.scalar(
                text(
                    "SELECT count(*) FROM public.task_revision_exhaustions "
                    "WHERE source_kind = 'human_review' AND source_review_id = :rid"
                ),
                {"rid": str(receipt.review_id)},
            )
            assert exh_count == 1
            email_count = await session.scalar(
                text(
                    "SELECT count(*) FROM public.outbox_events "
                    "WHERE event_type = 'SubmissionFeedbackEmailRequested' AND aggregate_id = :sid"
                ),
                {"sid": str(h.request.submission_id)},
            )
            assert email_count == 0
            released_ok = await session.scalar(
                text(
                    "SELECT public.task_revision_released_assignment_current(:aid, :sid)"
                ),
                {"aid": str(h.request.assignment_id), "sid": str(h.request.submission_id)},
            )
            assert released_ok is True

        with pytest.raises(ReviewDomainError) as conflict_exc:
            await _submit_decision(
                h, lease_id=lease_id, reviewer_id=reviewer_id, auth_id=decide_auth,
                idempotency_key=decide_key, feedback_email_enabled=False,
                body=ReviewDecisionRequestBody(
                    decision="accept", summary="Different decision on same key."
                ),
            )
        assert conflict_exc.value.code == "idempotency_conflict"


async def _fast_forward_human_revision_deadline(factory, preparation_id) -> None:
    """Move a human-review preparation deadline into the past for expiry E2E proof."""
    async with factory() as session:
        async with session.begin():
            await session.execute(
                text(
                    "ALTER TABLE public.task_revision_preparations "
                    "DISABLE TRIGGER revision_preparation_immutable"
                )
            )
            await session.execute(
                text(
                    "UPDATE public.task_revision_preparations "
                    "SET requested_at = clock_timestamp() - interval '2 hours', "
                    "    deadline_at = clock_timestamp() - interval '1 hour' "
                    "WHERE id = :pid"
                ),
                {"pid": str(preparation_id)},
            )
            await session.execute(
                text(
                    "ALTER TABLE public.task_revision_preparations "
                    "ENABLE TRIGGER revision_preparation_immutable"
                )
            )


async def test_human_review_resubmission_context_and_deadline_expiry(
    tmp_path, isolated_database_env
):
    """Human needs_revision unlocks contributor v2 submission context and expires back to ready."""
    from app.adapters.reviews import expire_due_review_work
    from app.adapters.tasks import task_submission_context_port
    from app.modules.tasks.api.submission_context import TaskSubmissionContextRequest

    async with authorized_routing_source(
        tmp_path / "human_rev_e2e", isolated_database_env, human_review_required=True
    ) as h:
        reviewer_id, _link_id, auth_event_id, lease_id, _packet_id = await _admit_and_claim(h)
        body = ReviewDecisionRequestBody(
            decision="needs_revision",
            summary="Address blocking issue and resubmit.",
            findings=[
                ClientReviewFindingInput(
                    finding_kind="blocking",
                    area="correctness",
                    issue="Missing error check.",
                    required_fix="Add explicit error handling.",
                )
            ],
        )
        receipt, _ = await _submit_decision(
            h, lease_id=lease_id, reviewer_id=reviewer_id, auth_id=auth_event_id, body=body,
        )
        assert receipt.decision == "needs_revision"
        assert receipt.task_status == "needs_revision"
        assert receipt.revision is not None and receipt.revision.disposition == "ready"

        # 1. Contributor v2 lock_submission_context and read_task_revisions succeed with human_review preparation.
        async with h.factory() as session:
            async with session.begin():
                from app.modules.tasks.revision.service import RevisionSource, read_task_revisions

                contributor_id = UUID(
                    str(
                        await session.scalar(
                            text("SELECT contributor_id FROM public.submissions WHERE id = :sid"),
                            {"sid": str(h.request.submission_id)},
                        )
                    )
                )
                ctx = await task_submission_context_port(session).lock_submission_context(
                    TaskSubmissionContextRequest(
                        task_id=h.request.task_id,
                        assignment_id=h.request.assignment_id,
                        contributor_id=contributor_id,
                        select_predecessor=True,
                    )
                )
                assert ctx.status == "needs_revision"
                assert ctx.predecessor is not None
                assert ctx.predecessor.submission_id == h.request.submission_id
                assert ctx.revision_context is not None
                assert ctx.revision_context.disposition == "ready"
                revs = await read_task_revisions(
                    session,
                    (RevisionSource(task_id=str(h.request.task_id), assignment_id=str(h.request.assignment_id)),),
                )
                assert str(h.request.assignment_id) in revs
                assert revs[str(h.request.assignment_id)].disposition == "ready"

        # 2. Fast-forward preparation deadline and verify periodic sweep expires it cleanly.
        await _fast_forward_human_revision_deadline(h.factory, receipt.revision.preparation_id)

        async with h.factory() as session:
            async with session.begin():
                expired = await expire_due_review_work(session)
                assert expired["expired_human_revisions"] == 1

        async with h.factory() as session:
            row = (
                await session.execute(
                    text(
                        "SELECT t.status AS t_status, t.assigned_to, a.status AS a_status, "
                        "s.attempt_status, s.status_reason, "
                        "public.task_revision_released_assignment_current(a.id, s.id) AS released_ok "
                        "FROM public.workstream_tasks t "
                        "JOIN public.task_assignments a ON a.task_id = t.id "
                        "JOIN public.submissions s ON s.task_assignment_id = a.id "
                        "WHERE s.id = :sid"
                    ),
                    {"sid": str(h.request.submission_id)},
                )
            ).mappings().one()
            assert row["t_status"] == "ready"
            assert row["assigned_to"] is None
            assert row["a_status"] == "revision_expired"
            assert row["attempt_status"] == "rejected"
            assert row["status_reason"] == "revision_deadline_expired"
            assert row["released_ok"] is True

            # 3. Verify TaskRevisionExpired notice builder handles human_review receipts cleanly.
            from app.modules.tasks.revision.expiry_event import revision_expired_event
            from app.modules.tasks.revision.models import TaskRevisionExpiration
            from sqlalchemy import select as sa_select

            exp_receipt = (
                await session.scalars(
                    sa_select(TaskRevisionExpiration).where(
                        TaskRevisionExpiration.source_submission_id == h.request.submission_id
                    )
                )
            ).one()
            notice_event = revision_expired_event(exp_receipt)
            assert notice_event.event_type == "TaskRevisionExpired"
            assert notice_event.causation_event_id is None
            assert notice_event.correlation_id == str(exp_receipt.source_review_id)
            assert notice_event.payload["source_kind"] == "human_review"
