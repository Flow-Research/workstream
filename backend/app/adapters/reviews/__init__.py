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


async def read_joint_lifecycle_status(session, *, context, correlation_id):
    """Authorize system-Operator read with AUTH audit evidence and return controller status."""
    from sqlalchemy.exc import SQLAlchemyError

    from app.adapters.auth import (
        authorization_boundary_errors,
        lifecycle_transition_authorization,
    )
    from app.modules.reviews.api.lifecycle import JointLifecycleUnavailable
    from app.modules.reviews.api.public import ReviewDomainError
    from app.modules.reviews.lifecycle.service import read_lifecycle_status

    auth_denied_errors, auth_unavailable_errors = authorization_boundary_errors()
    authority = lifecycle_transition_authorization(session, context)
    try:
        async with session.begin():
            try:
                await authority.authorize_status_read(correlation_id)
            except auth_denied_errors as exc:
                await session.commit()
                raise ReviewDomainError(
                    "forbidden",
                    "Active system-scoped Operator authority is required.",
                    status_code=403,
                ) from exc
            return await read_lifecycle_status(session)
    except auth_unavailable_errors as exc:
        raise ReviewDomainError(
            "auth_unavailable",
            "Authorization service is temporarily unavailable.",
            status_code=503,
            retryable=True,
        ) from exc
    except JointLifecycleUnavailable as exc:
        raise ReviewDomainError(
            "lifecycle_unavailable",
            "Joint lifecycle release control is unavailable.",
            status_code=503,
            retryable=True,
        ) from exc
    except SQLAlchemyError as exc:
        raise ReviewDomainError(
            "lifecycle_unavailable",
            "Joint lifecycle release control is unavailable.",
            status_code=503,
            retryable=True,
        ) from exc
    finally:
        if session.in_transaction():
            await session.rollback()


async def transition_joint_lifecycle(
    session,
    *,
    context,
    operation_id,
    expected_generation: int,
    current_phase: str,
    target_phase: str,
    reason: str,
):
    """Execute or replay one system-Operator transition through JointLifecycleController."""
    from sqlalchemy.exc import SQLAlchemyError

    from app.adapters.auth import (
        authorization_boundary_errors,
        lifecycle_transition_authorization,
    )
    from app.adapters.compensation import compensation_fulfillment_readiness
    from app.modules.reviews.api.lifecycle import (
        JointLifecyclePhase,
        JointLifecycleUnavailable,
    )
    from app.modules.reviews.api.public import (
        ReviewDomainError,
        ReviewLifecycleTransitionResponse,
    )
    from app.modules.reviews.lifecycle.service import JointLifecycleController

    auth_denied_errors, auth_unavailable_errors = authorization_boundary_errors()
    authority = lifecycle_transition_authorization(session, context)
    controller = JointLifecycleController(
        session,
        authorization=authority,
        source_readiness=compensation_fulfillment_readiness(session),
    )
    captured = []
    try:
        async with session.begin():
            receipt, previous_phase, replayed = await controller.transition_public(
                actor_profile_id=context.actor_profile_id,
                identity_link_id=context.identity_link_id,
                operation_id=operation_id,
                expected_generation=expected_generation,
                current_phase=JointLifecyclePhase(current_phase),
                target_phase=JointLifecyclePhase(target_phase),
                reason=reason,
                on_command=captured.append,
            )
    except auth_denied_errors as exc:
        if captured:
            try:
                async with session.begin():
                    await authority.record_transition_denial(captured[0], exc)
            except (*auth_unavailable_errors, SQLAlchemyError) as evidence_error:
                raise ReviewDomainError(
                    "auth_unavailable",
                    "Authorization service is temporarily unavailable.",
                    status_code=503,
                    retryable=True,
                ) from evidence_error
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
        if "controller missing" in message:
            raise ReviewDomainError(
                "lifecycle_unavailable",
                "Joint lifecycle release control is unavailable.",
                status_code=503,
                retryable=True,
            ) from exc
        code = (
            "lifecycle_transition_conflict"
            if "conflicts" in message
            else "lifecycle_transition_unavailable"
        )
        raise ReviewDomainError(code, message, status_code=409) from exc
    except SQLAlchemyError as exc:
        raise ReviewDomainError(
            "lifecycle_unavailable",
            "Joint lifecycle release control is unavailable.",
            status_code=503,
            retryable=True,
        ) from exc
    finally:
        if session.in_transaction():
            await session.rollback()

    return (
        ReviewLifecycleTransitionResponse(
            operation_id=receipt.operation_id,
            singleton_id=receipt.singleton_id,
            previous_phase=previous_phase,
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
