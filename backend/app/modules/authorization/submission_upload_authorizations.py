"""AUTH-owned single-use submission upload credential lifecycle (hash-only custody)."""

from __future__ import annotations

import base64
from dataclasses import dataclass
from datetime import datetime, timedelta
import hashlib
import hmac
import re
import secrets
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.identifiers import new_record_id
from app.modules.authorization.catalogue import ActionId
from app.modules.authorization.domain.submission_intake import SubmissionUploadAuthorizeResourceContext
from app.modules.authorization.kernel import AuthorizationService
from app.modules.authorization.models import SubmissionUploadAuthorization
from app.modules.authorization.prepared import PreparedAuthorizationService
from app.modules.authorization.repository import AdminAuthorizationRepository
from app.modules.authorization.runtime import (
    ActorKind,
    ActorStatus,
    AuthorizationContext,
    AuthorizationDenied,
    HumanAuthorizationContext,
    IdentityLinkStatus,
    PreparedAuthorizationHandleInvalid,
    PreparedAuthorizationInput,
    PreparedAuthorizationUnsupported,
    PreparedAuthorityScope,
    PreparedAuthorityScopeKind,
)

UPLOAD_TOKEN_SCHEME = "SubmissionUpload"
UPLOAD_TOKEN_PREFIX = "wsu1"
UPLOAD_TOKEN_TTL = timedelta(minutes=10)
UPLOAD_TOKEN_DOMAIN = b"workstream:submission-upload:credential:v1\x00"
MAX_AUTHORIZATIONS_PER_ASSIGNMENT = 64
MAX_GENERATIONS_PER_ASSIGNMENT = 256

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


def _generate_upload_token(authorization_id: UUID) -> tuple[str, str]:
    """Generate a 256-bit random secret and return (raw_token, token_hash)."""
    secret = base64.urlsafe_b64encode(secrets.token_bytes(32)).rstrip(b"=").decode("ascii")
    raw_token = f"{UPLOAD_TOKEN_PREFIX}.{authorization_id}.{secret}"
    return raw_token, hash_upload_token(raw_token)


def build_upload_credential_auth_context(
    *,
    actor_profile_id: UUID,
    identity_link_id: UUID,
    request_id: UUID,
    correlation_id: UUID,
) -> HumanAuthorizationContext:
    """Construct the narrow internal context strictly after AUTH verifies the credential."""
    return HumanAuthorizationContext(
        actor_kind=ActorKind.HUMAN,
        actor_profile_id=actor_profile_id,
        actor_status=ActorStatus.ACTIVE,
        identity_link_id=identity_link_id,
        identity_link_status=IdentityLinkStatus.ACTIVE,
        request_id=request_id,
        correlation_id=correlation_id,
    )


