"""Public authorization contracts for single-use guide document upload credentials."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import hashlib
import json
import re
from uuid import UUID

GUIDE_UPLOAD_TOKEN_SCHEME = "GuideDocumentUpload"
GUIDE_UPLOAD_TOKEN_PREFIX = "wsg1"
GUIDE_UPLOAD_TOKEN_DOMAIN = b"workstream:guide-document-upload:credential:v1\x00"

_UUID_LOWER_RE = r"[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}"
_TOKEN_RE = re.compile(rf"^wsg1\.({_UUID_LOWER_RE})\.([A-Za-z0-9_-]{{43}})$")


class GuideUploadAuthorizationError(RuntimeError):
    """Base error for single-use guide document upload credential lifecycle."""


class GuideUploadAuthorizationAuthorityDenied(GuideUploadAuthorizationError):
    """Caller lacks current guide-ingest authority or visibility."""


class GuideUploadAuthorizationBindingConflict(GuideUploadAuthorizationError):
    """Idempotency key is already bound to different guide document upload inputs."""


class GuideUploadAuthorizationAlreadyConsumed(GuideUploadAuthorizationError):
    """Idempotency key has already been consumed by a committed guide document upload."""


class GuideUploadAuthorizationBudgetExhausted(GuideUploadAuthorizationError):
    """Document retained authorization key or generation budget is exhausted."""


class GuideUploadAuthorizationUnauthorized(GuideUploadAuthorizationError):
    """Presented guide upload token is invalid, expired, revoked, spent, or mismatched."""


@dataclass(frozen=True, slots=True)
class ParsedGuideUploadToken:
    """Syntax-validated token locator and digest; never grants authority."""

    authorization_id: UUID
    token_hash: str


@dataclass(frozen=True, slots=True)
class IssuedGuideUploadAuthorization:
    """Committed issuance result; upload_token is excluded from repr."""

    authorization_id: UUID
    generation: int
    project_id: UUID
    guide_id: UUID
    document_id: UUID
    idempotency_key: UUID
    media_type: str
    byte_count: int
    sha256: str
    expires_at: datetime
    token_type: str
    upload_token: str = ""
    upload_path: str = ""

    def __repr__(self) -> str:
        return (
            f"IssuedGuideUploadAuthorization(authorization_id={self.authorization_id!r}, "
            f"generation={self.generation!r}, document_id={self.document_id!r})"
        )


@dataclass(frozen=True, slots=True)
class LockedGuideUploadAuthorization:
    """Verified, FOR UPDATE-locked credential facts returned to the guide upload route."""

    authorization_id: UUID
    project_id: UUID
    guide_id: UUID
    document_id: UUID
    actor_profile_id: UUID
    identity_link_id: UUID
    idempotency_key: UUID
    media_type: str
    byte_count: int
    sha256: str


def hash_guide_upload_token(raw_token: str) -> str:
    """Compute the domain-separated SHA-256 digest of a raw ASCII guide upload token."""
    digest = hashlib.sha256(GUIDE_UPLOAD_TOKEN_DOMAIN + raw_token.encode("ascii")).hexdigest()
    return f"sha256:{digest}"


def parse_guide_upload_token(raw_token: str) -> ParsedGuideUploadToken | None:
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
    return ParsedGuideUploadToken(
        authorization_id=authorization_id,
        token_hash=hash_guide_upload_token(raw_token),
    )


def guide_upload_metadata_sha256(
    *,
    project_id: UUID,
    guide_id: UUID,
    document_id: UUID,
    media_type: str,
    byte_count: int,
    sha256: str,
) -> str:
    """Compute canonical metadata digest binding one upload authorization to exact inputs."""
    canonical = json.dumps(
        {
            "project_id": str(project_id),
            "guide_id": str(guide_id),
            "document_id": str(document_id),
            "media_type": media_type,
            "byte_count": byte_count,
            "sha256": sha256,
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return f"sha256:{hashlib.sha256(canonical).hexdigest()}"
