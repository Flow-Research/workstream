"""CONTRIBUTIONS-owned composition adapters."""

from sqlalchemy.ext.asyncio import AsyncSession
from app.modules.contributions.api.policies import ContributionPolicyVersionListPort
from app.modules.contributions.api.published_selection import PublishedContributionPolicyPort
from app.modules.contributions.api.records import (
    AcceptedAssignmentEvidencePort,
    ContributionExportPort, ContributionReadAuthorizationPort, ContributionExportResponse,
)

from app.adapters.compensation import policy_adapter_binding_port
from app.adapters.projects import project_contribution_policy_eligibility_port
from app.modules.contributions.api import (
    ContributionPolicyOperationsPort,
    ContributionPolicyMutationAuthorizationPort,
    ContributionPolicyReadAuthorizationPort,
    ContributionPolicyValidationPort,
    LockedCompensationTermsPort,
    ProjectCompensationUnitOperationsPort,
    RewardSelectionPort,
)
from app.modules.contributions.service import ContributionPolicyService
from app.modules.contributions.selected_policy_validation import (
    SelectedContributionPolicyValidation,
)


def contribution_policy_service(
    session: AsyncSession,
    *,
    read_authorization: ContributionPolicyReadAuthorizationPort | None = None,
    mutation_authorization: ContributionPolicyMutationAuthorizationPort | None = None,
) -> ContributionPolicyOperationsPort:
    """Compose policy behavior exclusively through public owner ports."""
    return ContributionPolicyService(
        session,
        read_authorization=read_authorization,
        mutation_authorization=mutation_authorization,
        projects=project_contribution_policy_eligibility_port(session),
        bindings=policy_adapter_binding_port(session),
    )


def project_compensation_unit_service(
    session: AsyncSession,
    *,
    mutation_authorization: ContributionPolicyMutationAuthorizationPort | None = None,
) -> ProjectCompensationUnitOperationsPort:
    """Compose internal unit creation; it has no public route."""
    from app.modules.contributions.units.service import ProjectCompensationUnitService

    return ProjectCompensationUnitService(
        session,
        mutation_authorization=mutation_authorization,
        projects=project_contribution_policy_eligibility_port(session),
    )


def contribution_policy_version_list(session: AsyncSession) -> ContributionPolicyVersionListPort:
    """Compose only the lock-free version list; the caller has authorized the project read."""
    return ContributionPolicyService(
        session, read_authorization=None, mutation_authorization=None,
        projects=project_contribution_policy_eligibility_port(session),
        bindings=policy_adapter_binding_port(session),
    )


def contribution_policy_validation_port(
    session: AsyncSession,
) -> ContributionPolicyValidationPort:
    """Compose exact validation with owner locks in the caller transaction."""
    return SelectedContributionPolicyValidation(
        session,
        projects=project_contribution_policy_eligibility_port(session),
        bindings=policy_adapter_binding_port(session),
    )


def published_contribution_policy_port(session: AsyncSession) -> PublishedContributionPolicyPort:
    """Compose the bounded internal selector read; callers own disclosure authority."""
    from app.modules.contributions.repository import ContributionPolicyRepository
    return ContributionPolicyRepository(session)


def locked_compensation_terms_port(session: AsyncSession) -> LockedCompensationTermsPort:
    """Compose the contributor-safe locked-version projection at the CON owner."""
    from app.modules.contributions.repository import ContributionPolicyRepository
    return ContributionPolicyRepository(session)


def reward_selection_port(session: AsyncSession) -> RewardSelectionPort:
    """Compose exact tier resolution in the caller's existing owner transaction."""
    from app.modules.contributions.repository import ContributionPolicyRepository
    return ContributionPolicyRepository(session)


def submitter_contribution_participant(session, fence):
    """Construct CON's atomic contribution and complete award participant."""
    from app.modules.contributions.records.participant import SubmitterContributionParticipant
    from app.adapters.compensation import compensation_award_participant

    return SubmitterContributionParticipant(
        session, fence=fence, awards=compensation_award_participant(session, fence)
    )


def contribution_export_service(
    session: AsyncSession, *, authorization: ContributionReadAuthorizationPort,
    cursor_secret: bytes,
) -> ContributionExportPort:
    """Compose one mandatory authorized evidence projection on the caller's snapshot."""
    from app.adapters.actors import contribution_actor_label_port
    from app.adapters.compensation import contribution_award_read_port
    from app.adapters.reviews import final_acceptance_read_port
    from app.adapters.tasks import contribution_task_evidence_port
    from app.modules.contributions.records.read_repository import ContributionReadRepository
    from app.modules.contributions.records.read_service import ContributionReadService
    from app.modules.contributions.records.pagination import ContributionExportCursorCodec

    return ContributionReadService(
        authorization=authorization,
        records=ContributionReadRepository(
            session, cursor_codec=ContributionExportCursorCodec(cursor_secret),
            tasks=contribution_task_evidence_port(session),
        ),
        awards=contribution_award_read_port(session), acceptances=final_acceptance_read_port(session),
        tasks=contribution_task_evidence_port(session), actors=contribution_actor_label_port(session),
    )


def contribution_export_csv(projection: ContributionExportResponse) -> bytes:
    """Serialize owner-validated evidence without exposing CON's private renderer."""
    from app.modules.contributions.records.csv import contribution_csv

    return contribution_csv(projection)


def accepted_assignment_evidence_reader(session: AsyncSession) -> AcceptedAssignmentEvidencePort:
    from app.adapters.compensation import contribution_award_read_port
    from app.modules.contributions.records.read_repository import AcceptedAssignmentEvidenceReader

    return AcceptedAssignmentEvidenceReader(session, contribution_award_read_port(session))


def reviewer_contribution_participant(session: AsyncSession, fence):
    """Compose CON's completed_review contribution participant with COMP awards."""
    from app.adapters.compensation import compensation_award_participant
    from app.modules.contributions.records.reviewer_participant import (
        ReviewerContributionParticipant,
    )

    return ReviewerContributionParticipant(session, compensation_award_participant(session, fence))