class SubmissionUploadAuthorizationService:
    """AUTH owner for issuing, rotating, locating, and consuming upload credentials."""

    def __init__(
        self,
        session: AsyncSession,
        context: AuthorizationContext | None = None,
    ) -> None:
        self._session = session
        self._context = context
        self._repository = AdminAuthorizationRepository(session)
        self._kernel = (
            AuthorizationService(session, context, admin_repository=self._repository)
            if context is not None
            else None
        )
        self._prepared = (
            PreparedAuthorizationService(session, context, self._kernel, self._repository)
            if context is not None and self._kernel is not None
            else None
        )

    def _require_transaction(self) -> None:
        if not self._session.in_transaction() or self._session.in_nested_transaction():
            raise UploadAuthorizationError("upload authorization requires a root transaction")

    async def locate(self, parsed: ParsedUploadToken) -> UploadAuthorizationLocator | None:
        """Non-locking locator read by authorization ID to establish canonical T1 lock order."""
        row = await self._session.scalar(
            select(SubmissionUploadAuthorization).where(
                SubmissionUploadAuthorization.id == str(parsed.authorization_id),
            )
        )
        if row is None:
            return None
        return UploadAuthorizationLocator(
            authorization_id=UUID(row.id),
            project_id=UUID(row.project_id),
            task_id=UUID(row.task_id),
            assignment_id=UUID(row.assignment_id),
            actor_profile_id=UUID(row.actor_profile_id),
            identity_link_id=UUID(row.identity_link_id),
            idempotency_key=UUID(row.idempotency_key),
            issuing_grant_id=UUID(row.issuing_grant_id),
            byte_count=row.byte_count,
            sha256=row.sha256,
            feedback=row.feedback,
            metadata_sha256=row.metadata_sha256,
            generation=row.generation,
        )

    async def has_reserved_key(self, actor_id: UUID, idempotency_key: UUID) -> bool:
        """Lock/check whether an actor/key is already reserved by an upload authorization."""
        self._require_transaction()
        row = await self._session.scalar(
            select(SubmissionUploadAuthorization.id)
            .where(
                SubmissionUploadAuthorization.actor_profile_id == str(actor_id),
                SubmissionUploadAuthorization.idempotency_key == str(idempotency_key),
            )
            .with_for_update()
        )
        return row is not None

    async def issue_or_rotate(
        self,
        *,
        project_id: UUID,
        task_id: UUID,
        assignment_id: UUID,
        actor_id: UUID,
        identity_link_id: UUID,
        idempotency_key: UUID,
        byte_count: int,
        sha256: str,
        feedback: str | None,
        metadata_sha256: str,
    ) -> IssuedUploadAuthorization:
        """Authorize and persist a new or rotated single-use upload credential."""
        self._require_transaction()
        if (
            self._context is None
            or self._prepared is None
            or not isinstance(self._context, HumanAuthorizationContext)
            or (actor_id, identity_link_id)
            != (self._context.actor_profile_id, self._context.identity_link_id)
        ):
            raise UploadAuthorizationAuthorityDenied("upload authorization unavailable")

        existing = await self._session.scalar(
            select(SubmissionUploadAuthorization)
            .where(
                SubmissionUploadAuthorization.actor_profile_id == str(actor_id),
                SubmissionUploadAuthorization.idempotency_key == str(idempotency_key),
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )

        if existing is not None:
            if existing.consumed_at is not None or existing.consumed_operation_id is not None:
                raise UploadAuthorizationOperationExists("submission_operation_exists")
            if (
                existing.project_id != str(project_id)
                or existing.task_id != str(task_id)
                or existing.assignment_id != str(assignment_id)
                or existing.identity_link_id != str(identity_link_id)
                or existing.byte_count != byte_count
                or existing.sha256 != sha256
                or existing.feedback != feedback
                or existing.metadata_sha256 != metadata_sha256
            ):
                raise UploadAuthorizationBindingConflict("submission_upload_binding_conflict")
            authorization_id = UUID(existing.id)
            next_generation = existing.generation + 1
            is_new = False
        else:
            authorization_id = new_record_id()
            next_generation = 1
            is_new = True

        # Enforce assignment retained issuance ceilings under the TASK/actor fence.
        key_count, gen_sum = (
            await self._session.execute(
                select(
                    func.count(SubmissionUploadAuthorization.id),
                    func.coalesce(func.sum(SubmissionUploadAuthorization.generation), 0),
                ).where(SubmissionUploadAuthorization.assignment_id == str(assignment_id))
            )
        ).one()
        if (is_new and key_count >= MAX_AUTHORIZATIONS_PER_ASSIGNMENT) or (
            gen_sum >= MAX_GENERATIONS_PER_ASSIGNMENT
        ):
            raise UploadAuthorizationBudgetExhausted("submission_upload_authorization_limit")

        resource = SubmissionUploadAuthorizeResourceContext(
            resource_id=authorization_id,
            scope_project_id=project_id,
            task_id=task_id,
            assignment_id=assignment_id,
            actor_profile_id=actor_id,
            identity_link_id=identity_link_id,
            idempotency_key=idempotency_key,
            metadata_sha256=metadata_sha256,
            byte_count=byte_count,
            sha256=sha256,
            generation=next_generation,
        )
        caller_input = PreparedAuthorizationInput(
            idempotency_key=idempotency_key,
            request_value=resource.model_dump(mode="json"),
        )
        scope = PreparedAuthorityScope(
            kind=PreparedAuthorityScopeKind.PROJECT,
            project_id=project_id,
        )
        try:
            try:
                handle = await self._prepared.prepare(
                    ActionId.SUBMISSION_UPLOAD_AUTHORIZE,
                    caller_input,
                    scope,
                )
            except PreparedAuthorizationUnsupported as exc:
                await self._prepared.deny_unsupported(
                    ActionId.SUBMISSION_UPLOAD_AUTHORIZE,
                    caller_input,
                    resource,
                    exc,
                )
                raise
            decision = await self._prepared.consume(
                handle,
                ActionId.SUBMISSION_UPLOAD_AUTHORIZE,
                caller_input,
                resource,
            )
        except (
            AuthorizationDenied,
            PreparedAuthorizationHandleInvalid,
            PreparedAuthorizationUnsupported,
        ) as exc:
            raise UploadAuthorizationAuthorityDenied("upload authorization unavailable") from exc

        if decision.matched_grant_id is None:
            raise UploadAuthorizationAuthorityDenied("upload authorization unavailable")

        now = await self._session.scalar(select(func.clock_timestamp()))
        expires_at = now + UPLOAD_TOKEN_TTL
        raw_token, token_hash = _generate_upload_token(authorization_id)

        if existing is not None:
            existing.generation = next_generation
            existing.token_hash = token_hash
            existing.issuing_grant_id = str(decision.matched_grant_id)
            existing.issuance_decision_id = str(decision.decision_id)
            existing.issued_at = now
            existing.expires_at = expires_at
            existing.revoked_at = None
        else:
            self._session.add(
                SubmissionUploadAuthorization(
                    id=str(authorization_id),
                    project_id=str(project_id),
                    task_id=str(task_id),
                    assignment_id=str(assignment_id),
                    actor_profile_id=str(actor_id),
                    identity_link_id=str(identity_link_id),
                    idempotency_key=str(idempotency_key),
                    byte_count=byte_count,
                    sha256=sha256,
                    feedback=feedback,
                    metadata_sha256=metadata_sha256,
                    token_hash=token_hash,
                    generation=next_generation,
                    issuing_grant_id=str(decision.matched_grant_id),
                    issuance_decision_id=str(decision.decision_id),
                    issued_at=now,
                    expires_at=expires_at,
                )
            )
        await self._session.flush()

        return IssuedUploadAuthorization(
            authorization_id=authorization_id,
            generation=next_generation,
            task_id=task_id,
            assignment_id=assignment_id,
            idempotency_key=idempotency_key,
            byte_count=byte_count,
            sha256=sha256,
            feedback=feedback,
            expires_at=expires_at,
            token_type=UPLOAD_TOKEN_SCHEME,
            upload_token=raw_token,
            upload_path=f"/api/v1/tasks/{task_id}/submissions",
        )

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
    ) -> SubmissionUploadAuthorization:
        """Lock credential row in T1 and verify hash, unused state, expiry, and exact bindings."""
        self._require_transaction()
        row = await self._session.scalar(
            select(SubmissionUploadAuthorization)
            .where(SubmissionUploadAuthorization.id == str(parsed.authorization_id))
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if row is None:
            raise UploadAuthorizationUnauthorized("submission_upload_unauthorized")

        now = await self._session.scalar(select(func.clock_timestamp()))
        if (
            row.consumed_at is not None
            or row.consumed_operation_id is not None
            or row.revoked_at is not None
            or now >= row.expires_at
            or not hmac.compare_digest(row.token_hash, parsed.token_hash)
            or row.task_id != str(task_id)
            or row.assignment_id != str(assignment_id)
            or row.idempotency_key != str(idempotency_key)
            or row.feedback != feedback
            or row.metadata_sha256 != metadata_sha256
            or row.byte_count != declared_raw_bytes
        ):
            raise UploadAuthorizationUnauthorized("submission_upload_unauthorized")
        return row

    async def mark_consumed(
        self,
        row: SubmissionUploadAuthorization,
        *,
        operation_id: UUID,
    ) -> ConsumedUploadAuthorization:
        """Recheck database-clock expiry after any lock waits and permanently consume token."""
        self._require_transaction()
        now = await self._session.scalar(select(func.clock_timestamp()))
        if (
            row.consumed_at is not None
            or row.consumed_operation_id is not None
            or row.revoked_at is not None
            or now >= row.expires_at
        ):
            raise UploadAuthorizationUnauthorized("submission_upload_unauthorized")
        row.consumed_at = now
        row.consumed_operation_id = str(operation_id)
        await self._session.flush()
        return ConsumedUploadAuthorization(
            authorization_id=UUID(row.id),
            generation=row.generation,
            issuing_grant_id=UUID(row.issuing_grant_id),
            byte_count=row.byte_count,
            sha256=row.sha256,
        )

    async def restage_denial(self, error: UploadAuthorizationAuthorityDenied) -> bool:
        """Restage this kernel's retained denial after root rollback."""
        if self._kernel is not None and isinstance(error.__cause__, AuthorizationDenied):
            await self._kernel.restage_denial(error.__cause__.decision)
            return True
        return False

    def close(self) -> None:
        if self._prepared is not None:
            self._prepared.close()
