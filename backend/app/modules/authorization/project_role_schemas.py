"""Strict public contracts for independent project-role mutations."""

from __future__ import annotations

from typing import Annotated, Literal
import unicodedata
from uuid import UUID

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator

from app.modules.authorization.admin_schemas import TargetActorEmail
from app.modules.authorization.schemas import (
    ProjectRole,
    ProjectRoleQualificationEvidence,
    QualificationAvailabilitySnapshot,
)

_STRICT = ConfigDict(extra="forbid")


def _reason(value: str) -> str:
    """Validate one canonical project-role mutation reason."""

    if (
        value != value.strip()
        or not 1 <= len(value.encode("utf-8")) <= 500
        or any(unicodedata.category(character).startswith("C") for character in value)
    ):
        raise ValueError("invalid project-role mutation reason")
    return value


Reason = Annotated[str, Field(min_length=1), AfterValidator(_reason)]


def _default_qualification() -> ProjectRoleQualificationEvidence:
    unavailable = QualificationAvailabilitySnapshot(
        availability="unavailable",
        reference_ids=[],
        unavailable_reason="not_collected",
    )
    return ProjectRoleQualificationEvidence(
        skills_snapshot=unavailable,
        reputation_snapshot=unavailable,
        prior_project_work_refs=[],
        external_expertise_refs=[],
    )


class ProjectRoleGrantIssueBody(BaseModel):
    """Request body for one project-role grant issuance."""

    model_config = _STRICT

    target_actor_profile_id: UUID | None = Field(
        default=None,
        description="Workstream actor profile ID of the grant recipient. Supply either target_actor_profile_id or target_actor_email.",
    )
    target_actor_email: TargetActorEmail | None = Field(
        default=None,
        description="Verified Flow Identity email of the grant recipient. Supply either target_actor_profile_id or target_actor_email.",
    )
    role: ProjectRole
    qualification: ProjectRoleQualificationEvidence = Field(
        default_factory=_default_qualification,
        description="Optional qualification evidence snapshot; defaults to unavailable (not_collected) when omitted.",
    )
    reason: Reason

    @model_validator(mode="after")
    def _validate_target_selector(self) -> ProjectRoleGrantIssueBody:
        if (self.target_actor_profile_id is None) == (self.target_actor_email is None):
            raise ValueError(
                "supply exactly one of target_actor_profile_id or target_actor_email"
            )
        return self


class ProjectRoleGrantRevokeBody(BaseModel):
    """Request body for one project-role grant revocation."""

    model_config = _STRICT

    reason: Reason


class ProjectRoleGrantMutationResponse(BaseModel):
    """Stable project-role grant state returned after a mutation."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: UUID
    qualification_snapshot_id: UUID
    project_id: UUID
    actor_profile_id: UUID
    role: ProjectRole
    status: Literal["active", "revoked"]
    version: Literal[1, 2]
