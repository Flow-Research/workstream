"""Finance configuration & administration service (§11.2–11.5).

Caller owns the surrounding SQLAlchemy transaction and acquires REV/AUTH locks
in §8.5 order before invoking mutations here. Every method flushes only.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.hashing import canonical_json_hash
from app.core.identifiers import new_record_id
from app.interfaces.fulfillment_currentness import (
    FulfillmentSourceCurrentnessError,
    FulfillmentSourceCurrentnessPort,
)
from app.modules.finance.contributor_bank_service import materialize_default_bank_destination
from app.modules.finance.conversion import FinanceConversionError, validate_ngn_per_point
from app.modules.finance.crypto import (
    DestinationCryptoError,
    compute_destination_digest,
    encrypt_destination_recipient,
)
from app.modules.finance.errors import (
    FinanceConflictError,
    FinanceNotFoundError,
    FinancePreconditionError,
    FinanceValidationError,
)
from app.modules.finance.models import (
    FinanceArrangementVersion,
    FinanceDestinationVerification,
    FinancePayee,
    FinancePayeeDestinationVersion,
    FinancePayeeProjectProfile,
    FinanceProjectExecution,
    FinanceRuleVersion,
    FinanceSourceBinding,
    FinanceSourceInstance,
)


def _now() -> datetime:
    """Handle now for Finance."""
    return datetime.now(UTC)


def _validate_ascii_token(value: str, *, field: str, max_len: int = 128) -> str:
    """Handle validate ascii token for Finance."""
    if not isinstance(value, str) or not value or len(value) > max_len or not value.isascii():
        raise FinanceValidationError(f"INVALID_{field.upper()}", f"{field} must be 1-{max_len} ASCII chars")
    return value


class FinanceConfigService:
    """Owner of Finance source, binding, project execution, payee, destination, rule, and arrangement state."""

    def __init__(
        self,
        session: AsyncSession,
        *,
        currentness: FulfillmentSourceCurrentnessPort | None = None,
        encryption_key: bytes | None = None,
        encryption_key_id: str = "k1",
    ) -> None:
        """Handle init for Finance."""
        self._session = session
        self._currentness = currentness
        self._encryption_key = encryption_key
        self._encryption_key_id = encryption_key_id

    async def get_source_instance(self, source_instance_id: UUID) -> FinanceSourceInstance:
        """Handle get source instance for Finance."""
        row = await self._session.scalar(
            select(FinanceSourceInstance).where(
                FinanceSourceInstance.source_instance_id == source_instance_id
            )
        )
        if row is None:
            raise FinanceNotFoundError("SOURCE_NOT_FOUND")
        return row

    async def configure_source_instance(
        self,
        *,
        source_instance_id: UUID,
        workstream_origin: str,
        sender_actor_id: UUID,
        reporter_actor_id: UUID,
        enabled: bool,
        expected_revision: int | None,
    ) -> tuple[FinanceSourceInstance, bool]:
        """Create (enabled=False, expected_revision=None) or CAS-update singleton source (§11.2)."""
        existing = await self._session.scalar(
            select(FinanceSourceInstance).with_for_update().execution_options(populate_existing=True)
        )
        if existing is None:
            if expected_revision is not None or enabled is not False:
                raise FinanceConflictError(
                    "INITIAL_SOURCE_REQUIRES_DISABLED",
                    "Initial source registration requires enabled=false and expected_revision=null.",
                )
            row = FinanceSourceInstance(
                id=new_record_id(),
                singleton=True,
                source_instance_id=source_instance_id,
                workstream_origin=workstream_origin,
                sender_actor_id=sender_actor_id,
                reporter_actor_id=reporter_actor_id,
                enabled=False,
                revision=1,
            )
            self._session.add(row)
            await self._session.flush()
            return row, True
        if existing.source_instance_id != source_instance_id:
            raise FinanceNotFoundError("SOURCE_NOT_FOUND")
        if expected_revision is None or existing.revision != expected_revision:
            raise FinanceConflictError("REVISION_CONFLICT")
        existing.enabled = enabled
        existing.revision += 1
        existing.updated_at = _now()
        await self._session.flush()
        return existing, False

    async def configure_source_binding(
        self,
        *,
        source_instance_id: UUID,
        canonical_binding_id: UUID,
        unit_code: str,
        enabled: bool,
        expected_revision: int | None,
    ) -> tuple[FinanceSourceBinding, bool]:
        """Register (disabled, expected_revision=None) or CAS-update binding from canonical port (§11.2)."""
        source = await self._session.scalar(
            select(FinanceSourceInstance)
            .where(FinanceSourceInstance.source_instance_id == source_instance_id)
            .with_for_update(read=True)
        )
        if source is None:
            raise FinanceNotFoundError("SOURCE_NOT_FOUND")
        if self._currentness is None:
            raise FinancePreconditionError("CURRENTNESS_PORT_REQUIRED")
        try:
            canonical = await self._currentness.lock_binding(canonical_binding_id)
        except FulfillmentSourceCurrentnessError as exc:
            raise FinanceNotFoundError("CANONICAL_BINDING_NOT_FOUND") from exc
        if canonical.adapter_actor_id != source.reporter_actor_id:
            raise FinanceConflictError(
                "REPORTER_ACTOR_MISMATCH",
                "Canonical compensation binding must identify the configured Finance reporter.",
            )
        existing = await self._session.scalar(
            select(FinanceSourceBinding)
            .where(
                FinanceSourceBinding.source_instance_id == source_instance_id,
                FinanceSourceBinding.canonical_binding_id == canonical_binding_id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if existing is None:
            if expected_revision is not None or enabled is not False:
                raise FinanceConflictError(
                    "INITIAL_BINDING_REQUIRES_DISABLED",
                    "Initial binding registration requires enabled=false and expected_revision=null.",
                )
            if canonical.instrument_type == "money" and unit_code != "NGN":
                raise FinanceValidationError("INVALID_UNIT_CODE", "money binding requires unit_code NGN")
            row = FinanceSourceBinding(
                id=new_record_id(),
                source_instance_id=source_instance_id,
                canonical_binding_id=canonical.binding_id,
                project_id=canonical.project_id,
                route_key=canonical.route_key,
                instrument=canonical.instrument_type,
                unit_code=unit_code,
                adapter_actor_id=canonical.adapter_actor_id,
                enabled=False,
                revision=1,
            )
            self._session.add(row)
            # Ensure per-project execution switch row exists (defaults disabled)
            proj_exec = await self._session.scalar(
                select(FinanceProjectExecution).where(
                    FinanceProjectExecution.source_instance_id == source_instance_id,
                    FinanceProjectExecution.project_id == canonical.project_id,
                )
            )
            if proj_exec is None:
                self._session.add(
                    FinanceProjectExecution(
                        id=new_record_id(),
                        source_instance_id=source_instance_id,
                        project_id=canonical.project_id,
                        enabled=False,
                        revision=1,
                    )
                )
            await self._session.flush()
            return row, True
        if expected_revision is None or existing.revision != expected_revision:
            raise FinanceConflictError("REVISION_CONFLICT")
        existing.enabled = enabled
        existing.revision += 1
        existing.updated_at = _now()
        await self._session.flush()
        return existing, False

    async def list_source_bindings(
        self,
        *,
        source_instance_id: UUID,
        project_id: UUID,
    ) -> list[FinanceSourceBinding]:
        """Handle list source bindings for Finance."""
        rows = await self._session.scalars(
            select(FinanceSourceBinding)
            .where(
                FinanceSourceBinding.source_instance_id == source_instance_id,
                FinanceSourceBinding.project_id == project_id,
            )
            .order_by(FinanceSourceBinding.created_at.asc(), FinanceSourceBinding.id.asc())
        )
        return list(rows.all())

    async def set_project_execution(
        self,
        *,
        source_instance_id: UUID,
        project_id: UUID,
        enabled: bool,
        expected_revision: int,
        payout_cadence: str | None = None,
        payout_cutoff_weekday: int | None = None,
        payout_cutoff_hour_utc: int | None = None,
        payout_cutoff_minute_utc: int | None = None,
    ) -> FinanceProjectExecution:
        """Toggle project Finance execution switch; enabling requires active binding + published rule (§11.4)."""
        row = await self._session.scalar(
            select(FinanceProjectExecution)
            .where(
                FinanceProjectExecution.source_instance_id == source_instance_id,
                FinanceProjectExecution.project_id == project_id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if row is None:
            raise FinanceNotFoundError("PROJECT_EXECUTION_NOT_FOUND")
        if row.revision != expected_revision:
            raise FinanceConflictError("REVISION_CONFLICT")
        if enabled:
            active_binding = await self._session.scalar(
                select(FinanceSourceBinding.id).where(
                    FinanceSourceBinding.source_instance_id == source_instance_id,
                    FinanceSourceBinding.project_id == project_id,
                    FinanceSourceBinding.enabled.is_(True),
                )
            )
            if active_binding is None:
                raise FinancePreconditionError(
                    "ACTIVE_BINDING_REQUIRED",
                    "Enabling project execution requires an enabled Finance source binding.",
                )
            published_rule = await self._session.scalar(
                select(FinanceRuleVersion.id).where(
                    FinanceRuleVersion.source_instance_id == source_instance_id,
                    FinanceRuleVersion.project_id == project_id,
                    FinanceRuleVersion.status == "published",
                )
            )
            if published_rule is None:
                raise FinancePreconditionError(
                    "PUBLISHED_RULE_REQUIRED",
                    "Enabling project execution requires at least one published Finance rule.",
                )
        row.enabled = enabled
        if payout_cadence is not None:
            row.payout_cadence = payout_cadence
        if payout_cutoff_weekday is not None:
            row.payout_cutoff_weekday = payout_cutoff_weekday
        if payout_cutoff_hour_utc is not None:
            row.payout_cutoff_hour_utc = payout_cutoff_hour_utc
        if payout_cutoff_minute_utc is not None:
            row.payout_cutoff_minute_utc = payout_cutoff_minute_utc
        row.revision += 1
        row.updated_at = _now()
        await self._session.flush()
        return row

    async def create_payee(
        self,
        *,
        source_instance_id: UUID,
        project_id: UUID,
        contributor_id: UUID,
        verification_reference: str,
    ) -> tuple[FinancePayee, FinancePayeeProjectProfile]:
        """Atomically get-or-create global payee and create project profile (§11.3)."""
        _validate_ascii_token(verification_reference, field="verification_reference")
        binding = await self._session.scalar(
            select(FinanceSourceBinding.id).where(
                FinanceSourceBinding.source_instance_id == source_instance_id,
                FinanceSourceBinding.project_id == project_id,
            )
        )
        if binding is None:
            raise FinancePreconditionError("PROJECT_BINDING_REQUIRED")
        payee = await self._session.scalar(
            select(FinancePayee)
            .where(
                FinancePayee.source_instance_id == source_instance_id,
                FinancePayee.contributor_id == contributor_id,
            )
            .with_for_update()
        )
        if payee is None:
            payee = FinancePayee(
                id=new_record_id(),
                source_instance_id=source_instance_id,
                contributor_id=contributor_id,
            )
            self._session.add(payee)
            await self._session.flush()
        existing_profile = await self._session.scalar(
            select(FinancePayeeProjectProfile).where(
                FinancePayeeProjectProfile.source_instance_id == source_instance_id,
                FinancePayeeProjectProfile.payee_id == payee.id,
                FinancePayeeProjectProfile.project_id == project_id,
            )
        )
        if existing_profile is not None:
            raise FinanceConflictError("PAYEE_PROFILE_EXISTS")
        profile = FinancePayeeProjectProfile(
            id=new_record_id(),
            source_instance_id=source_instance_id,
            payee_id=payee.id,
            project_id=project_id,
            verification_status="verified",
            suspended=False,
            revision=1,
        )
        self._session.add(profile)
        await self._session.flush()
        return payee, profile

    async def get_payee_profile(
        self,
        *,
        source_instance_id: UUID,
        project_id: UUID,
        payee_id: UUID,
    ) -> tuple[FinancePayee, FinancePayeeProjectProfile]:
        """Handle get payee profile for Finance."""
        profile = await self._session.scalar(
            select(FinancePayeeProjectProfile).where(
                FinancePayeeProjectProfile.source_instance_id == source_instance_id,
                FinancePayeeProjectProfile.project_id == project_id,
                FinancePayeeProjectProfile.payee_id == payee_id,
            )
        )
        if profile is None:
            raise FinanceNotFoundError("PAYEE_NOT_FOUND")
        payee = await self._session.get(FinancePayee, payee_id)
        if payee is None:
            raise FinanceNotFoundError("PAYEE_NOT_FOUND")
        return payee, profile

    async def set_payee_suspension(
        self,
        *,
        source_instance_id: UUID,
        project_id: UUID,
        payee_id: UUID,
        suspended: bool,
        reason: str,
    ) -> FinancePayeeProjectProfile:
        """Handle set payee suspension for Finance."""
        _validate_ascii_token(reason, field="reason", max_len=200)
        profile = await self._session.scalar(
            select(FinancePayeeProjectProfile)
            .where(
                FinancePayeeProjectProfile.source_instance_id == source_instance_id,
                FinancePayeeProjectProfile.project_id == project_id,
                FinancePayeeProjectProfile.payee_id == payee_id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if profile is None:
            raise FinanceNotFoundError("PAYEE_NOT_FOUND")
        profile.suspended = suspended
        profile.revision += 1
        profile.updated_at = _now()
        await self._session.flush()
        return profile

    async def register_destination(
        self,
        *,
        source_instance_id: UUID,
        project_id: UUID,
        payee_id: UUID,
        recipient_code: str,
        currency: str,
        verification_reference: str,
    ) -> tuple[FinancePayeeDestinationVersion, FinanceDestinationVerification]:
        """Encrypt recipient code with AAD and stage pending provider verification (§11.3)."""
        if currency != "NGN":
            raise FinanceValidationError("UNSUPPORTED_CURRENCY", "Only NGN destinations are supported.")
        _validate_ascii_token(verification_reference, field="verification_reference")
        if self._encryption_key is None:
            raise FinancePreconditionError("ENCRYPTION_KEY_REQUIRED")
        profile = await self._session.scalar(
            select(FinancePayeeProjectProfile)
            .where(
                FinancePayeeProjectProfile.source_instance_id == source_instance_id,
                FinancePayeeProjectProfile.project_id == project_id,
                FinancePayeeProjectProfile.payee_id == payee_id,
            )
            .with_for_update()
        )
        if profile is None:
            raise FinanceNotFoundError("PAYEE_NOT_FOUND")
        try:
            encrypted = encrypt_destination_recipient(
                recipient_code=recipient_code,
                currency=currency,
                source_instance_id=source_instance_id,
                project_id=project_id,
                payee_id=payee_id,
                key_id=self._encryption_key_id,
                key=self._encryption_key,
            )
        except DestinationCryptoError as exc:
            raise FinanceValidationError("INVALID_RECIPIENT_CODE", str(exc)) from exc
        max_version = await self._session.scalar(
            select(func.coalesce(func.max(FinancePayeeDestinationVersion.version), 0)).where(
                FinancePayeeDestinationVersion.payee_profile_id == profile.id
            )
        )
        dest = FinancePayeeDestinationVersion(
            id=new_record_id(),
            source_instance_id=source_instance_id,
            project_id=project_id,
            payee_profile_id=profile.id,
            version=int(max_version or 0) + 1,
            currency="NGN",
            provider_key="paystack",
            encrypted_recipient_payload=encrypted.ciphertext,
            masked_label=encrypted.masked_descriptor,
            recipient_fingerprint=encrypted.destination_digest,
            provider_recipient_code=None,
            status="pending_verification",
        )
        self._session.add(dest)
        await self._session.flush()
        verif = FinanceDestinationVerification(
            id=new_record_id(),
            source_instance_id=source_instance_id,
            project_id=project_id,
            payee_profile_id=profile.id,
            destination_version_id=dest.id,
            attempt_ordinal=1,
            status="pending",
        )
        self._session.add(verif)
        await self._session.flush()
        return dest, verif

    async def record_destination_verification(
        self,
        *,
        destination_id: UUID,
        succeeded: bool,
        recipient_code: str | None = None,
        provider_recipient_id: str | None = None,
        provider_integration_id: str | None = None,
        failure_code: str | None = None,
    ) -> FinancePayeeDestinationVersion:
        """Record provider verification outcome for a pending destination version."""
        dest = await self._session.scalar(
            select(FinancePayeeDestinationVersion)
            .where(FinancePayeeDestinationVersion.id == destination_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if dest is None:
            raise FinanceNotFoundError("DESTINATION_NOT_FOUND")
        if dest.status != "pending_verification":
            return dest
        profile = await self._session.get(FinancePayeeProjectProfile, dest.payee_profile_id)
        assert profile is not None
        verif = await self._session.scalar(
            select(FinanceDestinationVerification)
            .where(FinanceDestinationVerification.destination_version_id == dest.id)
            .order_by(FinanceDestinationVerification.attempt_ordinal.desc())
            .limit(1)
            .with_for_update()
        )
        now = _now()
        if succeeded:
            dest.status = "verified"
            dest.provider_recipient_code = provider_recipient_id
            if recipient_code is not None:
                dest.recipient_fingerprint = compute_destination_digest(
                    source_instance_id=dest.source_instance_id,
                    project_id=dest.project_id,
                    payee_id=profile.payee_id,
                    currency=dest.currency,
                    recipient_code=recipient_code,
                    provider_recipient_id=provider_recipient_id,
                    provider_integration_id=provider_integration_id,
                )
            if verif is not None:
                verif.status = "verified"
                verif.provider_reference = provider_recipient_id
                verif.completed_at = now
        else:
            dest.status = "verification_failed"
            if verif is not None:
                verif.status = "failed"
                verif.failure_code = failure_code or "VERIFICATION_FAILED"
                verif.completed_at = now
        dest.updated_at = now
        await self._session.flush()
        return dest

    async def activate_destination(
        self,
        *,
        source_instance_id: UUID,
        project_id: UUID,
        payee_id: UUID,
        destination_id: UUID,
        expected_destination_digest: str,
    ) -> FinancePayeeDestinationVersion:
        """Activate a verified destination matching exact expected digest (§11.3)."""
        profile = await self._session.scalar(
            select(FinancePayeeProjectProfile)
            .where(
                FinancePayeeProjectProfile.source_instance_id == source_instance_id,
                FinancePayeeProjectProfile.project_id == project_id,
                FinancePayeeProjectProfile.payee_id == payee_id,
            )
            .with_for_update()
        )
        if profile is None:
            raise FinanceNotFoundError("PAYEE_NOT_FOUND")
        dest = await self._session.scalar(
            select(FinancePayeeDestinationVersion)
            .where(
                FinancePayeeDestinationVersion.id == destination_id,
                FinancePayeeDestinationVersion.payee_profile_id == profile.id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if dest is None:
            raise FinanceNotFoundError("DESTINATION_NOT_FOUND")
        if dest.status != "verified":
            raise FinanceConflictError("DESTINATION_NOT_VERIFIED")
        if dest.recipient_fingerprint != expected_destination_digest:
            raise FinanceConflictError("DESTINATION_DIGEST_MISMATCH")
        now = _now()
        prior_actives = await self._session.scalars(
            select(FinancePayeeDestinationVersion)
            .where(
                FinancePayeeDestinationVersion.payee_profile_id == profile.id,
                FinancePayeeDestinationVersion.status == "active",
            )
            .with_for_update()
        )
        for prior in prior_actives.all():
            prior.status = "revoked"
            prior.updated_at = now
        dest.status = "active"
        dest.updated_at = now
        await self._session.flush()
        return dest

    async def revoke_destination(
        self,
        *,
        source_instance_id: UUID,
        project_id: UUID,
        payee_id: UUID,
        destination_id: UUID,
        reason: str,
    ) -> FinancePayeeDestinationVersion:
        """Handle revoke destination for Finance."""
        _validate_ascii_token(reason, field="reason", max_len=200)
        profile = await self._session.scalar(
            select(FinancePayeeProjectProfile).where(
                FinancePayeeProjectProfile.source_instance_id == source_instance_id,
                FinancePayeeProjectProfile.project_id == project_id,
                FinancePayeeProjectProfile.payee_id == payee_id,
            )
        )
        if profile is None:
            raise FinanceNotFoundError("PAYEE_NOT_FOUND")
        dest = await self._session.scalar(
            select(FinancePayeeDestinationVersion)
            .where(
                FinancePayeeDestinationVersion.id == destination_id,
                FinancePayeeDestinationVersion.payee_profile_id == profile.id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if dest is None:
            raise FinanceNotFoundError("DESTINATION_NOT_FOUND")
        dest.status = "revoked"
        dest.updated_at = _now()
        await self._session.flush()
        return dest

    @staticmethod
    def _validate_rule_body(
        instrument_type: str,
        unit_code: str,
        points_credit_enabled: bool,
        ngn_per_point: str | None,
    ) -> dict[str, Any]:
        """Handle validate rule body for Finance."""
        if instrument_type == "money":
            if unit_code != "NGN" or points_credit_enabled or ngn_per_point is not None:
                raise FinanceValidationError(
                    "INVALID_MONEY_RULE",
                    "Money/NGN rule requires unit_code=NGN, points_credit_enabled=false, ngn_per_point=null.",
                )
        elif instrument_type == "project_points":
            if not unit_code or len(unit_code) > 64:
                raise FinanceValidationError("INVALID_UNIT_CODE")
            if ngn_per_point is not None:
                try:
                    validate_ngn_per_point(ngn_per_point)
                except FinanceConversionError as exc:
                    raise FinanceValidationError("INVALID_CONVERSION_RATE", str(exc)) from exc
            if not points_credit_enabled and ngn_per_point is None:
                raise FinanceValidationError(
                    "NO_FULFILLMENT_MODE_ENABLED",
                    "A points rule must enable points_credit_enabled or provide ngn_per_point.",
                )
        else:
            raise FinanceValidationError("INVALID_INSTRUMENT_TYPE")
        return {
            "instrument_type": instrument_type,
            "unit_code": unit_code,
            "points_credit_enabled": points_credit_enabled,
            "ngn_per_point": ngn_per_point,
        }

    async def create_rule_draft(
        self,
        *,
        source_instance_id: UUID,
        project_id: UUID,
        instrument_type: str,
        unit_code: str,
        points_credit_enabled: bool,
        ngn_per_point: str | None,
    ) -> FinanceRuleVersion:
        """Handle create rule draft for Finance."""
        proj_exec = await self._session.scalar(
            select(FinanceProjectExecution)
            .where(
                FinanceProjectExecution.source_instance_id == source_instance_id,
                FinanceProjectExecution.project_id == project_id,
            )
            .with_for_update(read=True)
        )
        if proj_exec is None:
            raise FinancePreconditionError("PROJECT_EXECUTION_NOT_REGISTERED")
        body = self._validate_rule_body(instrument_type, unit_code, points_credit_enabled, ngn_per_point)
        max_ver = await self._session.scalar(
            select(func.coalesce(func.max(FinanceRuleVersion.version), 0)).where(
                FinanceRuleVersion.source_instance_id == source_instance_id,
                FinanceRuleVersion.project_id == project_id,
                FinanceRuleVersion.instrument == instrument_type,
                FinanceRuleVersion.unit_code == unit_code,
            )
        )
        row = FinanceRuleVersion(
            id=new_record_id(),
            source_instance_id=source_instance_id,
            project_id=project_id,
            instrument=instrument_type,
            unit_code=unit_code,
            version=int(max_ver or 0) + 1,
            status="draft",
            rule_body=body,
            rule_digest=canonical_json_hash(body),
            draft_revision=1,
        )
        self._session.add(row)
        await self._session.flush()
        return row

    async def update_rule_draft(
        self,
        *,
        rule_id: UUID,
        expected_revision: int,
        points_credit_enabled: bool,
        ngn_per_point: str | None,
    ) -> FinanceRuleVersion:
        """Handle update rule draft for Finance."""
        row = await self._session.scalar(
            select(FinanceRuleVersion)
            .where(FinanceRuleVersion.id == rule_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if row is None:
            raise FinanceNotFoundError("RULE_NOT_FOUND")
        if row.status != "draft":
            raise FinanceConflictError("RULE_NOT_DRAFT")
        if row.draft_revision != expected_revision:
            raise FinanceConflictError("REVISION_CONFLICT")
        body = self._validate_rule_body(row.instrument, row.unit_code, points_credit_enabled, ngn_per_point)
        row.rule_body = body
        row.rule_digest = canonical_json_hash(body)
        row.draft_revision += 1
        row.updated_at = _now()
        await self._session.flush()
        return row

    async def publish_rule(
        self,
        *,
        rule_id: UUID,
        expected_revision: int,
        expected_active_rule_id: UUID | None,
    ) -> FinanceRuleVersion:
        """Atomically publish draft rule and retire prior active rule for same key (§11.4)."""
        row = await self._session.scalar(
            select(FinanceRuleVersion)
            .where(FinanceRuleVersion.id == rule_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if row is None:
            raise FinanceNotFoundError("RULE_NOT_FOUND")
        if row.status != "draft":
            raise FinanceConflictError("RULE_NOT_DRAFT")
        if row.draft_revision != expected_revision:
            raise FinanceConflictError("REVISION_CONFLICT")
        current_active = await self._session.scalar(
            select(FinanceRuleVersion)
            .where(
                FinanceRuleVersion.source_instance_id == row.source_instance_id,
                FinanceRuleVersion.project_id == row.project_id,
                FinanceRuleVersion.instrument == row.instrument,
                FinanceRuleVersion.unit_code == row.unit_code,
                FinanceRuleVersion.status == "published",
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        actual_active_id = current_active.id if current_active is not None else None
        if actual_active_id != expected_active_rule_id:
            raise FinanceConflictError("ACTIVE_RULE_CONFLICT")
        now = _now()
        if current_active is not None:
            current_active.status = "retired"
            current_active.retired_at = now
            current_active.updated_at = now
            await self._session.flush()
        row.status = "published"
        row.published_at = now
        row.updated_at = now
        await self._session.flush()
        return row

    async def create_arrangement(
        self,
        *,
        source_instance_id: UUID,
        project_id: UUID,
        payee_id: UUID,
        instrument_type: str,
        unit_code: str,
        mode: str,
        destination_id: UUID | None,
        agreement_reference: str | None,
        agreement_sha256: str | None,
        expected_active_arrangement_id: UUID | None,
    ) -> FinanceArrangementVersion:
        """Create new active arrangement and atomically supersede prior active selection (§11.5)."""
        profile = await self._session.scalar(
            select(FinancePayeeProjectProfile)
            .where(
                FinancePayeeProjectProfile.source_instance_id == source_instance_id,
                FinancePayeeProjectProfile.project_id == project_id,
                FinancePayeeProjectProfile.payee_id == payee_id,
            )
            .with_for_update()
        )
        if profile is None:
            raise FinanceNotFoundError("PAYEE_NOT_FOUND")
        if profile.suspended:
            raise FinanceConflictError("PAYEE_SUSPENDED")

        if mode == "money_ngn":
            if instrument_type != "money" or unit_code != "NGN":
                raise FinanceValidationError("MODE_INSTRUMENT_MISMATCH")
            if agreement_reference is None or agreement_sha256 is None:
                raise FinanceValidationError("BANK_TRANSFER_REQUIRES_DESTINATION_AND_AGREEMENT")
        elif mode == "points_credit":
            if instrument_type != "project_points":
                raise FinanceValidationError("MODE_INSTRUMENT_MISMATCH")
            if destination_id is not None:
                raise FinanceValidationError("POINTS_CREDIT_FORBIDS_DESTINATION")
        elif mode == "points_to_ngn":
            if instrument_type != "project_points":
                raise FinanceValidationError("MODE_INSTRUMENT_MISMATCH")
            if agreement_reference is None or agreement_sha256 is None:
                raise FinanceValidationError("BANK_TRANSFER_REQUIRES_DESTINATION_AND_AGREEMENT")
            active_rule = await self._session.scalar(
                select(FinanceRuleVersion).where(
                    FinanceRuleVersion.source_instance_id == source_instance_id,
                    FinanceRuleVersion.project_id == project_id,
                    FinanceRuleVersion.instrument == "project_points",
                    FinanceRuleVersion.unit_code == unit_code,
                    FinanceRuleVersion.status == "published",
                )
            )
            if active_rule is None or active_rule.rule_body.get("ngn_per_point") is None:
                raise FinancePreconditionError("PUBLISHED_CONVERSION_RATE_REQUIRED")
        else:
            raise FinanceValidationError("INVALID_ARRANGEMENT_MODE")

        if mode in ("money_ngn", "points_to_ngn") and destination_id is None:
            if self._encryption_key is None:
                raise FinancePreconditionError("ENCRYPTION_KEY_REQUIRED")
            payee = await self._session.get(FinancePayee, payee_id)
            if payee is None:
                raise FinanceNotFoundError("PAYEE_NOT_FOUND")
            materialized = await materialize_default_bank_destination(
                self._session,
                source_instance_id=source_instance_id,
                project_id=project_id,
                payee_id=payee.id,
                payee_profile_id=profile.id,
                contributor_id=payee.contributor_id,
                encryption_key=self._encryption_key,
                encryption_key_id=self._encryption_key_id,
            )
            if materialized is None:
                raise FinanceValidationError("BANK_TRANSFER_REQUIRES_DESTINATION_AND_AGREEMENT")
            destination_id = materialized.id

        if destination_id is not None:
            dest = await self._session.scalar(
                select(FinancePayeeDestinationVersion).where(
                    FinancePayeeDestinationVersion.id == destination_id,
                    FinancePayeeDestinationVersion.payee_profile_id == profile.id,
                    FinancePayeeDestinationVersion.status == "active",
                )
            )
            if dest is None:
                raise FinanceConflictError("ACTIVE_DESTINATION_REQUIRED")

        current_active = await self._session.scalar(
            select(FinanceArrangementVersion)
            .where(
                FinanceArrangementVersion.payee_profile_id == profile.id,
                FinanceArrangementVersion.instrument == instrument_type,
                FinanceArrangementVersion.unit_code == unit_code,
                FinanceArrangementVersion.status == "active",
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        actual_active_id = current_active.id if current_active is not None else None
        if actual_active_id != expected_active_arrangement_id:
            raise FinanceConflictError("ACTIVE_ARRANGEMENT_CONFLICT")
        now = _now()
        if current_active is not None:
            current_active.status = "superseded"
            current_active.updated_at = now
            await self._session.flush()

        max_ver = await self._session.scalar(
            select(func.coalesce(func.max(FinanceArrangementVersion.version), 0)).where(
                FinanceArrangementVersion.payee_profile_id == profile.id,
                FinanceArrangementVersion.instrument == instrument_type,
                FinanceArrangementVersion.unit_code == unit_code,
            )
        )
        row = FinanceArrangementVersion(
            id=new_record_id(),
            source_instance_id=source_instance_id,
            project_id=project_id,
            payee_profile_id=profile.id,
            instrument=instrument_type,
            unit_code=unit_code,
            mode=mode,
            version=int(max_ver or 0) + 1,
            destination_version_id=destination_id,
            agreement_ref=agreement_reference,
            agreement_sha256=agreement_sha256,
            status="active",
        )
        self._session.add(row)
        await self._session.flush()
        return row
