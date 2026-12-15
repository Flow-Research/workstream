"""Public wire contracts and typed domain errors for the human review lifecycle."""

from __future__ import annotations

from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator, model_validator

_STRICT = ConfigDict(extra="forbid", frozen=True)


class ReviewDomainError(RuntimeError):
    """Typed review lifecycle error mapped directly to canonical API error envelopes."""

    def __init__(self, code: str, message: str, *, status_code: int = 409, retryable: bool = False):
        """Store machine-readable error code, message, HTTP status, and retryability."""
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.retryable = retryable


def _nonblank_utf8(value: str, *, max_bytes: int, field_name: str) -> str:
    """Validate that a string is nonblank and within the UTF-8 byte limit."""
    stripped = value.strip()
    if not stripped:
        raise ValueError(f"{field_name} must be nonblank")
    if len(value.encode("utf-8")) > max_bytes:
        raise ValueError(f"{field_name} exceeds {max_bytes} UTF-8 bytes")
    return value


class ReviewOffer(BaseModel):
    """Queued submission offer presented to an eligible reviewer."""

    model_config = _STRICT

    project_id: UUID
    queue_entry_id: UUID
    task_id: UUID
    submission_id: UUID
    submission_version: int = Field(gt=0)
    queued_at: AwareDatetime
    routing_mode: Literal["open", "preferred"]
    preference_expires_at: AwareDatetime | None


class ReviewLeaseSummary(BaseModel):
    """Summary of an active or issued exclusive review lease."""

    model_config = _STRICT

    lease_id: UUID
    project_id: UUID
    queue_entry_id: UUID
    task_id: UUID
    submission_id: UUID
    submission_version: int = Field(gt=0)
    packet_manifest_id: UUID
    claimed_at: AwareDatetime
    expires_at: AwareDatetime


class CurrentReviewWorkNone(BaseModel):
    """Response indicating no active lease or eligible offer exists."""

    model_config = _STRICT

    selection: Literal["none"] = "none"


class CurrentReviewWorkOffer(BaseModel):
    """Response presenting the next eligible review queue offer."""

    model_config = _STRICT

    selection: Literal["offer"] = "offer"
    offer: ReviewOffer


class CurrentReviewWorkActiveLease(BaseModel):
    """Response returning the reviewer's currently active review lease."""

    model_config = _STRICT

    selection: Literal["active_lease"] = "active_lease"
    lease: ReviewLeaseSummary


CurrentReviewWork = Annotated[
    CurrentReviewWorkNone | CurrentReviewWorkOffer | CurrentReviewWorkActiveLease,
    Field(discriminator="selection"),
]


class ReviewClaimRequest(BaseModel):
    """Request payload for claiming a queued review offer."""

    model_config = _STRICT

    project_id: UUID
    queue_entry_id: UUID


class ReviewLeaseReceipt(ReviewLeaseSummary):
    """Receipt returned after claiming a review lease."""

    status: Literal["active", "consumed", "released", "expired", "revoked"]


class ReviewReleaseRequest(BaseModel):
    """Request payload for voluntary or Operator-forced lease release."""

    model_config = _STRICT

    reason: str = Field(min_length=1, max_length=512)

    @field_validator("reason")
    @classmethod
    def check_reason(cls, value: str) -> str:
        """Ensure release reason is nonblank and within UTF-8 bounds."""
        return _nonblank_utf8(value, max_bytes=512, field_name="reason")


class LeaseReleaseReceipt(BaseModel):
    """Receipt returned after releasing or revoking a review lease."""

    model_config = _STRICT

    lease_id: UUID
    status: Literal["released", "revoked"] = "released"
    close_reason: Literal["manual_release", "admin_override"]
    closed_at: AwareDatetime


class DeclinePreferenceRequest(BaseModel):
    """Empty request body for declining a preferred-reviewer offer."""

    model_config = _STRICT


class PreferenceReceipt(BaseModel):
    """Receipt returned when a preferred-reviewer queue entry opens to the pool."""

    model_config = _STRICT

    queue_entry_id: UUID
    routing_mode: Literal["open"] = "open"
    routing_generation: int = Field(ge=1)
    queued_at: AwareDatetime


