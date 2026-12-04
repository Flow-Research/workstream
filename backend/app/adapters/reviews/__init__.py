"""REV-owned shared acceptance composition; no delivery or public entry."""

from app.modules.reviews.acceptance.participant import FinalAcceptanceParticipant
from app.modules.reviews.api.acceptance import FinalAcceptancePort


def fulfillment_current_custody(session):
    """Acquire current REV custody before request AUTH for factual evidence."""
    from app.modules.reviews.lifecycle.fence import PostgresJointLifecycleMutationFence

    return PostgresJointLifecycleMutationFence(session)


def final_acceptance_participant(session) -> FinalAcceptancePort:
    from app.adapters.tasks import task_accepted_effects_participant
    from app.adapters.contributions import submitter_contribution_participant

    return FinalAcceptanceParticipant(
        session,
        tasks=lambda held: task_accepted_effects_participant(session, held),
        contributions=lambda held: submitter_contribution_participant(session, held),
    )


def final_acceptance_read_port(session):
    """Compose actual source-time evidence without constructing acceptance authority."""
    from app.modules.reviews.acceptance.read_repository import FinalAcceptanceReadRepository
    from app.adapters.reviews.contribution_reads import ContributionAcceptanceSourceReadAdapter

    return ContributionAcceptanceSourceReadAdapter(FinalAcceptanceReadRepository(session))


async def expire_due_review_work(session) -> dict[str, int]:
    """Run periodic lease, preference, and human-revision expiry inside the caller's transaction."""
    from app.adapters.tasks import expire_due_human_revisions
    from app.modules.reviews.service import HumanReviewService

    service = HumanReviewService(session)
    return {
        "expired_leases": await service.expire_due_leases(),
        "expired_preferences": await service.expire_due_preferences(),
        "expired_human_revisions": await expire_due_human_revisions(session),
    }


def human_review_admission_handler(sessions):
    """Compose REV's durable HumanReviewAdmissionRequested outbox handler."""
    from app.modules.reviews.admission_delivery import HumanReviewAdmissionHandler

    return HumanReviewAdmissionHandler(sessions)


def human_review_service(session):
    """Compose HumanReviewService with its ART packet-membership port."""
    from app.adapters.artifacts import review_packet_membership_service
    from app.modules.reviews.service import HumanReviewService

    return HumanReviewService(
        session,
        packet_membership=review_packet_membership_service(session),
    )


def review_decision_service(session, *, feedback_email_enabled: bool = False):
    """Compose ReviewDecisionService with all cross-owner participants."""
    from app.adapters.contributions import reviewer_contribution_participant
    from app.adapters.outbox import outbox_append
    from app.adapters.tasks import human_needs_revision_hook
    from app.modules.reviews.decision.service import ReviewDecisionService

    return ReviewDecisionService(
        session,
        reviewer_contributions=reviewer_contribution_participant(
            session, fulfillment_current_custody(session)
        ),
        acceptance=final_acceptance_participant(session),
        outbox=outbox_append(session),
        human_revision_hook=human_needs_revision_hook(),
        feedback_email_enabled=feedback_email_enabled,
    )


def review_chain_reader(session):
    """Compose ReviewDecisionService for read-only review-chain queries."""
    return review_decision_service(session, feedback_email_enabled=False)


async def open_review_packet_member_stream(
    session,
    store,
    *,
    project_id,
    binding_id,
    expected_logical_role: str,
    range_header: str | None = None,
):
    """Open an immutable review packet member stream via ART."""
    from app.adapters.artifacts import open_review_packet_member_stream as _open

    return await _open(
        session,
        store,
        project_id=project_id,
        binding_id=binding_id,
        expected_logical_role=expected_logical_role,
        range_header=range_header,
    )


def review_packet_stream_errors():
    """Return ART review packet streaming exception types."""
    from app.adapters.artifacts import review_packet_stream_errors as _errors

    return _errors()
