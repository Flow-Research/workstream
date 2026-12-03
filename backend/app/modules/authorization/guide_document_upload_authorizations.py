"""AUTH-owned single-use guide document upload credential lifecycle (hash-only custody)."""

from __future__ import annotations

import base64
from datetime import timedelta
import hmac
import secrets
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.identifiers import new_record_id
from app.modules.authorization.api.errors import AuthorizationUnavailable
from app.modules.authorization.api.guide_document_upload_authorization import (
    GUIDE_UPLOAD_TOKEN_PREFIX,
    GUIDE_UPLOAD_TOKEN_SCHEME,
    GuideUploadAuthorizationAlreadyConsumed,
    GuideUploadAuthorizationAuthorityDenied,
    GuideUploadAuthorizationBindingConflict,
    GuideUploadAuthorizationBudgetExhausted,
    GuideUploadAuthorizationError,
    GuideUploadAuthorizationUnauthorized,
    IssuedGuideUploadAuthorization,
    LockedGuideUploadAuthorization,
    ParsedGuideUploadToken,
    guide_upload_metadata_sha256,
    hash_guide_upload_token,
)
from app.modules.authorization.catalogue import ActionId
from app.modules.authorization.kernel import AuthorizationService
from app.modules.authorization.models import GuideDocumentUploadAuthorization
from app.modules.authorization.prepared import PreparedAuthorizationService
from app.modules.authorization.repository import AdminAuthorizationRepository
from app.modules.authorization.runtime import (
    AuthorizationContext,
    AuthorizationDenied,
    AuthorizationEvidenceUnavailable,
    GuideSourceIngestResourceContext,
    HumanAuthorizationContext,
    PreparedAuthorizationHandleInvalid,
    PreparedAuthorizationInput,
    PreparedAuthorizationUnsupported,
    PreparedAuthorityScope,
    PreparedAuthorityScopeKind,
)

GUIDE_UPLOAD_TOKEN_TTL = timedelta(minutes=10)
MAX_AUTHORIZATIONS_PER_DOCUMENT = 64
MAX_GENERATIONS_PER_DOCUMENT = 256


def _generate_guide_upload_token(authorization_id: UUID) -> tuple[str, str]:
    """Generate a 256-bit random secret and return (raw_token, token_hash)."""
    secret = base64.urlsafe_b64encode(secrets.token_bytes(32)).rstrip(b"=").decode("ascii")
    raw_token = f"{GUIDE_UPLOAD_TOKEN_PREFIX}.{authorization_id}.{secret}"
    return raw_token, hash_guide_upload_token(raw_token)


