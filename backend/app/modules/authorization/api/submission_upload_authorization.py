"""Public authorization contracts for single-use submission upload credentials."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import hashlib
import re
from typing import Protocol
from uuid import UUID

UPLOAD_TOKEN_SCHEME = "SubmissionUpload"
UPLOAD_TOKEN_PREFIX = "wsu1"
UPLOAD_TOKEN_DOMAIN = b"workstream:submission-upload:credential:v1\x00"

_UUID_LOWER_RE = r"[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}"
_TOKEN_RE = re.compile(rf"^wsu1\.({_UUID_LOWER_RE})\.([A-Za-z0-9_-]{{43}})$")


class UploadAuthorizationError(RuntimeError):
    """Base error for single-use upload credential lifecycle."""


class UploadAuthorizationAuthorityDenied(UploadAuthorizationError):
    """Caller lacks current Submitter authority or visibility."""


class UploadAuthorizationBindingConflict(UploadAuthorizationError):
    """Idempotency key is already bound to different submission inputs."""


class UploadAuthorizationOperationExists(UploadAuthorizationError):
    """Idempotency key already owns a submission intake operation."""


class UploadAuthorizationBudgetExhausted(UploadAuthorizationError):
    """Assignment retained authorization key or generation budget is exhausted."""


class UploadAuthorizationUnauthorized(UploadAuthorizationError):
    """Presented upload token is invalid, expired, revoked, spent, or mismatched."""


@dataclass(frozen=True, slots=True)
class ParsedUploadToken:
    """Syntax-validated token locator and digest; never grants authority."""

    authorization_id: UUID
    token_hash: str


@dataclass(frozen=True, slots=True)
class UploadAuthorizationLocator:
    """Non-authoritative locator facts used to establish canonical T1 lock order."""

    authorization_id: UUID
    project_id: UUID
    task_id: UUID
    assignment_id: UUID
    actor_profile_id: UUID
    identity_link_id: UUID
    idempotency_key: UUID
    issuing_grant_id: UUID
    byte_count: int
    sha256: str
    feedback: str | None
    metadata_sha256: str
    generation: int
    finding_responses_json: list[dict[str, str]] | None = None


@dataclass(frozen=True, slots=True)
class IssuedUploadAuthorization:
    """Committed issuance result; upload_token is excluded from repr."""

    authorization_id: UUID
    generation: int
    task_id: UUID
    assignment_id: UUID
    idempotency_key: UUID
    byte_count: int
    sha256: str
    feedback: str | None
    expires_at: datetime
    token_type: str
    upload_token: str = ""
    upload_path: str = ""

    def __repr__(self) -> str:
        return (
            f"IssuedUploadAuthorization(authorization_id={self.authorization_id!r}, "
            f"generation={self.generation!r}, task_id={self.task_id!r})"
        )


@dataclass(frozen=True, slots=True)
class LockedUploadAuthorization:
    """Verified, FOR UPDATE-locked credential facts returned to ART in T1."""

    authorization_id: UUID
    project_id: UUID
    actor_profile_id: UUID
    identity_link_id: UUID
    issuing_grant_id: UUID
    byte_count: int
    sha256: str


@dataclass(frozen=True, slots=True)
class ConsumedUploadAuthorization:
    """Exact consumed credential binding persisted atomically in T1."""

    authorization_id: UUID
    generation: int
    issuing_grant_id: UUID
    byte_count: int
    sha256: str


def hash_upload_token(raw_token: str) -> str:
    """Compute the domain-separated SHA-256 digest of a raw ASCII upload token."""
    digest = hashlib.sha256(UPLOAD_TOKEN_DOMAIN + raw_token.encode("ascii")).hexdigest()
    return f"sha256:{digest}"


def parse_upload_token(raw_token: str) -> ParsedUploadToken | None:
    """Validate bounded syntax and return locator + digest without touching the DB."""
    if not isinstance(raw_token, str) or len(raw_token) != 85:
        return None
    match = _TOKEN_RE.fullmatch(raw_token)
    if match is None:
        return None
    try:
        authorization_id = UUID(match.group(1))
    except ValueError:
        return None
    if authorization_id.version != 7:
        return None
    return ParsedUploadToken(
        authorization_id=authorization_id,
        token_hash=hash_upload_token(raw_token),
    )


class SubmissionUploadAuthorizationPort(Protocol):
    """Public port for consuming and checking single-use upload credentials in T1."""

    async def has_reserved_key(self, actor_id: UUID, idempotency_key: UUID) -> bool: ...

    async def lock_and_verify_unused(
        self,
        *,
        parsed: ParsedUploadToken,
        task_id: UUID,
        assignment_id: UUID,
        idempotency_key: UUID,
        feedback: str | None,
        metadata_sha256: str,
        declared_raw_bytes: int,
    ) -> LockedUploadAuthorization: ...

    async def mark_consumed(
        self,
        authorization_id: UUID,
        *,
        operation_id: UUID,
    ) -> ConsumedUploadAuthorization: ...