class ReviewContext(BaseModel):
    """Complete locked context bundle for an active human review lease."""

    model_config = _STRICT

    lease: dict[str, Any]
    queue: dict[str, Any]
    task: dict[str, Any]
    submission: dict[str, Any]
    guide: dict[str, Any]
    policies: dict[str, Any]
    compensation: dict[str, Any]
    checker: dict[str, Any]
    packet: dict[str, Any]
    history: dict[str, Any]
    revision: dict[str, Any] | None
    lifecycle_contract: Literal["human_review_v0_1"] = "human_review_v0_1"


class ClientReviewFindingInput(BaseModel):
    """Structured finding submitted by a reviewer alongside a decision."""

    model_config = _STRICT

    finding_kind: Literal["blocking", "advisory"]
    area: str = Field(min_length=1, max_length=200)
    issue: str = Field(min_length=1, max_length=4000)
    required_fix: str = Field(min_length=1, max_length=4000)

    @field_validator("area", "issue", "required_fix")
    @classmethod
    def nonblank(cls, value: str) -> str:
        """Reject whitespace-only finding text fields."""
        if not value.strip():
            raise ValueError("field must be nonblank")
        return value


class ClientFindingResolutionInput(BaseModel):
    """Reviewer resolution for a prior human-review finding."""

    model_config = _STRICT

    finding_id: UUID
    result: Literal["resolved", "unresolved", "not_applicable"]
    rationale: str = Field(min_length=1, max_length=4000)

    @field_validator("rationale")
    @classmethod
    def nonblank(cls, value: str) -> str:
        """Reject whitespace-only resolution rationale."""
        if not value.strip():
            raise ValueError("rationale must be nonblank")
        return value


class ReviewDecisionRequestBody(BaseModel):
    """Request payload for submitting an immutable human review decision."""

    model_config = _STRICT

    decision: Literal["accept", "needs_revision", "reject"]
    summary: str = Field(min_length=1, max_length=4000)
    findings: tuple[ClientReviewFindingInput, ...] = Field(default=(), max_length=100)
    resolutions: tuple[ClientFindingResolutionInput, ...] = Field(default=(), max_length=100)

    @field_validator("summary")
    @classmethod
    def nonblank_summary(cls, value: str) -> str:
        """Reject whitespace-only review decision summary."""
        if not value.strip():
            raise ValueError("summary must be nonblank")
        return value

    @model_validator(mode="after")
    def unique_resolution_ids(self) -> ReviewDecisionRequestBody:
        """Reject duplicate prior finding IDs in resolutions."""
        ids = [r.finding_id for r in self.resolutions]
        if len(ids) != len(set(ids)):
            raise ValueError("duplicate finding_id in resolutions")
        return self


class ReviewDecisionRevisionSummary(BaseModel):
    """Summary of revision preparation or exhaustion caused by needs_revision."""

    model_config = _STRICT

    disposition: Literal["ready", "context_blocked", "exhausted"]
    source_review_id: UUID
    preparation_id: UUID | None
    preparation_sha256: str | None
    exhaustion_id: UUID | None
    next_revision_round: int | None


class ReviewDecisionReceipt(BaseModel):
    """Immutable receipt returned when a human review decision commits."""

    model_config = _STRICT

    review_id: UUID
    decision: Literal["accept", "needs_revision", "reject"]
    submission_id: UUID
    submission_version: int = Field(gt=0)
    lease_id: UUID
    completed_at: AwareDatetime
    reviewer_contribution_id: UUID
    reviewer_award_ids: tuple[UUID, ...]
    final_acceptance_id: UUID | None
    submitter_contribution_id: UUID | None
    submitter_award_ids: tuple[UUID, ...]
    submission_outcome: Literal["accepted", "needs_revision", "rejected"]
    submission_reason: Literal["human_review_rejected", "revision_limit_reached"] | None
    assignment_status: Literal["completed", "active", "revision_exhausted", "review_rejected"]
    task_status: Literal["accepted", "needs_revision", "ready"]
    revision: ReviewDecisionRevisionSummary | None


