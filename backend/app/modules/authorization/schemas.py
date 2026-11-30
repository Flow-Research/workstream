"""Strict privacy-bounded types for authority mutation idempotency."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from enum import StrEnum
import json
import re
from typing import Annotated, Any, Literal, Self
from uuid import UUID

from pydantic_core import PydanticCustomError
from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    Strict,
    TypeAdapter,
    model_validator,
)

from app.core.hashing import canonical_json_hash
from app.modules.audit.schemas import ActorReferenceKind
from app.modules.actors.api import ServiceIdentity

_DIGEST = re.compile(r"^sha256:[0-9a-f]{64}$")
_MODEL_CONFIG = ConfigDict(extra="forbid", frozen=True, strict=True, hide_input_in_errors=True)


class AuthorityOperation(StrEnum):
    """Closed authority mutations that require a client idempotency key."""

    SERVICE_ACTOR_CREATE = "service_actor.create"
    ADMIN_ROLE_GRANT_ISSUE = "admin_role_grant.issue"
    ADMIN_ROLE_GRANT_REVOKE = "admin_role_grant.revoke"
    PROJECT_ROLE_GRANT_ISSUE = "project_role_grant.issue"
    PROJECT_ROLE_GRANT_REVOKE = "project_role_grant.revoke"
    ACTOR_PROFILE_SUSPEND = "actor_profile.suspend"
    ACTOR_PROFILE_REACTIVATE = "actor_profile.reactivate"
    ACTOR_PROFILE_DEACTIVATE = "actor_profile.deactivate"
    ACTOR_IDENTITY_LINK_REVOKE = "actor_identity_link.revoke"
    ACTOR_IDENTITY_LINK_REACTIVATE = "actor_identity_link.reactivate"


class AuthorityResourceType(StrEnum):
    """Resource types that an authority mutation can return and invalidate."""

    ACTOR_PROFILE = "actor_profile"
    ACTOR_IDENTITY_LINK = "actor_identity_link"
    ADMIN_ROLE_GRANT = "admin_role_grant"
    PROJECT_ROLE_GRANT = "project_role_grant"


class AdminRole(StrEnum):
    """Closed administrative role tokens."""

    ACCESS_ADMINISTRATOR = "access_administrator"
    OPERATOR = "operator"
    PROJECT_MANAGER = "project_manager"
    FINANCE_AUTHORITY = "finance_authority"
    AUDIT_AUTHORITY = "audit_authority"


class AdminScope(StrEnum):
    """Administrative grant scope tokens."""

    SYSTEM = "system"
    PROJECT = "project"


class ProjectRole(StrEnum):
    """Exact-project contributor role tokens."""

    SUBMITTER = "submitter"
    REVIEWER = "reviewer"


class ContributorCandidateRead(BaseModel):
    """Minimal contributor candidate disclosed to one authorized manager."""

    model_config = _MODEL_CONFIG
    actor_profile_id: UUID
    display_name: str | None


class ContributorCandidateListResponse(BaseModel):
    """Count-free keyset page of privacy-safe candidates."""

    model_config = _MODEL_CONFIG
    items: list[ContributorCandidateRead]
    next_cursor: str | None


class ProjectRoleQualificationSnapshotRead(BaseModel):
    """Strict bounded qualification evidence attached to one grant."""

    model_config = _MODEL_CONFIG
    id: UUID
    requested_role: ProjectRole
    skills_snapshot: QualificationAvailabilitySnapshot
    reputation_snapshot: QualificationAvailabilitySnapshot
    prior_project_work_refs: list[UUID]
    external_expertise_refs: list[ReferenceToken]
    captured_by_actor_profile_id: UUID
    captured_by_admin_role_grant_id: UUID
    captured_at: datetime


class ProjectRoleGrantRead(BaseModel):
    """Exact privacy-bounded project-role grant history shape."""

    model_config = _MODEL_CONFIG
    id: UUID
    project_id: UUID
    actor_profile_id: UUID
    role: ProjectRole
    status: Literal["active", "revoked"]
    version: Literal[1, 2]
    grant_method: Literal["manual"]
    qualification_snapshot: ProjectRoleQualificationSnapshotRead
    granted_by_actor_profile_id: UUID
    granted_by_admin_role_grant_id: UUID
    granted_at: datetime
    grant_reason: str
    revoked_by_actor_profile_id: UUID | None
    revoked_at: datetime | None
    revoked_reason: str | None


class ProjectRoleGrantListResponse(BaseModel):
    """Count-free keyset page of project-role grant history."""

    model_config = _MODEL_CONFIG
    items: list[ProjectRoleGrantRead]
    next_cursor: str | None


class QualificationAvailability(StrEnum):
    """Whether one qualification source produced bounded references."""

    AVAILABLE = "available"
    UNAVAILABLE = "unavailable"


class QualificationUnavailableReason(StrEnum):
    """Closed reasons why qualification references could not be captured."""

    NOT_COLLECTED = "not_collected"
    SOURCE_UNAVAILABLE = "source_unavailable"
    NO_RECORD = "no_record"


ReferenceToken = Annotated[
    str,
    Strict(),
    Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,119}$"),
]


def _canonical_uuid_input(value: object) -> object:
    """Admit only the two representations UUID references can have at this boundary."""
    if not isinstance(value, (str, UUID)):
        raise ValueError("invalid UUID reference")
    return value


CanonicalUUID = Annotated[UUID, BeforeValidator(_canonical_uuid_input)]


class QualificationAvailabilitySnapshot(BaseModel):
    """Privacy-bounded availability and opaque-reference evidence."""

    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)

    availability: QualificationAvailability
    reference_ids: Annotated[list[ReferenceToken], Field(max_length=20)]
    unavailable_reason: QualificationUnavailableReason | None

    @model_validator(mode="after")
    def validate_shape(self) -> Self:
        """Enforce the exact available/unavailable cross-field contract."""
        if any("://" in reference for reference in self.reference_ids):
            raise PydanticCustomError(
                "qualification_reference_uri_forbidden",
                "Use opaque reference IDs without URI schemes (://).",
            )
        if self.availability is QualificationAvailability.AVAILABLE:
            if not self.reference_ids or self.unavailable_reason is not None:
                raise PydanticCustomError(
                    "qualification_available_shape",
                    "When availability is 'available', provide at least one reference_id and set unavailable_reason to null.",
                )
        elif self.reference_ids or self.unavailable_reason is None:
            raise PydanticCustomError(
                "qualification_unavailable_shape",
                "When availability is 'unavailable', set reference_ids to [] and provide unavailable_reason.",
            )
        return self


class ProjectRoleQualificationSnapshotInput(BaseModel):
    """Typed immutable facts persisted for one exact project-role qualification."""

    model_config = _MODEL_CONFIG

    project_id: UUID
    actor_profile_id: UUID
    requested_role: ProjectRole
    skills_snapshot: QualificationAvailabilitySnapshot
    reputation_snapshot: QualificationAvailabilitySnapshot
    prior_project_work_refs: Annotated[list[UUID], Field(max_length=20)]
    external_expertise_refs: Annotated[list[ReferenceToken], Field(max_length=20)]

    @model_validator(mode="after")
    def reject_url_references(self) -> Self:
        """Keep external references opaque and credential-free."""
        if any("://" in reference for reference in self.external_expertise_refs):
            raise ValueError("invalid qualification reference")
        return self


class ProjectRoleQualificationEvidence(BaseModel):
    """Identifier-free qualification facts supplied for one role decision."""

    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)

    skills_snapshot: QualificationAvailabilitySnapshot
    reputation_snapshot: QualificationAvailabilitySnapshot
    prior_project_work_refs: Annotated[list[CanonicalUUID], Field(max_length=20)]
    external_expertise_refs: Annotated[list[ReferenceToken], Field(max_length=20)]

    @model_validator(mode="after")
    def reject_url_references(self) -> Self:
        if any("://" in reference for reference in self.external_expertise_refs):
            raise ValueError("invalid qualification reference")
        return self


Digest = Annotated[str, Field(pattern=r"^sha256:[0-9a-f]{64}$")]


class CanonicalAuthorityRequest(BaseModel):
    """Frozen scalar-only base for one canonical mutation request."""

    model_config = _MODEL_CONFIG

    operation: AuthorityOperation

    def __init__(self, **data: object) -> None:
        """Construct only from values that pass without exposing diagnostics."""
        accepted = True
        try:
            super().__init__(**data)
        except Exception:  # noqa: BLE001 - rejected values must not escape diagnostics
            accepted = False
        if not accepted:
            raise TypeError("invalid authority mutation request")

    @classmethod
    def model_validate(cls, obj: object, **kwargs: Any) -> Self:
        """Validate an object while replacing detailed diagnostics with one error."""
        admitted = None
        try:
            admitted = super().model_validate(obj, **kwargs)
        except Exception:  # noqa: BLE001 - rejected values must not escape diagnostics
            admitted = None
        if admitted is None:
            raise TypeError("invalid authority mutation request")
        return admitted

    @classmethod
    def model_validate_json(cls, json_data: str | bytes | bytearray, **kwargs: Any) -> Self:
        """Validate JSON while replacing detailed diagnostics with one error."""
        admitted = None
        try:
            admitted = super().model_validate_json(json_data, **kwargs)
        except Exception:  # noqa: BLE001 - rejected values must not escape diagnostics
            admitted = None
        if admitted is None:
            raise TypeError("invalid authority mutation request")
        return admitted


class ServiceActorCreateRequest(CanonicalAuthorityRequest):
    """Canonical server-derived facts for manual service-actor creation."""

    operation: Literal[AuthorityOperation.SERVICE_ACTOR_CREATE]
    service_identity: ServiceIdentity
    identity_reference_digest: Digest
    reason_digest: Digest


class AdminRoleGrantIssueRequest(CanonicalAuthorityRequest):
    """Canonical request facts for issuing one administrative role grant."""

    operation: Literal[AuthorityOperation.ADMIN_ROLE_GRANT_ISSUE]
    target_actor_id: UUID
    role: AdminRole
    scope_type: AdminScope
    scope_project_id: UUID | None = None
    reason_digest: Digest

    @model_validator(mode="after")
    def validate_scope(self):
        """Require role-compatible system or exact-project scope."""

        system_only = self.role in {AdminRole.ACCESS_ADMINISTRATOR, AdminRole.OPERATOR}
        if system_only and self.scope_type != AdminScope.SYSTEM:
            raise ValueError("invalid authority mutation request")
        if (self.scope_type == AdminScope.PROJECT) != (self.scope_project_id is not None):
            raise ValueError("invalid authority mutation request")
        return self


class AdminRoleGrantRevokeRequest(CanonicalAuthorityRequest):
    """Canonical request facts for revoking one administrative role grant."""

    operation: Literal[AuthorityOperation.ADMIN_ROLE_GRANT_REVOKE]
    grant_id: UUID
    reason_digest: Digest


class ProjectRoleGrantIssueRequest(CanonicalAuthorityRequest):
    """Canonical request facts for issuing one independent project role grant."""

    operation: Literal[AuthorityOperation.PROJECT_ROLE_GRANT_ISSUE]
    project_id: UUID
    target_actor_id: UUID
    role: ProjectRole
    qualification: ProjectRoleQualificationEvidence
    reason_digest: Digest


class ProjectRoleGrantRevokeRequest(CanonicalAuthorityRequest):
    """Canonical request facts for revoking one project role grant."""

    operation: Literal[AuthorityOperation.PROJECT_ROLE_GRANT_REVOKE]
    project_id: UUID
    grant_id: UUID
    reason_digest: Digest


class ActorProfileSuspendRequest(CanonicalAuthorityRequest):
    """Canonical request facts for suspending one actor profile."""

    operation: Literal[AuthorityOperation.ACTOR_PROFILE_SUSPEND]
    actor_profile_id: UUID
    reason_digest: Digest


class ActorProfileReactivateRequest(CanonicalAuthorityRequest):
    """Canonical request facts for reactivating one actor profile."""

    operation: Literal[AuthorityOperation.ACTOR_PROFILE_REACTIVATE]
    actor_profile_id: UUID
    reason_digest: Digest


class ActorProfileDeactivateRequest(CanonicalAuthorityRequest):
    """Canonical request facts for permanently deactivating one actor profile."""

    operation: Literal[AuthorityOperation.ACTOR_PROFILE_DEACTIVATE]
    actor_profile_id: UUID
    reason_digest: Digest


class ActorIdentityLinkRevokeRequest(CanonicalAuthorityRequest):
    """Canonical request facts for revoking one actor identity link."""

    operation: Literal[AuthorityOperation.ACTOR_IDENTITY_LINK_REVOKE]
    identity_link_id: UUID
    reason_digest: Digest


class ActorIdentityLinkReactivateRequest(CanonicalAuthorityRequest):
    """Canonical request facts for reactivating one actor identity link."""

    operation: Literal[AuthorityOperation.ACTOR_IDENTITY_LINK_REACTIVATE]
    identity_link_id: UUID
    reason_digest: Digest


AuthorityMutationRequest = Annotated[
    ServiceActorCreateRequest
    | AdminRoleGrantIssueRequest
    | AdminRoleGrantRevokeRequest
    | ProjectRoleGrantIssueRequest
    | ProjectRoleGrantRevokeRequest
    | ActorProfileSuspendRequest
    | ActorProfileReactivateRequest
    | ActorProfileDeactivateRequest
    | ActorIdentityLinkRevokeRequest
    | ActorIdentityLinkReactivateRequest,
    Field(discriminator="operation"),
]
_REQUEST_ADAPTER = TypeAdapter(AuthorityMutationRequest)

# Scalar mutations retain their original envelope. Project-role issuance also
# carries three <=20-item ASCII reference lists (<=120 chars each) and <=20
# UUID references. Its largest current canonical envelope is 8,626 bytes;
# 9 KiB admits that public contract without widening unrelated operations.
_AUTHORITY_REQUEST_MAX_BYTES = 2048
_PROJECT_ROLE_ISSUE_MAX_BYTES = 9 * 1024


def parse_authority_request(value: object) -> AuthorityMutationRequest:
    """Readmit input without exposing it in errors or this frame's locals."""
    admitted = None
    try:
        candidate = dict(value) if isinstance(value, Mapping) else None
        admitted = _REQUEST_ADAPTER.validate_python(candidate, strict=True)
        encoded = json.dumps(
            admitted.model_dump(mode="json", exclude_none=True),
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
        limit = (_PROJECT_ROLE_ISSUE_MAX_BYTES
                 if isinstance(admitted, ProjectRoleGrantIssueRequest)
                 else _AUTHORITY_REQUEST_MAX_BYTES)
        if len(encoded) > limit:
            admitted = None
    except Exception:  # noqa: BLE001 - Mapping and rejected values are untrusted
        admitted = None
    if admitted is None:
        # Diagnostic collectors may capture traceback locals. Drop rejected
        # payloads from this frame as well as suppressing validation exceptions.
        value = candidate = encoded = None
        raise TypeError("invalid authority mutation request")
    return admitted


def derive_reason_digest(reason: object) -> str:
    """Derive an internal digest from one bounded human mutation reason."""
    digest = None
    try:
        if type(reason) is str and 1 <= len(reason.encode("utf-8")) <= 500:
            digest = canonical_json_hash({"reason": reason})
    except Exception:  # noqa: BLE001 - raw human text must not escape diagnostics
        digest = None
    if digest is None:
        raise TypeError("invalid authority reason")
    return digest


def derive_service_identity_digest(issuer: object, subject: object) -> str:
    """Derive an internal identity reference from exact verified issuer facts."""
    digest = None
    try:
        if (
            type(issuer) is str
            and 1 <= len(issuer.encode("utf-8")) <= 200
            and type(subject) is str
            and 1 <= len(subject.encode("utf-8")) <= 200
        ):
            digest = canonical_json_hash({"issuer": issuer, "subject": subject})
    except Exception:  # noqa: BLE001 - verified identity text must not escape diagnostics
        digest = None
    if digest is None:
        raise TypeError("invalid verified service identity")
    return digest


class AuthorityResponseReference(BaseModel):
    """Internal typed reference returned for a committed mutation."""

    model_config = _MODEL_CONFIG

    resource_type: AuthorityResourceType
    resource_id: UUID
    version: Annotated[int, Field(gt=0)] | None = None
    http_status: Literal[200, 201]


class AuthorityClaimHandle(BaseModel):
    """Opaque single-use proof of a reservation claimed by this transaction."""

    model_config = _MODEL_CONFIG

    record_id: UUID
    idempotency_key: UUID
    actor_ref_kind: ActorReferenceKind
    actor_ref: Annotated[str, Field(max_length=100)]
    operation: AuthorityOperation
    request_digest: Digest


class ClaimedReservation(BaseModel):
    """A new reservation owned by the caller's current transaction."""

    model_config = _MODEL_CONFIG
    outcome: Literal["claimed"] = "claimed"
    claim: AuthorityClaimHandle


class ReplayedReservation(BaseModel):
    """The typed response reference from an exact committed retry."""

    model_config = _MODEL_CONFIG
    outcome: Literal["replay"] = "replay"
    response: AuthorityResponseReference


class MismatchedReservation(BaseModel):
    """A privacy-neutral signal that an existing request digest differs."""

    model_config = _MODEL_CONFIG
    outcome: Literal["mismatch"] = "mismatch"


AuthorityReservationResult = ClaimedReservation | ReplayedReservation | MismatchedReservation


class AuthorityInvalidationContext(BaseModel):
    """Caller-owned identifiers for one server-constructed invalidation event."""

    model_config = _MODEL_CONFIG

    event_id: UUID
    request_id: UUID
    correlation_id: UUID
    target_ref_kind: AuthorityResourceType | None = None
    target_ref_id: UUID | None = None
    project_role: ProjectRole | None = None
    future_obligation: Literal[
        "auth13_assignment", "rev_reviewer_obligation", "none"
    ] | None = None

    @model_validator(mode="after")
    def validate_target(self):
        if (self.target_ref_kind is None) != (self.target_ref_id is None):
            raise ValueError("invalid authority invalidation target")
        expected = {
            ProjectRole.SUBMITTER: "auth13_assignment",
            ProjectRole.REVIEWER: "rev_reviewer_obligation",
        }.get(self.project_role)
        if (self.project_role is None) != (self.future_obligation is None):
            raise ValueError("invalid authority invalidation projection")
        if expected is not None and self.future_obligation != expected:
            raise ValueError("invalid authority invalidation projection")
        return self


class AuthorityMismatchContext(BaseModel):
    """Privacy-bounded context for mismatch denial evidence."""

    model_config = _MODEL_CONFIG

    event_id: UUID
    request_id: UUID
    correlation_id: UUID
    matched_grant_id: UUID | None = None


class AuthorityCompletionResult(BaseModel):
    """Internal result after success, invalidation, and completion flush."""

    model_config = _MODEL_CONFIG

    response: AuthorityResponseReference
    success_event_id: UUID
    invalidation_event_id: UUID | None = None


class PendingAuthorityReservationError(RuntimeError):
    """The caller attempted to replay its own uncommitted reservation."""


class InvalidAuthorityClaimError(RuntimeError):
    """A stale, forged, completed, or wrong-namespace claim was supplied."""
