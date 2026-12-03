"""Strict public schemas for administrative authorization surfaces."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator

from app.modules.authorization.catalogue import PermissionId
from app.modules.authorization.schemas import AdminRole, AdminScope

_STRICT = ConfigDict(extra="forbid")


def _bounded_reason(value: str) -> str:
    if not 1 <= len(value.encode("utf-8")) <= 500:
        raise ValueError("reason must contain 1 to 500 UTF-8 bytes")
    return value


def _target_actor_email(value: str) -> str:
    normalized = value.strip()
    if (
        not 3 <= len(normalized) <= 320
        or any(ord(ch) < 32 or ord(ch) == 127 or ch.isspace() for ch in normalized)
        or normalized.count("@") != 1
    ):
        raise ValueError("target_actor_email must be a valid email address")
    local, domain = normalized.split("@", 1)
    if not local or not domain or "." not in domain:
        raise ValueError("target_actor_email must be a valid email address")
    return normalized


Reason = Annotated[str, Field(min_length=1, pattern=r"^[^\x00]*$"), AfterValidator(_bounded_reason)]
TargetActorEmail = Annotated[
    str,
    Field(min_length=3, max_length=320),
    AfterValidator(_target_actor_email),
]


class PermissionDefinitionResponse(BaseModel):
    """One registered permission identifier."""

    model_config = _STRICT
    permission_id: PermissionId


class PermissionDefinitionsResponse(BaseModel):
    """Complete immutable permission catalogue."""

    model_config = _STRICT
    items: tuple[PermissionDefinitionResponse, ...]
    total: Literal[125]


class AdminRoleDefinitionResponse(BaseModel):
    """One exact administrative role definition."""

    model_config = _STRICT
    role: AdminRole
    allowed_scopes: tuple[AdminScope, ...]
    permission_ids: tuple[PermissionId, ...]


class AdminRoleDefinitionsResponse(BaseModel):
    """Complete immutable administrative role matrix."""

    model_config = _STRICT
    items: tuple[AdminRoleDefinitionResponse, ...]
    total: Literal[5]


class AdminRoleGrantIssueBody(BaseModel):
    """Request body for one administrative grant issuance."""

    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{
        "target_actor_profile_id": "01900000-0000-7000-8000-000000000001",
        "role": "project_manager",
        "scope_type": "project",
        "scope_project_id": "01900000-0000-7000-8000-000000000002",
        "reason": "Manage tasks for the project.",
    }]})
    target_actor_profile_id: UUID | None = Field(
        default=None,
        description="Workstream actor profile ID of the grant recipient. Supply either target_actor_profile_id or target_actor_email.",
    )
    target_actor_email: TargetActorEmail | None = Field(
        default=None,
        description="Verified Flow Identity email of the grant recipient. Supply either target_actor_profile_id or target_actor_email.",
    )
    role: AdminRole
    scope_type: AdminScope = Field(description="Access Administrator and Operator require system scope.")
    scope_project_id: UUID | None = Field(default=None, description="Supply the project ID for project scope. Omit it for system scope.")
    reason: Reason = Field(description="Reason for issuing the grant, in 1 to 500 UTF-8 bytes.")

    @model_validator(mode="after")
    def _validate_target_selector(self) -> AdminRoleGrantIssueBody:
        if (self.target_actor_profile_id is None) == (self.target_actor_email is None):
            raise ValueError(
                "supply exactly one of target_actor_profile_id or target_actor_email"
            )
        return self


class AdminRoleGrantRevokeBody(BaseModel):
    """Request body for one administrative grant revocation."""

    model_config = _STRICT
    reason: Reason


class AdminRoleGrantResponse(BaseModel):
    """Privacy-bounded immutable administrative grant history."""

    model_config = _STRICT
    grant_id: UUID
    target_actor_profile_id: UUID
    role: AdminRole
    scope_type: AdminScope
    scope_project_id: UUID | None
    status: Literal["active", "revoked"]
    version: Literal[1, 2]
    granted_by_ref_kind: Literal["actor_profile", "system_principal"]
    granted_by_ref: str
    granted_by_admin_role_grant_id: UUID | None
    grant_reason: str
    granted_at: datetime
    revoked_by_actor_profile_id: UUID | None
    revoked_by_admin_role_grant_id: UUID | None
    revoked_reason: str | None
    revoked_at: datetime | None


class AdminRoleGrantCollectionResponse(BaseModel):
    """Scope-filtered grant collection page."""

    model_config = _STRICT
    items: tuple[AdminRoleGrantResponse, ...]
    total: Annotated[int, Field(ge=0)]
    next_cursor: str | None


class AuthorityMutationResponse(BaseModel):
    """Stable bounded response reference for an authority mutation."""

    model_config = _STRICT
    resource_type: Literal["admin_role_grant"]
    resource_id: UUID
    version: Literal[1, 2]
    http_status: Literal[200, 201]
