"""Task instructions shared by individual and bulk creation."""

from datetime import UTC, datetime
import unicodedata
from typing import Annotated

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator


class TaskCreate(BaseModel):
    """Task instructions only; source custody and record IDs are server-owned."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    external_task_id: str | None = Field(default=None, min_length=1, max_length=200)
    title: str = Field(min_length=1, max_length=255)
    description: str = Field(min_length=1, max_length=50000)
    task_type: str | None = Field(default=None, max_length=80)
    difficulty: str | None = Field(default=None, max_length=80)
    skill_tags: list[Annotated[str, Field(min_length=1, max_length=200)]] = Field(default_factory=list, max_length=100)
    estimated_time_minutes: int | None = Field(default=None, ge=1, le=525600)
    acceptance_criteria: str | None = Field(default=None, max_length=50000)
    rejection_criteria: str | None = Field(default=None, max_length=50000)

    deadline_at: AwareDatetime | None = None

    @field_validator("*", mode="after")
    @classmethod
    def valid_text(cls, value):
        """Reject text that cannot be retained faithfully as PostgreSQL UTF-8 content."""
        for item in value if isinstance(value, list) else [value]:
            if isinstance(item, str):
                if "\x00" in item:
                    raise ValueError("text must not contain NUL")
                try:
                    item.encode("utf-8")
                except UnicodeError as exc:
                    raise ValueError("text must contain valid Unicode") from exc
        return value

    @field_validator("external_task_id")
    @classmethod
    def exact_external_id(cls, value: str | None) -> str | None:
        """Preserve case-sensitive IDs while excluding whitespace and control ambiguity."""
        if value is None:
            return None
        if value != value.strip() or any(unicodedata.category(char) == "Cc" for char in value):
            raise ValueError("external_task_id must have no surrounding whitespace or control characters")
        return value

    @field_validator("title", "description")
    @classmethod
    def nonblank_instructions(cls, value: str) -> str:
        """Require usable task instructions without trimming or rewriting their text."""
        if not value.strip():
            raise ValueError("task instructions must not be blank")
        return value

    @field_validator("skill_tags")
    @classmethod
    def bounded_tags(cls, values: list[str]) -> list[str]:
        """Validate optional discovery tags without inferring skills or contributor authority."""
        if any(not value.strip() or len(value) > 200 for value in values):
            raise ValueError("skill_tags must contain nonblank strings of at most 200 characters")
        return values

    @field_validator("deadline_at", mode="before")
    @classmethod
    def parse_deadline(cls, value):
        if isinstance(value, str):
            try:
                return datetime.fromisoformat(value)
            except ValueError as exc:
                raise ValueError("use an ISO timestamp with a UTC offset") from exc
        return value

    @field_validator("deadline_at")
    @classmethod
    def normalize_deadline(cls, value: datetime | None) -> datetime | None:
        return value.astimezone(UTC) if value is not None else None
