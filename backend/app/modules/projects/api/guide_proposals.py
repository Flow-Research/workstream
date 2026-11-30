"""Exact, bounded contracts for unified proposal review and decisions."""

from __future__ import annotations

from typing import Annotated, Literal, Protocol, TYPE_CHECKING, TypeVar
from uuid import UUID
import json
import unicodedata

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.core.hashing import canonical_json_hash
from app.modules.checkers.api.external_policy import (
    ExternalCheckerImageAttachment,
    ExternalCheckerPolicyCompileRequest,
)
from app.modules.projects.api.compilation_identity import CompilationComponentHashes

if TYPE_CHECKING:
    from app.modules.projects.api.guide_proposal_package import GuideProposalReviewPackage

Digest = Annotated[str, Field(pattern=r"^sha256:[0-9a-f]{64}$")]


class GuideProposalSelection(BaseModel):
    """Select a compilation explicitly; never silently substitute the latest one."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    project_id: UUID
    guide_id: UUID
    compilation_id: UUID


class GuideProposalTarget(GuideProposalSelection):
    """The exact displayed source and all independently approved components."""

    result_schema_version: Literal["project_guide_check_specification.v1"] = (
        "project_guide_check_specification.v1"
    )
    guide_version: str = Field(min_length=1, max_length=50)
    source_snapshot_id: UUID
    source_snapshot_hash: Digest
    setup_run_id: UUID
    setup_generation: Annotated[int, Field(strict=True, gt=0)]
    finalization_id: UUID
    finalization_facts_digest: Digest
    result_hash: Digest
    component_hashes: CompilationComponentHashes
    artifact_policy_id: UUID | None
    artifact_policy_hash: Digest | None
    artifact_projection_operation_id: UUID | None
    artifact_projection_output_digest: Digest | None

    @model_validator(mode="after")
    def complete_policy_identity(self):
        """A blocked proposal has no policy; a ready one has the complete tuple."""
        values = (
            self.artifact_policy_id,
            self.artifact_policy_hash,
            self.artifact_projection_operation_id,
            self.artifact_projection_output_digest,
        )
        if any(value is None for value in values) and not all(value is None for value in values):
            raise ValueError("artifact policy identity must be complete or absent")
        return self

    @property
    def digest(self) -> str:
        """Bind the complete displayed identity with one canonical digest."""
        return canonical_json_hash(self.model_dump(mode="json"))


class GuideProposalApprovalInput(BaseModel):
    """Approve only the displayed target, with an exact warning acknowledgment."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    target: GuideProposalTarget
    pre_submit_attachments: tuple[ExternalCheckerImageAttachment, ...] = Field(min_length=1, max_length=1)
    post_submit_attachments: tuple[ExternalCheckerImageAttachment, ...] = Field(min_length=1, max_length=1)
    acknowledged_warning_hashes: tuple[Digest, ...] = Field(default=(), max_length=200)
    expected_previous_approval_operation_id: UUID | None = None
    expected_previous_approval_output_digest: Digest | None = None

    @model_validator(mode="after")
    def complete_previous_approval(self):
        """Bind replacement to both the prior operation and its immutable output."""
        if (self.expected_previous_approval_operation_id is None) != (
            self.expected_previous_approval_output_digest is None
        ):
            raise ValueError("previous approval identity must be complete or absent")
        if len(set(self.acknowledged_warning_hashes)) != len(self.acknowledged_warning_hashes):
            raise ValueError("warning acknowledgments must be unique")
        ExternalCheckerPolicyCompileRequest(
            pre_submit_attachments=self.pre_submit_attachments,
            post_submit_attachments=self.post_submit_attachments,
        )
        if len(json.dumps(self.model_dump(mode="json"), ensure_ascii=False, allow_nan=False).encode("utf-8")) > 1_048_576:
            raise ValueError("approval request exceeds byte limit")
        return self


class GuideProposalApproval(GuideProposalApprovalInput):
    """Canonical approval command with transport-validated replay identity."""

    idempotency_key: UUID


class GuideProposalCorrectionInput(BaseModel):
    """Request correction of a known finalized result, not an uncertain attempt."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    target: GuideProposalTarget
    reason: str = Field(min_length=1, max_length=4000)

    @field_validator("reason")
    @classmethod
    def normalize_reason(cls, value: str) -> str:
        """Normalize feedback while rejecting controls and unrepresentable text."""
        normalized = unicodedata.normalize("NFC", value).strip()
        if not normalized or any(
            unicodedata.category(char) in {"Cc", "Cs"} and char not in "\n\t" for char in normalized
        ):
            raise ValueError("correction reason must be bounded meaningful text")
        if len(normalized.encode("utf-8")) > 16000:
            raise ValueError("correction reason exceeds its byte limit")
        return normalized


class GuideProposalCorrection(GuideProposalCorrectionInput):
    """Canonical correction command with transport-validated replay identity."""

    idempotency_key: UUID


class GuideProposalDispatchResponse(BaseModel):
    """Public manual-dispatch state without provider or source access identifiers."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    correction_operation_id: UUID
    setup_run_id: UUID
    setup_generation: Annotated[int, Field(strict=True, gt=0)]
    status: str


