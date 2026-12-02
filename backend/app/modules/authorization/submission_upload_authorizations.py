"""AUTH-owned single-use submission upload credential lifecycle (hash-only custody)."""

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
from app.modules.authorization.api.submission_upload_authorization import (
    ConsumedUploadAuthorization,
    IssuedUploadAuthorization,
    LockedUploadAuthorization,
    ParsedUploadToken,
    UPLOAD_TOKEN_PREFIX,
    UPLOAD_TOKEN_SCHEME,
    UploadAuthorizationAuthorityDenied,
    UploadAuthorizationBindingConflict,
    UploadAuthorizationBudgetExhausted,
    UploadAuthorizationError,
    UploadAuthorizationLocator,
    UploadAuthorizationOperationExists,
    UploadAuthorizationUnauthorized,
    hash_upload_token,
)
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
    AuthorizationEvidenceUnavailable,
    HumanAuthorizationContext,
    IdentityLinkStatus,
    PreparedAuthorizationHandleInvalid,
    PreparedAuthorizationInput,
    PreparedAuthorizationUnsupported,
    PreparedAuthorityScope,
    PreparedAuthorityScopeKind,
)

UPLOAD_TOKEN_TTL = timedelta(minutes=10)
MAX_AUTHORIZATIONS_PER_ASSIGNMENT = 64
MAX_GENERATIONS_PER_ASSIGNMENT = 256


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
        if row is None or not hmac.compare_digest(row.token_hash, parsed.token_hash):
            return None
        return UploadAuthorizationLocator(
            authorization_id=UUID(row.id),
            project_id=UUID(row.project_id),
            task_id=UUID(row.task_id),
            assignment_id=UUID(row.assignment_id),
            actor_profile_id=UUID(row.actor_profile_id),
            identity_link_id=UUID(row.identity_link_id),
            idempotency_key=UUID(row.idempotency_key),
            issuing_grant_id=row.issuing_grant_id,
            byte_count=row.byte_count,
            sha256=row.sha256,
            feedback=row.feedback,
            metadata_sha256=row.metadata_sha256,
            generation=row.generation,
            finding_responses_json=row.finding_responses_json,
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

    async def _resolve_issuance_slot(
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
        finding_responses_sha256: str | None = None,
    ) -> tuple[SubmissionUploadAuthorization | None, UUID, int]:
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
                or existing.finding_responses_sha256 != finding_responses_sha256
            ):
                raise UploadAuthorizationBindingConflict("submission_upload_binding_conflict")
            authorization_id, next_generation, is_new = UUID(existing.id), existing.generation + 1, False
        else:
            authorization_id, next_generation, is_new = new_record_id(), 1, True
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
        return existing, authorization_id, next_generation

    async def _consume_upload_authority(
        self,
        *,
        project_id: UUID,
        idempotency_key: UUID,
        resource: SubmissionUploadAuthorizeResourceContext,
    ) -> tuple[UUID, UUID]:
        assert self._prepared is not None
        caller_input = PreparedAuthorizationInput(
            idempotency_key=idempotency_key,
            request_value=resource.model_dump(mode="json"),
        )
        scope = PreparedAuthorityScope(kind=PreparedAuthorityScopeKind.PROJECT, project_id=project_id)
        try:
            try:
                handle = await self._prepared.prepare(ActionId.SUBMISSION_UPLOAD_AUTHORIZE, caller_input, scope)
            except PreparedAuthorizationUnsupported as exc:
                await self._prepared.deny_unsupported(
                    ActionId.SUBMISSION_UPLOAD_AUTHORIZE, caller_input, resource, exc
                )
                raise
            decision = await self._prepared.consume(
                handle, ActionId.SUBMISSION_UPLOAD_AUTHORIZE, caller_input, resource
            )
        except (AuthorizationDenied, PreparedAuthorizationHandleInvalid, PreparedAuthorizationUnsupported) as exc:
            raise UploadAuthorizationAuthorityDenied("upload authorization unavailable") from exc
        except AuthorizationEvidenceUnavailable:
            raise AuthorizationUnavailable("authorization evidence unavailable") from None
        if decision.matched_grant_id is None:
            raise UploadAuthorizationAuthorityDenied("upload authorization unavailable")
        return decision.matched_grant_id, decision.decision_id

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
        finding_responses_json: list[dict[str, str]] | None = None,
        finding_responses_sha256: str | None = None,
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
        existing, authorization_id, next_generation = await self._resolve_issuance_slot(
            project_id=project_id, task_id=task_id, assignment_id=assignment_id,
            actor_id=actor_id, identity_link_id=identity_link_id, idempotency_key=idempotency_key,
            byte_count=byte_count, sha256=sha256, feedback=feedback, metadata_sha256=metadata_sha256,
            finding_responses_sha256=finding_responses_sha256,
        )
        resource = SubmissionUploadAuthorizeResourceContext(
            resource_id=authorization_id, scope_project_id=project_id, task_id=task_id,
            assignment_id=assignment_id, actor_profile_id=actor_id, identity_link_id=identity_link_id,
            idempotency_key=idempotency_key, metadata_sha256=metadata_sha256,
            byte_count=byte_count, sha256=sha256, generation=next_generation,
        )
        grant_id, decision_id = await self._consume_upload_authority(
            project_id=project_id, idempotency_key=idempotency_key, resource=resource,
        )
        now = await self._session.scalar(select(func.clock_timestamp()))
        expires_at = now + UPLOAD_TOKEN_TTL
        raw_token, token_hash = _generate_upload_token(authorization_id)
        if existing is not None:
            existing.generation, existing.token_hash = next_generation, token_hash
            existing.issuing_grant_id, existing.issuance_decision_id = grant_id, str(decision_id)
            existing.issued_at, existing.expires_at, existing.revoked_at = now, expires_at, None
        else:
            self._session.add(SubmissionUploadAuthorization(
                id=str(authorization_id), project_id=str(project_id), task_id=str(task_id),
                assignment_id=str(assignment_id), actor_profile_id=str(actor_id),
                identity_link_id=str(identity_link_id), idempotency_key=str(idempotency_key),
                byte_count=byte_count, sha256=sha256, feedback=feedback, metadata_sha256=metadata_sha256,
                finding_responses_json=finding_responses_json,
                finding_responses_sha256=finding_responses_sha256,
                token_hash=token_hash, generation=next_generation, issuing_grant_id=grant_id,
                issuance_decision_id=str(decision_id), issued_at=now, expires_at=expires_at,
            ))
        await self._session.flush()
        return IssuedUploadAuthorization(
            authorization_id=authorization_id, generation=next_generation, task_id=task_id,
            assignment_id=assignment_id, idempotency_key=idempotency_key, byte_count=byte_count,
            sha256=sha256, feedback=feedback, expires_at=expires_at, token_type=UPLOAD_TOKEN_SCHEME,
            upload_token=raw_token, upload_path=f"/api/v1/tasks/{task_id}/submissions",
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
    ) -> LockedUploadAuthorization:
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
        return LockedUploadAuthorization(
            authorization_id=UUID(row.id),
            project_id=UUID(row.project_id),
            actor_profile_id=UUID(row.actor_profile_id),
            identity_link_id=UUID(row.identity_link_id),
            issuing_grant_id=row.issuing_grant_id,
            byte_count=row.byte_count,
            sha256=row.sha256,
        )

    async def mark_consumed(
        self,
        authorization_id: UUID,
        *,
        operation_id: UUID,
    ) -> ConsumedUploadAuthorization:
        """Recheck database-clock expiry after any lock waits and permanently consume token."""
        self._require_transaction()
        row = await self._session.get(SubmissionUploadAuthorization, str(authorization_id))
        if row is None:
            raise UploadAuthorizationUnauthorized("submission_upload_unauthorized")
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
            issuing_grant_id=row.issuing_grant_id,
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