class ReviewChainItem(BaseModel):
    """Single historical review entry in a task's bounded review chain."""

    model_config = _STRICT

    review_id: UUID
    submission_id: UUID
    submission_version: int = Field(gt=0)
    assignment_id: UUID
    reviewer_id: UUID
    decision: Literal["accept", "needs_revision", "reject"]
    summary: str
    completed_at: AwareDatetime
    findings: tuple[dict[str, Any], ...]
    resolutions: tuple[dict[str, Any], ...]
    responses: tuple[dict[str, Any], ...]


class ReviewChainPage(BaseModel):
    """Paginated response of bounded human-review history for a task."""

    model_config = _STRICT

    items: tuple[ReviewChainItem, ...]
    next_cursor: str | None


class AdminReviewQueueItem(BaseModel):
    """Operator-visible summary of one project review queue entry."""

    model_config = _STRICT

    queue_entry_id: UUID
    task_id: UUID
    submission_id: UUID
    submission_version: int = Field(gt=0)
    queue_state: Literal["pending", "leased", "closed"]
    routing_mode: Literal["open", "preferred"]
    preferred_reviewer_id: UUID | None
    preference_expires_at: AwareDatetime | None
    active_lease_id: UUID | None
    queued_at: AwareDatetime
    closed_at: AwareDatetime | None
    closed_reason: str | None


class AdminReviewQueuePage(BaseModel):
    """Paginated Operator response listing project review queue entries."""

    model_config = _STRICT

    project_id: UUID
    items: tuple[AdminReviewQueueItem, ...]
    next_cursor: str | None


ReviewLifecyclePhase = Literal["disabled", "shadow", "live", "draining"]


class ReviewLifecycleStatusResponse(BaseModel):
    """System-Operator observation of the sole joint review lifecycle controller."""

    model_config = _STRICT

    singleton_id: UUID
    phase: ReviewLifecyclePhase
    generation: int = Field(ge=0, le=9_223_372_036_854_775_807)
    new_effects_enabled: bool
    fulfillment_source_instance_id: UUID | None
    allowed_next_phases: tuple[ReviewLifecyclePhase, ...]
    last_transition_id: UUID | None
    last_transition_operation_id: UUID | None
    last_transition_at: AwareDatetime | None
    created_at: AwareDatetime


class ReviewLifecycleTransitionRequest(BaseModel):
    """Explicit system-Operator transition request for the joint lifecycle controller."""

    model_config = _STRICT

    expected_generation: int = Field(ge=0, lt=9_223_372_036_854_775_807)
    current_phase: ReviewLifecyclePhase
    target_phase: ReviewLifecyclePhase
    reason: str = Field(min_length=1, max_length=512)

    @field_validator("reason")
    @classmethod
    def nonblank_reason(cls, value: str) -> str:
        """Reject whitespace-only or NUL-containing lifecycle transition reasons."""
        if "\x00" in value:
            raise ValueError("reason must not contain NUL characters")
        return _nonblank_utf8(value, max_bytes=2048, field_name="reason")

    @model_validator(mode="after")
    def validate_transition_shape(self) -> ReviewLifecycleTransitionRequest:
        """Require a real phase change and generation-zero disabled invariant."""
        if self.current_phase == self.target_phase:
            raise ValueError("lifecycle transition must change phase")
        if self.expected_generation == 0 and self.current_phase != "disabled":
            raise ValueError("generation zero must be disabled")
        return self


class ReviewLifecycleTransitionResponse(BaseModel):
    """Immutable receipt returned when a joint review lifecycle transition commits or replays."""

    model_config = _STRICT

    operation_id: UUID
    singleton_id: UUID
    previous_phase: ReviewLifecyclePhase
    phase: ReviewLifecyclePhase
    generation: int = Field(gt=0)
    new_effects_enabled: bool
    authorization_decision_event_id: UUID
    created_at: AwareDatetime
    replayed: bool
