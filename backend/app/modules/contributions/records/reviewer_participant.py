"""Operation-specific CON participant for completed_review contributions and awards."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.hashing import canonical_json_hash
from app.core.identifiers import new_record_id
from app.modules.compensation.api.awards import (
    AwardContributionFacts,
    AwardDefinitionFacts,
    CompensationAwardParticipantPort,
    CompleteAwardSetRequest,
)
from app.modules.contributions.api.reviewer_participation import (
    ReviewerParticipationRequest,
    ReviewerParticipationResult,
)
from app.modules.contributions.models import (
    ContributionAwardDefinition,
    ContributionRule,
)
from app.modules.contributions.records.models import ContributionRecord


class ReviewerContributionParticipant:
    """Stage one completed_review ContributionRecord and its exact frozen award set."""

    def __init__(
        self,
        session: AsyncSession,
        awards: CompensationAwardParticipantPort,
    ) -> None:
        self._session = session
        self._awards = awards

    async def participate_reviewer(
        self, request: ReviewerParticipationRequest
    ) -> ReviewerParticipationResult:
        """Create or replay completed_review contribution + complete award set atomically."""
        rule = await self._session.scalar(
            select(ContributionRule).where(
                ContributionRule.project_id == str(request.project_id),
                ContributionRule.contribution_policy_version_id
                == request.contribution_policy_version_id,
                ContributionRule.contribution_type == "completed_review",
            )
        )
        if rule is None:
            raise RuntimeError("frozen completed_review contribution rule not found")

        definitions = (
            await self._session.scalars(
                select(ContributionAwardDefinition)
                .where(
                    ContributionAwardDefinition.contribution_rule_id == rule.id,
                    ContributionAwardDefinition.project_id == str(request.project_id),
                    ContributionAwardDefinition.contribution_policy_version_id
                    == request.contribution_policy_version_id,
                    ContributionAwardDefinition.contribution_type == "completed_review",
                )
                .order_by(
                    ContributionAwardDefinition.instrument_type.asc(),
                    ContributionAwardDefinition.id.asc(),
                )
            )
        ).all()

        existing = await self._session.scalar(
            select(ContributionRecord).where(
                ContributionRecord.source_review_id == request.review_id
            )
        )
        if existing is not None:
            disposition = "replay"
            record_id = existing.id
        else:
            disposition = "new"
            record_id = new_record_id()
            snapshot_digest = canonical_json_hash(
                {
                    "domain": "workstream.contribution_record.completed_review.v1",
                    "project_id": str(request.project_id),
                    "task_id": str(request.task_id),
                    "submission_id": str(request.submission_id),
                    "review_id": str(request.review_id),
                    "review_lease_id": str(request.review_lease_id),
                    "reviewer_id": str(request.reviewer_id),
                    "contribution_policy_version_id": str(request.contribution_policy_version_id),
                    "artifact_hash": request.artifact_hash,
                }
            )
            self._session.add(
                ContributionRecord(
                    id=record_id,
                    project_id=str(request.project_id),
                    task_id=str(request.task_id),
                    submission_id=str(request.submission_id),
                    actor_profile_id=str(request.reviewer_id),
                    contribution_type="completed_review",
                    contribution_policy_version_id=request.contribution_policy_version_id,
                    source_review_id=request.review_id,
                    source_review_lease_id=request.review_lease_id,
                    source_final_acceptance_id=None,
                    source_task_assignment_id=None,
                    artifact_hash=request.artifact_hash,
                    locked_guide_version=request.locked_guide_version,
                    locked_review_policy_id=str(request.locked_review_policy_id),
                    locked_review_policy_generation=request.locked_review_policy_generation,
                    locked_review_policy_hash=request.locked_review_policy_hash,
                    outcome_snapshot_digest=snapshot_digest,
                )
            )
            await self._session.flush()

        award_result = await self._awards.apply_complete_award_set(
            CompleteAwardSetRequest(
                disposition=disposition,
                compensation_mode=rule.compensation_mode,
                contribution=AwardContributionFacts(
                    id=record_id,
                    project_id=request.project_id,
                    contributor_id=request.reviewer_id,
                    contribution_policy_version_id=request.contribution_policy_version_id,
                    contribution_type="completed_review",
                ),
                definitions=tuple(
                    AwardDefinitionFacts(
                        id=d.id,
                        project_id=UUID(d.project_id),
                        contribution_policy_version_id=d.contribution_policy_version_id,
                        contribution_type="completed_review",
                        instrument_type=d.instrument_type,
                        unit_code=d.unit_code,
                        quantity=d.quantity,
                        adapter_binding_id=d.adapter_binding_id,
                    )
                    for d in definitions
                ),
                correlation_id=request.correlation_id,
            )
        )
        award_ids = tuple(
            award.id
            for award in sorted(
                award_result.awards, key=lambda a: (a.instrument_type, str(a.id))
            )
        )
        return ReviewerParticipationResult(
            contribution_record_id=record_id,
            award_ids=award_ids,
        )