class GuideProposalApprovalReceipt(BaseModel):
    """Immutable approval output identity; product rows keep their lifecycle."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    operation_id: UUID
    target_digest: Digest
    artifact_policy_id: UUID
    effective_policy_id: UUID
    effective_policy_hash: Digest
    pre_submit_policy_id: UUID
    pre_submit_bundle_hash: Digest
    effective_pre_submit_plan_hash: Digest
    acknowledged_warning_hashes: tuple[Digest, ...] = Field(max_length=200)

    @model_validator(mode="after")
    def require_record_ids(self):
        """Persisted approval outputs use only Workstream UUIDv7 identities."""
        if any(
            value.version != 7
            for value in (
                self.operation_id,
                self.artifact_policy_id,
                self.effective_policy_id,
                self.pre_submit_policy_id,
            )
        ):
            raise ValueError("proposal approval record identities must be UUIDv7")
        return self


class GuideProposalCorrectionReceipt(BaseModel):
    """One successor allocated for an exact known predecessor."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    operation_id: UUID
    target_digest: Digest
    successor_setup_run_id: UUID
    successor_setup_generation: Annotated[int, Field(strict=True, gt=0)]
    feedback_hash: Digest
    status: Literal["correction_requested"] = "correction_requested"

    @model_validator(mode="after")
    def require_record_ids(self):
        """Persisted correction and successor identities are Workstream UUIDv7."""
        if self.operation_id.version != 7 or self.successor_setup_run_id.version != 7:
            raise ValueError("proposal correction record identities must be UUIDv7")
        return self


class MissingCheckerCapability(BaseModel):
    """Bounded manager feedback from the approved compilation's missing checks."""

    model_config = ConfigDict(extra="forbid", frozen=True, revalidate_instances="always")
    requirement_id: str = Field(pattern=r"^[a-z][a-z0-9_.-]{0,99}$", strict=True)
    stage: Literal["pre_submit", "post_submit"]
    title: str = Field(min_length=1, max_length=1000, strict=True)


class GuideProposalError(RuntimeError):
    """Bounded failure; the caller must roll back its root transaction."""

    def __init__(
        self,
        code: Literal[
            "authority_unavailable",
            "proposal_unavailable",
            "proposal_stale",
            "approval_blocked",
            "correction_unsupported",
            "operation_conflict",
            "storage_unavailable",
        ],
        *,
        missing_capabilities: tuple[MissingCheckerCapability, ...] = (),
    ) -> None:
        if (
            type(missing_capabilities) is not tuple
            or len(missing_capabilities) > 200
            or (missing_capabilities and code != "approval_blocked")
        ):
            raise ValueError("invalid missing capability refusal")
        self.missing_capabilities = tuple(
            MissingCheckerCapability.model_validate(item) for item in missing_capabilities
        )
        self.code = code
        super().__init__(code)


# Composition binds external capabilities; the public PROJECTS contract imports no other owner.
_ActorT = TypeVar("_ActorT", contravariant=True)


class GuideProposalOperationsPort(Protocol[_ActorT]):
    """Caller-owned transaction for exact finalized proposal operations."""

    async def review_package(
        self,
        selection: GuideProposalSelection,
        *,
        actor: _ActorT,
        request_id: UUID,
    ) -> "GuideProposalReviewPackage": ...

    async def approve(
        self,
        command: GuideProposalApproval,
        *,
        actor: _ActorT,
        request_id: UUID,
    ) -> GuideProposalApprovalReceipt: ...

    async def request_correction(
        self,
        command: GuideProposalCorrection,
        *,
        actor: _ActorT,
        request_id: UUID,
    ) -> GuideProposalCorrectionReceipt: ...


class GuideCompilationDispatchPort(Protocol[_ActorT]):
    """Own human correction admission and publication after commit."""

    async def request_initial(
        self, project_id: UUID, guide_id: UUID, idempotency_key: UUID, *, actor: _ActorT,
        inference_required: bool,
    ) -> "GuideCompilationDispatchResponse": ...

    async def dispatch(
        self,
        selection: GuideProposalSelection,
        correction_operation_id: UUID,
        *,
        actor: _ActorT,
    ) -> GuideProposalDispatchResponse: ...


class GuideSetupRequest(BaseModel):
    """Explicit setup mode selection for a project guide."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    mode: Literal["assistant", "manager_authored"] = Field(
        default="assistant",
        description=(
            "Choose 'assistant' to run the configured LLM setup agent, or "
            "'manager_authored' to compile uploaded manager rules without model inference."
        ),
    )


class GuideCompilationDispatchResponse(BaseModel):
    """An explicit initial request's durable dispatch state, without runtime selectors."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    operation_id: UUID
    setup_run_id: UUID
    setup_generation: int = Field(ge=1)
    status: str