class GuideDocumentUploadAuthorizationService:
    """AUTH owner for issuing, rotating, locking, and consuming guide upload credentials."""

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
            raise GuideUploadAuthorizationError(
                "guide document upload authorization requires a root transaction"
            )

    async def _authorize_issuance(
        self,
        *,
        project_id: UUID,
        guide_id: UUID,
        snapshot_id: UUID,
        document_id: UUID,
        idempotency_key: UUID,
        media_type: str,
        byte_count: int,
        sha256: str,
        metadata_sha256: str,
    ) -> UUID:
        """Verify live ARTIFACT_GUIDE_SOURCE_INGEST authority and return decision_id."""
        assert self._prepared is not None
        caller_input = PreparedAuthorizationInput(
            idempotency_key=new_record_id(),
            request_value={
                "request_type": "guide_document_upload_authorize",
                "project_id": str(project_id),
                "guide_id": str(guide_id),
                "document_id": str(document_id),
                "upload_idempotency_key": str(idempotency_key),
                "metadata_sha256": metadata_sha256,
            },
        )
        resource = GuideSourceIngestResourceContext(
            resource_type="project",
            resource_id=project_id,
            scope_project_id=project_id,
            guide_id=guide_id,
            guide_source_snapshot_id=snapshot_id,
            guide_source_item_id=document_id,
            operation_identity=metadata_sha256,
            request_digest=metadata_sha256,
            sha256=sha256,
            byte_count=byte_count,
            media_type=media_type,
        )
        try:
            handle = await self._prepared.prepare(
                ActionId.ARTIFACT_GUIDE_SOURCE_INGEST,
                caller_input,
                PreparedAuthorityScope(
                    kind=PreparedAuthorityScopeKind.PROJECT,
                    project_id=project_id,
                ),
            )
            decision = await self._prepared.consume(
                handle,
                ActionId.ARTIFACT_GUIDE_SOURCE_INGEST,
                caller_input,
                resource,
            )
        except (
            AuthorizationDenied,
            PreparedAuthorizationHandleInvalid,
            PreparedAuthorizationUnsupported,
        ) as exc:
            raise GuideUploadAuthorizationAuthorityDenied(
                "guide document upload authorization denied"
            ) from exc
        except AuthorizationEvidenceUnavailable as exc:
            raise AuthorizationUnavailable(
                "guide document upload authorization evidence unavailable"
            ) from exc
        return decision.decision_id

    async def _rotate_existing(
        self,
        existing: GuideDocumentUploadAuthorization,
        *,
        project_id: UUID,
        guide_id: UUID,
        document_id: UUID,
        metadata_sha256: str,
        decision_id: UUID,
        now,
        expires_at,
    ) -> tuple[UUID, int, str]:
        """Rotate an unconsumed authorization bound to identical inputs."""
        if existing.consumed_at is not None:
            raise GuideUploadAuthorizationAlreadyConsumed(
                "guide document upload authorization already consumed"
            )
        if (
            existing.revoked_at is not None
            or existing.project_id != str(project_id)
            or existing.guide_id != str(guide_id)
            or existing.document_id != str(document_id)
            or existing.metadata_sha256 != metadata_sha256
        ):
            raise GuideUploadAuthorizationBindingConflict(
                "idempotency key is already bound to different guide upload inputs"
            )
        total_generations = await self._session.scalar(
            select(func.coalesce(func.sum(GuideDocumentUploadAuthorization.generation), 0)).where(
                GuideDocumentUploadAuthorization.document_id == str(document_id)
            )
        )
        if int(total_generations or 0) >= MAX_GENERATIONS_PER_DOCUMENT:
            raise GuideUploadAuthorizationBudgetExhausted(
                "document upload authorization rotation budget exhausted"
            )
        authorization_id = UUID(existing.id)
        raw_token, token_hash = _generate_guide_upload_token(authorization_id)
        existing.token_hash = token_hash
        existing.generation += 1
        existing.issuance_decision_id = str(decision_id)
        existing.issued_at = now
        existing.expires_at = expires_at
        await self._session.flush()
        return authorization_id, existing.generation, raw_token

    async def _create_new(
        self,
        *,
        project_id: UUID,
        guide_id: UUID,
        document_id: UUID,
        actor_id: UUID,
        identity_link_id: UUID,
        idempotency_key: UUID,
        media_type: str,
        byte_count: int,
        sha256: str,
        metadata_sha256: str,
        decision_id: UUID,
        now,
        expires_at,
    ) -> tuple[UUID, int, str]:
        """Insert a new generation-1 upload authorization within document budget."""
        count_row = (
            await self._session.execute(
                select(
                    func.count(GuideDocumentUploadAuthorization.id),
                    func.coalesce(func.sum(GuideDocumentUploadAuthorization.generation), 0),
                ).where(GuideDocumentUploadAuthorization.document_id == str(document_id))
            )
        ).one()
        if (
            int(count_row[0]) >= MAX_AUTHORIZATIONS_PER_DOCUMENT
            or int(count_row[1]) >= MAX_GENERATIONS_PER_DOCUMENT
        ):
            raise GuideUploadAuthorizationBudgetExhausted(
                "document upload authorization budget exhausted"
            )
        authorization_id = new_record_id()
        raw_token, token_hash = _generate_guide_upload_token(authorization_id)
        self._session.add(
            GuideDocumentUploadAuthorization(
                id=str(authorization_id),
                project_id=str(project_id),
                guide_id=str(guide_id),
                document_id=str(document_id),
                actor_profile_id=str(actor_id),
                identity_link_id=str(identity_link_id),
                idempotency_key=str(idempotency_key),
                media_type=media_type,
                byte_count=byte_count,
                sha256=sha256,
                metadata_sha256=metadata_sha256,
                token_hash=token_hash,
                generation=1,
                issuance_decision_id=str(decision_id),
                issued_at=now,
                expires_at=expires_at,
            )
        )
        await self._session.flush()
        return authorization_id, 1, raw_token

    async def issue_or_rotate(
        self,
        *,
        project_id: UUID,
        guide_id: UUID,
        snapshot_id: UUID,
        document_id: UUID,
        idempotency_key: UUID,
        media_type: str,
        byte_count: int,
        sha256: str,
        validate_target=None,
    ) -> IssuedGuideUploadAuthorization:
        """Authorize via ARTIFACT_GUIDE_SOURCE_INGEST and issue or rotate a single-use token."""
        self._require_transaction()
        if not isinstance(self._context, HumanAuthorizationContext) or self._prepared is None:
            raise GuideUploadAuthorizationAuthorityDenied("human authorization context required")
        actor_id = self._context.actor_profile_id
        identity_link_id = self._context.identity_link_id
        metadata_sha256 = guide_upload_metadata_sha256(
            project_id=project_id,
            guide_id=guide_id,
            document_id=document_id,
            media_type=media_type,
            byte_count=byte_count,
            sha256=sha256,
        )
        decision_id = await self._authorize_issuance(
            project_id=project_id,
            guide_id=guide_id,
            snapshot_id=snapshot_id,
            document_id=document_id,
            idempotency_key=idempotency_key,
            media_type=media_type,
            byte_count=byte_count,
            sha256=sha256,
            metadata_sha256=metadata_sha256,
        )
        if validate_target is not None:
            validate_target()
        existing = await self._session.scalar(
            select(GuideDocumentUploadAuthorization)
            .where(
                GuideDocumentUploadAuthorization.actor_profile_id == str(actor_id),
                GuideDocumentUploadAuthorization.idempotency_key == str(idempotency_key),
            )
            .with_for_update()
        )
        now = await self._session.scalar(select(func.clock_timestamp()))
        if now is None:
            raise AuthorizationUnavailable("database clock unavailable")
        expires_at = now + GUIDE_UPLOAD_TOKEN_TTL
        if existing is not None:
            authorization_id, generation, raw_token = await self._rotate_existing(
                existing,
                project_id=project_id,
                guide_id=guide_id,
                document_id=document_id,
                metadata_sha256=metadata_sha256,
                decision_id=decision_id,
                now=now,
                expires_at=expires_at,
            )
        else:
            authorization_id, generation, raw_token = await self._create_new(
                project_id=project_id,
                guide_id=guide_id,
                document_id=document_id,
                actor_id=actor_id,
                identity_link_id=identity_link_id,
                idempotency_key=idempotency_key,
                media_type=media_type,
                byte_count=byte_count,
                sha256=sha256,
                metadata_sha256=metadata_sha256,
                decision_id=decision_id,
                now=now,
                expires_at=expires_at,
            )
        return IssuedGuideUploadAuthorization(
            authorization_id=authorization_id,
            generation=generation,
            project_id=project_id,
            guide_id=guide_id,
            document_id=document_id,
            idempotency_key=idempotency_key,
            media_type=media_type,
            byte_count=byte_count,
            sha256=sha256,
            expires_at=expires_at,
            token_type=GUIDE_UPLOAD_TOKEN_SCHEME,
            upload_token=raw_token,
            upload_path=f"/api/v1/projects/{project_id}/guides/{guide_id}/documents/{document_id}/content",
        )

    async def lock_and_verify_unused(
        self,
        *,
        parsed: ParsedGuideUploadToken,
        project_id: UUID,
        guide_id: UUID,
        document_id: UUID,
        idempotency_key: UUID,
        media_type: str,
        declared_byte_count: int,
    ) -> LockedGuideUploadAuthorization:
        """Lock and verify an unused, unexpired, unrevoked guide upload credential."""
        self._require_transaction()
        row = await self._session.scalar(
            select(GuideDocumentUploadAuthorization)
            .where(GuideDocumentUploadAuthorization.id == str(parsed.authorization_id))
            .with_for_update()
        )
        now = await self._session.scalar(select(func.clock_timestamp()))
        if (
            row is None
            or now is None
            or not hmac.compare_digest(row.token_hash, parsed.token_hash)
            or row.consumed_at is not None
            or row.revoked_at is not None
            or now >= row.expires_at
            or row.project_id != str(project_id)
            or row.guide_id != str(guide_id)
            or row.document_id != str(document_id)
            or row.idempotency_key != str(idempotency_key)
            or row.media_type != media_type
            or row.byte_count != declared_byte_count
        ):
            raise GuideUploadAuthorizationUnauthorized(
                "guide document upload authorization is invalid, expired, consumed, or mismatched"
            )
        return LockedGuideUploadAuthorization(
            authorization_id=UUID(row.id),
            project_id=UUID(row.project_id),
            guide_id=UUID(row.guide_id),
            document_id=UUID(row.document_id),
            actor_profile_id=UUID(row.actor_profile_id),
            identity_link_id=UUID(row.identity_link_id),
            idempotency_key=UUID(row.idempotency_key),
            media_type=row.media_type,
            byte_count=row.byte_count,
            sha256=row.sha256,
        )

    async def mark_consumed(self, authorization_id: UUID) -> None:
        """Mark the locked guide document upload authorization as consumed."""
        self._require_transaction()
        row = await self._session.scalar(
            select(GuideDocumentUploadAuthorization)
            .where(GuideDocumentUploadAuthorization.id == str(authorization_id))
            .with_for_update()
        )
        now = await self._session.scalar(select(func.clock_timestamp()))
        if row is None or now is None or row.consumed_at is not None or row.revoked_at is not None or now >= row.expires_at:
            raise GuideUploadAuthorizationUnauthorized(
                "guide document upload authorization cannot be consumed"
            )
        row.consumed_at = now
        await self._session.flush()
