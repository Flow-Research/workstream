"""Task instructions for creation, import and editing an existing draft."""

import unicodedata
from datetime import UTC, datetime
from typing import Annotated

from pydantic import (
    AfterValidator, AwareDatetime, BaseModel, BeforeValidator, ConfigDict, Field,
    field_validator, with_config,
)
from typing_extensions import TypedDict

from app.core.financial_wire import TaskSize


def _stored_text(value: str) -> str:
    """Require text representable in PostgreSQL without rewriting it."""
    if "\x00" in value:
        raise ValueError("text must not contain NUL")
    try:
        value.encode("utf-8")
    except UnicodeError as exc:
        raise ValueError("text must contain valid Unicode") from exc
    return value


def _nonblank(value: str) -> str:
    if not value.strip():
        raise ValueError("text must not be blank")
    return value


def _parse_deadline(value):
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value)
        except ValueError as exc:
            raise ValueError("use an ISO timestamp with a UTC offset") from exc
    return value


def _utc(value: datetime) -> datetime:
    return value.astimezone(UTC)


Title = Annotated[str, Field(min_length=1, max_length=255), AfterValidator(_stored_text), AfterValidator(_nonblank)]
Description = Annotated[str, Field(min_length=1, max_length=50000), AfterValidator(_stored_text), AfterValidator(_nonblank)]
Label = Annotated[str, Field(max_length=80), AfterValidator(_stored_text)]
Criteria = Annotated[str, Field(max_length=50000), AfterValidator(_stored_text)]
SkillTag = Annotated[str, Field(min_length=1, max_length=200), AfterValidator(_stored_text), AfterValidator(_nonblank)]
SkillTags = Annotated[list[SkillTag], Field(max_length=100)]
EstimatedMinutes = Annotated[int, Field(ge=1, le=525600)]
Deadline = Annotated[AwareDatetime, BeforeValidator(_parse_deadline), AfterValidator(_utc)]


class TaskTransitionRequest(BaseModel):
    """Optional reason for a single-task command or batch publication."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    reason: Annotated[str, Field(max_length=1000), AfterValidator(_stored_text)] | None = None


class TaskCreate(BaseModel):
    """Task instructions only; source custody and record IDs are server-owned."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    external_task_id: str | None = Field(default=None, min_length=1, max_length=200)
    task_size: TaskSize = "small"
    title: Title
    description: Description
    task_type: Label | None = None
    difficulty: Label | None = None
    skill_tags: SkillTags = Field(default_factory=list)
    estimated_time_minutes: EstimatedMinutes | None = None
    acceptance_criteria: Criteria | None = None
    rejection_criteria: Criteria | None = None
    deadline_at: Deadline | None = None

    @field_validator("external_task_id")
    @classmethod
    def exact_external_id(cls, value: str | None) -> str | None:
        """Preserve case-sensitive IDs while excluding whitespace and control ambiguity."""
        if value is None:
            return None
        if value != value.strip() or any(unicodedata.category(char) == "Cc" for char in value):
            raise ValueError("external_task_id must have no surrounding whitespace or control characters")
        return _stored_text(value)


@with_config(ConfigDict(extra="forbid", strict=True, json_schema_extra={"minProperties": 1}))
class TaskDraftChanges(TypedDict, total=False):
    """Only supplied fields change. Nullable fields may be cleared explicitly."""

    title: Title
    description: Description
    task_size: TaskSize
    task_type: Label | None
    difficulty: Label | None
    skill_tags: SkillTags
    estimated_time_minutes: EstimatedMinutes | None
    acceptance_criteria: Criteria | None
    rejection_criteria: Criteria | None
    deadline_at: Deadline | None
