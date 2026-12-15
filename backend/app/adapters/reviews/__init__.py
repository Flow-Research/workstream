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


_ALLOWED_NEXT_PHASES: dict[str, tuple[str, ...]] = {
    "disabled": ("shadow",),
    "shadow": ("live", "disabled"),
    "live": ("draining",),
    "draining": ("disabled",),
}


async def read_joint_lifecycle_status(session):
    """Read the sole joint lifecycle controller row and its latest transition receipt."""
    from sqlalchemy import select

    from app.modules.reviews.api.public import (
        ReviewDomainError,
        ReviewLifecycleStatusResponse,
    )
    from app.modules.reviews.lifecycle.models import (
        JointLifecycleReleaseControl,
        JointLifecycleTransition,
    )

    control = await session.scalar(select(JointLifecycleReleaseControl))
    if control is None:
        raise ReviewDomainError(
            "lifecycle_unavailable",
            "Joint lifecycle release control is unavailable.",
            status_code=503,
            retryable=True,
        )
    last_transition = None
    if control.transition_id is not None:
        last_transition = await session.get(JointLifecycleTransition, control.transition_id)
    phase = control.phase
    return ReviewLifecycleStatusResponse(
        singleton_id=control.id,
        phase=phase,
        generation=int(control.generation),
        new_effects_enabled=(phase == "live" and int(control.generation) > 0),
        fulfillment_source_instance_id=control.fulfillment_source_instance_id,
        allowed_next_phases=_ALLOWED_NEXT_PHASES.get(phase, ()),
        last_transition_id=last_transition.id if last_transition is not None else None,
        last_transition_operation_id=(
            last_transition.operation_id if last_transition is not None else None
        ),
        last_transition_at=last_transition.created_at if last_transition is not None else None,
        created_at=control.created_at,
    )


async def transition_joint_lifecycle(
    session,
    *,
    actor_profile_id,
    identity_link_id,
    request_id,
    operation_id,
    expected_generation: int,
    current_phase: str,
    target_phase: str,
    reason: str,
):
    """Execute or replay one system-Operator transition through JointLifecycleController."""
    from datetime import timedelta
    import json
    from sqlalchemy import func, select

    from app.adapters.auth import (
        authorization_boundary_errors,
        human_lifecycle_transition_authorization,
    )
    from app.adapters.compensation import compensation_fulfillment_readiness
    from app.modules.reviews.api.lifecycle import (
        JointLifecyclePhase,
        JointLifecycleUnavailable,
        LifecycleTransitionCommand,
        LifecycleTransitionFacts,
    )
    from app.modules.reviews.api.public import (
        ReviewDomainError,
        ReviewLifecycleTransitionResponse,
    )
    from app.modules.reviews.lifecycle.models import (
        JointLifecycleReleaseControl,
        JointLifecycleTransition,
    )
    from app.modules.reviews.lifecycle.service import (
        FIRST_CONTRIBUTION_MANIFEST_DIGEST,
        JointLifecycleController,
    )

    auth_denied_errors, auth_unavailable_errors = authorization_boundary_errors()

    control = await session.scalar(select(JointLifecycleReleaseControl))
    if control is None:
        raise ReviewDomainError(
            "lifecycle_unavailable",
            "Joint lifecycle release control is unavailable.",
            status_code=503,
            retryable=True,
        )
    now = await session.scalar(select(func.clock_timestamp()))
    deadline = now + timedelta(minutes=5)
    replayed = False

    # Preserve exact server-stamped deadline on unchanged operation_id replay so
    # JointLifecycleController still runs AUTH validate_replay over the retained facts.
    existing = await session.scalar(
        select(JointLifecycleTransition).where(
            JointLifecycleTransition.operation_id == operation_id,
        )
    )
    if existing is not None:
        retained = LifecycleTransitionFacts.model_validate_json(json.dumps(existing.facts_json))
        if (
            retained.command.singleton_id == control.id
            and retained.command.actor_profile_id == actor_profile_id
            and retained.command.identity_link_id == identity_link_id
            and retained.command.expected_generation == expected_generation
            and retained.command.current_phase == JointLifecyclePhase(current_phase)
            and retained.command.target_phase == JointLifecyclePhase(target_phase)
            and retained.command.reviewed_manifest_digest == FIRST_CONTRIBUTION_MANIFEST_DIGEST
            and retained.command.reason == reason
        ):
            deadline = retained.command.deadline
            replayed = True

    command = LifecycleTransitionCommand(
        operation_id=operation_id,
        singleton_id=control.id,
        actor_profile_id=actor_profile_id,
        identity_link_id=identity_link_id,
        expected_generation=expected_generation,
        current_phase=JointLifecyclePhase(current_phase),
        target_phase=JointLifecyclePhase(target_phase),
        reviewed_manifest_digest=FIRST_CONTRIBUTION_MANIFEST_DIGEST,
        deadline=deadline,
        reason=reason,
    )
    controller = JointLifecycleController(
        session,
        authorization=human_lifecycle_transition_authorization(
            session,
            actor_profile_id=actor_profile_id,
            identity_link_id=identity_link_id,
            request_id=request_id,
            correlation_id=operation_id,
        ),
        source_readiness=compensation_fulfillment_readiness(session),
    )
    try:
        receipt = await controller.transition(command)
    except auth_denied_errors as exc:
        raise ReviewDomainError(
            "forbidden",
            "Active system-scoped Operator authority is required.",
            status_code=403,
        ) from exc
    except auth_unavailable_errors as exc:
        raise ReviewDomainError(
            "auth_unavailable",
            "Authorization service is temporarily unavailable.",
            status_code=503,
            retryable=True,
        ) from exc
    except JointLifecycleUnavailable as exc:
        message = str(exc)
        code = (
            "lifecycle_transition_conflict"
            if "conflicts" in message
            else "lifecycle_transition_unavailable"
        )
        raise ReviewDomainError(code, message, status_code=409) from exc

    return (
        ReviewLifecycleTransitionResponse(
            operation_id=receipt.operation_id,
            singleton_id=receipt.singleton_id,
            previous_phase=current_phase,
            phase=receipt.phase.value,
            generation=receipt.generation,
            new_effects_enabled=(
                receipt.phase == JointLifecyclePhase.LIVE and receipt.generation > 0
            ),
            authorization_decision_event_id=receipt.authorization_decision_event_id,
            created_at=receipt.created_at,
            replayed=replayed,
        ),
        replayed,
    )
