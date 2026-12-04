"""Public API schemas and command protocol for single-use upload authorization."""

from __future__ import annotations

from typing import Literal, Protocol
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StrictInt, field_validator

from app.modules.artifacts.api.submission_archive import MAXIMUM_SUBMISSION_ZIP_BYTES
from app.modules.artifacts.api.submission_intake import (
    MAXIMUM_SUBMISSION_FEEDBACK_BYTES,
    Sha256,
    SubmissionFindingResponseInput,
)


class SubmissionUploadAuthorizationRequest(BaseModel):
    """Metadata-only request to authorize one exact direct raw-ZIP submission upload."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    assignment_id: UUID
    byte_count: StrictInt = Field(ge=1, le=MAXIMUM_SUBMISSION_ZIP_BYTES)
    sha256: Sha256
    feedback: str | None = Field(default=None, max_length=MAXIMUM_SUBMISSION_FEEDBACK_BYTES)
    finding_responses: tuple[SubmissionFindingResponseInput, ...] = Field(
        default=(), max_length=100
    )

    @field_validator("feedback")
    @classmethod
    def validate_feedback(cls, value: str | None) -> str | None:
        """Accept null or nonempty printable ASCII without leading/trailing whitespace."""
        if value is None:
            return None
        if (
            len(value) == 0
            or value != value.strip()
            or any(not 32 <= ord(char) <= 126 for char in value)
        ):
            raise ValueError(
                "feedback must be nonempty printable ASCII without leading or trailing whitespace"
            )
        return value

    @field_validator("finding_responses")
    @classmethod
    def unique_finding_ids(
        cls, value: tuple[SubmissionFindingResponseInput, ...],
    ) -> tuple[SubmissionFindingResponseInput, ...]:
        """Reject duplicate finding_id entries cleanly at the API schema boundary."""
        seen: set[UUID] = set()
        for item in value:
            if item.finding_id in seen:
                raise ValueError("finding_responses cannot contain duplicate finding_id values")
            seen.add(item.finding_id)
        return value


class SubmissionUploadAuthorizationResponse(BaseModel):
    """Committed single-use upload authorization descriptor returned by the API."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    authorization_id: UUID
    generation: StrictInt = Field(ge=1)
    task_id: UUID
    assignment_id: UUID
    idempotency_key: UUID
    byte_count: StrictInt = Field(ge=1, le=MAXIMUM_SUBMISSION_ZIP_BYTES)
    sha256: Sha256
    feedback: str | None
    expires_at: AwareDatetime
    token_type: Literal["SubmissionUpload"] = "SubmissionUpload"
    upload_token: str = Field(repr=False)
    upload_path: str


class SubmissionUploadAuthorizationCommand(Protocol):
    """Issue or rotate one single-use upload authorization under current Flow authority."""

    async def authorize(
        self,
        *,
        task_id: UUID,
        idempotency_key: UUID,
        payload: SubmissionUploadAuthorizationRequest,
    ) -> SubmissionUploadAuthorizationResponse:
        """Return committed upload authorization or raise SubmissionIntakeFailure."""
        ...
