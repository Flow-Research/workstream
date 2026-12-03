"""Auth actor schemas used by API dependencies and responses."""

from __future__ import annotations

from typing import Literal
from uuid import NAMESPACE_URL, uuid5

from pydantic import BaseModel, ConfigDict, Field


SubjectKind = Literal["human", "service", "agent", "space"]
MAX_VERIFIED_IDENTITY_ANCHOR_CHARACTERS = 200
MAX_VERIFIED_ISSUED_AT = 2**63 - 1


class VerifiedIssuerToken(BaseModel):
    """Canonical identity and coarse-access claims from a verified issuer token."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    issuer: str = Field(min_length=1, max_length=MAX_VERIFIED_IDENTITY_ANCHOR_CHARACTERS)
    subject: str = Field(min_length=1, max_length=MAX_VERIFIED_IDENTITY_ANCHOR_CHARACTERS)
    audience: tuple[str, ...]
    expires_at: int
    issued_at: int = Field(strict=True, ge=0, le=MAX_VERIFIED_ISSUED_AT)
    not_before: int | None = None
    token_id: str
    subject_kind: SubjectKind
    scopes: frozenset[str]
    email: str | None = Field(default=None, strict=True, min_length=1, max_length=320, pattern=r"^[^\x00\r\n]+$")
    email_verified: bool = Field(default=False, strict=True)
    name: str | None = Field(default=None, strict=True, min_length=1, max_length=200, pattern=r"^[^\x00\r\n]+$")
    delegation_id: str | None = Field(
        default=None, strict=True, min_length=1, max_length=200, pattern=r"^[^\x00\r\n]+$"
    )
    space_id: str | None = Field(
        default=None, strict=True, min_length=1, max_length=200, pattern=r"^[^\x00\r\n]+$"
    )
    actor_subject: str | None = Field(
        default=None, strict=True, min_length=1, max_length=200, pattern=r"^[^\x00\r\n]+$"
    )


class AuthVerificationResult(BaseModel):
    """Canonical verified identity; product authority is resolved by AUTH."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    token: VerifiedIssuerToken


def actor_id_from_external_identity(issuer: str, subject: str) -> str:
    """Build the historical stable actor identifier from issuer and subject."""
    return str(uuid5(NAMESPACE_URL, f"{issuer}:{subject}"))
