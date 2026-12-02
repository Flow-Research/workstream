"""Public CON port for completed_review reviewer contribution participation."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol
from uuid import UUID


@dataclass(frozen=True, slots=True)
class ReviewerParticipationRequest:
    """Immutable source facts for one completed human Review contribution."""

    project_id: UUID
    task_id: UUID
    submission_id: UUID
    review_id: UUID
    review_lease_id: UUID
    reviewer_id: UUID
    contribution_policy_version_id: UUID
    artifact_hash: str
    locked_guide_version: str
    locked_review_policy_id: UUID
    locked_review_policy_generation: int
    locked_review_policy_hash: str
    correlation_id: UUID


@dataclass(frozen=True, slots=True)
class ReviewerParticipationResult:
    """Committed or replayed completed_review contribution and exact award IDs."""

    contribution_record_id: UUID
    award_ids: tuple[UUID, ...]


class ReviewerParticipationPort(Protocol):
    """Caller-transaction participant staging one completed_review and its complete award set."""

    async def participate_reviewer(
        self, request: ReviewerParticipationRequest
    ) -> ReviewerParticipationResult:
        ...
