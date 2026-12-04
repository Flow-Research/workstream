"""Finance obligation admission, planning, authorization, points credit, and transfer execution (§9, §12–13).

Caller owns the database transaction and acquires REV/AUTH/source-currentness
locks in §8.5 order before calling mutating methods here. Never performs network
I/O inside a database transaction.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.hashing import canonical_json_hash
from app.core.identifiers import new_record_id
from app.modules.finance.conversion import (
    FinanceConversionError,
    SettlementPlanHashInput,
    build_settlement_plan_hash,
    compute_money_ngn_payout,
    compute_points_to_ngn_payout,
    provider_transfer_reference,
)
from app.modules.finance.errors import (
    FinanceConflictError,
    FinanceNotFoundError,
    FinancePreconditionError,
    FinanceValidationError,
)
from app.modules.finance.models import (
    FinanceArrangementVersion,
    FinanceFulfillmentAuthorization,
    FinanceFulfillmentEvent,
    FinanceObligation,
    FinancePayee,
    FinancePayeeDestinationVersion,
    FinancePayeeProjectProfile,
    FinancePointCredit,
    FinancePointCreditIntent,
    FinanceProjectExecution,
    FinanceProviderEventInbox,
    FinanceRuleVersion,
    FinanceSettlementPlan,
    FinanceSourceBinding,
    FinanceSourceInstance,
    FinanceTransferAttempt,
    FinanceTransferObservation,
)

_UNRESOLVED_ATTEMPT_STATUSES = frozenset(
    {"pending_dispatch", "dispatch_started", "otp_required", "pending_provider"}
)
_REPLACEMENT_REASONS = frozenset(
    {"destination_change", "arrangement_change", "finance_rule_change", "authority_change"}
)


def _now() -> datetime:
    """Handle now for Finance."""
    return datetime.now(UTC)


@dataclass(frozen=True, slots=True)
class AuthorizationCreatedResult:
    """HTTP 202 payload fields returned by fulfillment-authorizations (§11.6)."""

    authorization_id: UUID
    obligation_id: UUID
    plan_hash: str
    attempt_id: UUID
    attempt_ordinal: int
    processing_status: str = "ready"
    replay: bool = False


class FinanceExecutionService:
    """Owner of Finance obligation lifecycle, planning, credits, and transfer attempts."""

    def __init__(
        self,
        session: AsyncSession,
        *,
        min_transfer_kobo: int,
        max_transfer_kobo: int,
        provider_account_key: str = "paystack:default",
    ) -> None:
        """Handle init for Finance."""
        self._session = session
        self._min_kobo = min_transfer_kobo
        self._max_kobo = max_transfer_kobo
        self._provider_account_key = provider_account_key

    async def admit_obligation(
        self,
        *,
        source_instance_id: UUID,
        envelope: dict[str, Any],
    ) -> tuple[FinanceObligation, bool]:
        """Durably admit an immutable source obligation or return exact replay (§9.1)."""
        award_id = UUID(envelope["award_id"])
        existing = await self._session.scalar(
            select(FinanceObligation)
            .where(
                FinanceObligation.source_instance_id == source_instance_id,
                FinanceObligation.award_id == award_id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if existing is not None:
            if (
                existing.obligation_digest != envelope["obligation_digest"]
                or existing.source_award_digest != envelope["source_award_digest"]
                or existing.fulfillment_root_id != UUID(envelope["fulfillment_root_id"])
            ):
                raise FinanceConflictError("OBLIGATION_DIGEST_CONFLICT")
            return existing, False

        canonical_binding_id = UUID(envelope["adapter_binding_id"])
        binding = await self._session.scalar(
            select(FinanceSourceBinding).where(
                FinanceSourceBinding.source_instance_id == source_instance_id,
                FinanceSourceBinding.canonical_binding_id == canonical_binding_id,
            )
        )
        if binding is None:
            raise FinanceConflictError("BINDING_NOT_REGISTERED")
        if (
            binding.project_id != UUID(envelope["project_id"])
            or binding.instrument != envelope["instrument_type"]
            or binding.route_key != envelope["route_key"]
        ):
            raise FinanceConflictError("BINDING_ENVELOPE_MISMATCH")

        row = FinanceObligation(
            id=new_record_id(),
            source_instance_id=source_instance_id,
            source_binding_id=binding.id,
            canonical_binding_id=canonical_binding_id,
            project_id=UUID(envelope["project_id"]),
            award_id=award_id,
            fulfillment_root_id=UUID(envelope["fulfillment_root_id"]),
            contributor_id=UUID(envelope["contributor_id"]),
            instrument=envelope["instrument_type"],
            unit_code=envelope["unit_code"],
            route_key=envelope["route_key"],
            source_award_digest=envelope["source_award_digest"],
            obligation_digest=envelope["obligation_digest"],
            envelope_body=dict(envelope),
            operational_status="admitted",
        )
        try:
            async with self._session.begin_nested():
                self._session.add(row)
                await self._session.flush()
        except IntegrityError:
            raced = await self._session.scalar(
                select(FinanceObligation)
                .where(
                    FinanceObligation.source_instance_id == source_instance_id,
                    FinanceObligation.award_id == award_id,
                )
                .with_for_update()
                .execution_options(populate_existing=True)
            )
            if raced is None:
                raise
            if (
                raced.obligation_digest != envelope["obligation_digest"]
                or raced.source_award_digest != envelope["source_award_digest"]
                or raced.fulfillment_root_id != UUID(envelope["fulfillment_root_id"])
            ):
                raise FinanceConflictError("OBLIGATION_DIGEST_CONFLICT") from None
            return raced, False
        return row, True

    async def _require_execution_enabled(self, obligation: FinanceObligation) -> None:
        """Handle require execution enabled for Finance."""
        source = await self._session.scalar(
            select(FinanceSourceInstance).where(
                FinanceSourceInstance.source_instance_id == obligation.source_instance_id
            )
        )
        binding = await self._session.get(FinanceSourceBinding, obligation.source_binding_id)
        proj_exec = await self._session.scalar(
            select(FinanceProjectExecution).where(
                FinanceProjectExecution.source_instance_id == obligation.source_instance_id,
                FinanceProjectExecution.project_id == obligation.project_id,
            )
        )
        if not (
            source and source.enabled and binding and binding.enabled and proj_exec and proj_exec.enabled
        ):
            raise FinancePreconditionError("FINANCE_EXECUTION_DISABLED")

    async def _build_plan_for_locked_obligation(
        self,
        obligation: FinanceObligation,
        *,
        plan_version: int,
    ) -> FinanceSettlementPlan | None:
        """Handle build plan for locked obligation for Finance."""
        rule = await self._session.scalar(
            select(FinanceRuleVersion).where(
                FinanceRuleVersion.source_instance_id == obligation.source_instance_id,
                FinanceRuleVersion.project_id == obligation.project_id,
                FinanceRuleVersion.instrument == obligation.instrument,
                FinanceRuleVersion.unit_code == obligation.unit_code,
                FinanceRuleVersion.status == "published",
            )
        )
        if rule is None:
            return None
        payee = await self._session.scalar(
            select(FinancePayee).where(
                FinancePayee.source_instance_id == obligation.source_instance_id,
                FinancePayee.contributor_id == obligation.contributor_id,
            )
        )
        if payee is None:
            return None
        profile = await self._session.scalar(
            select(FinancePayeeProjectProfile).where(
                FinancePayeeProjectProfile.source_instance_id == obligation.source_instance_id,
                FinancePayeeProjectProfile.payee_id == payee.id,
                FinancePayeeProjectProfile.project_id == obligation.project_id,
                FinancePayeeProjectProfile.suspended.is_(False),
            )
        )
        if profile is None:
            return None
        arrangement = await self._session.scalar(
            select(FinanceArrangementVersion).where(
                FinanceArrangementVersion.payee_profile_id == profile.id,
                FinanceArrangementVersion.instrument == obligation.instrument,
                FinanceArrangementVersion.unit_code == obligation.unit_code,
                FinanceArrangementVersion.status == "active",
            )
        )
        if arrangement is None:
            return None

        dest: FinancePayeeDestinationVersion | None = None
        if arrangement.mode in ("money_ngn", "points_to_ngn"):
            if arrangement.destination_version_id is None:
                return None
            dest = await self._session.scalar(
                select(FinancePayeeDestinationVersion).where(
                    FinancePayeeDestinationVersion.id == arrangement.destination_version_id,
                    FinancePayeeDestinationVersion.payee_profile_id == profile.id,
                    FinancePayeeDestinationVersion.status == "active",
                )
            )
            if dest is None:
                return None
            if arrangement.agreement_ref is None or arrangement.agreement_sha256 is None:
                return None

        original_quantity = str(obligation.envelope_body["quantity"])
        ngn_per_point: str | None = None
        exact_ngn_product: str | None = None
        payout_ngn: str | None = None
        payout_kobo: int | None = None
        payout_currency: str | None = None

        try:
            if arrangement.mode == "money_ngn":
                conv = compute_money_ngn_payout(
                    original_quantity, min_kobo=self._min_kobo, max_kobo=self._max_kobo
                )
                exact_ngn_product, payout_ngn, payout_kobo = (
                    conv.exact_ngn_product,
                    conv.payout_ngn,
                    conv.payout_kobo,
                )
                payout_currency = "NGN"
            elif arrangement.mode == "points_to_ngn":
                rate = rule.rule_body.get("ngn_per_point")
                if rate is None:
                    return None
                conv = compute_points_to_ngn_payout(
                    original_quantity, str(rate), min_kobo=self._min_kobo, max_kobo=self._max_kobo
                )
                ngn_per_point = str(rate)
                exact_ngn_product, payout_ngn, payout_kobo = (
                    conv.exact_ngn_product,
                    conv.payout_ngn,
                    conv.payout_kobo,
                )
                payout_currency = "NGN"
            elif arrangement.mode == "points_credit":
                if not rule.rule_body.get("points_credit_enabled"):
                    return None
        except FinanceConversionError as exc:
            raise FinanceValidationError(exc.code.upper(), str(exc)) from exc

        plan_id = new_record_id()
        now = _now()
        plan_inputs, plan_hash = build_settlement_plan_hash(
            SettlementPlanHashInput(
                plan_id=plan_id,
                obligation_id=obligation.id,
                plan_version=plan_version,
                source_award_digest=obligation.source_award_digest,
                finance_rule_version_id=rule.id,
                arrangement_version_id=arrangement.id,
                payee_id=payee.id,
                payee_project_profile_id=profile.id,
                mode=arrangement.mode,
                original_instrument_type=obligation.instrument,
                original_unit_code=obligation.unit_code,
                original_quantity=original_quantity,
                destination_id=dest.id if dest else None,
                destination_digest=dest.recipient_fingerprint if dest else None,
                ngn_per_point=ngn_per_point,
                exact_ngn_product=exact_ngn_product,
                payout_ngn=payout_ngn,
                payout_kobo=payout_kobo,
                agreement_reference=arrangement.agreement_ref,
                agreement_sha256=arrangement.agreement_sha256,
                created_at=now,
            )
        )
        plan = FinanceSettlementPlan(
            id=plan_id,
            source_instance_id=obligation.source_instance_id,
            project_id=obligation.project_id,
            obligation_id=obligation.id,
            plan_version=plan_version,
            plan_hash=plan_hash,
            plan_inputs=plan_inputs,
            rule_version_id=rule.id,
            arrangement_version_id=arrangement.id,
            destination_version_id=dest.id if dest else None,
            payout_currency=payout_currency,
            payout_minor_units=payout_kobo,
            status="ready",
            created_at=now,
            updated_at=now,
        )
        self._session.add(plan)
        await self._session.flush()
        return plan

    async def plan_obligation(self, *, obligation_id: UUID) -> tuple[FinanceObligation, FinanceSettlementPlan | None]:
        """Create immutable plan v1 or retain planning_blocked when config is missing (§12.1)."""
        obligation = await self._session.scalar(
            select(FinanceObligation)
            .where(FinanceObligation.id == obligation_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if obligation is None:
            raise FinanceNotFoundError("OBLIGATION_NOT_FOUND")
        if obligation.current_plan_id is not None:
            existing = await self._session.get(FinanceSettlementPlan, obligation.current_plan_id)
            return obligation, existing

        plan = await self._build_plan_for_locked_obligation(obligation, plan_version=1)
        if plan is None:
            obligation.operational_status = "planning_blocked"
            obligation.updated_at = _now()
            await self._session.flush()
            return obligation, None

        obligation.current_plan_id = plan.id
        obligation.operational_status = "planned"
        obligation.updated_at = _now()
        if plan.plan_inputs["mode"] == "points_credit":
            self._session.add(
                FinancePointCreditIntent(
                    id=new_record_id(),
                    obligation_id=obligation.id,
                    plan_id=plan.id,
                    intent_generation=1,
                    status="pending",
                )
            )
        await self._session.flush()
        return obligation, plan

    async def replace_plan(
        self,
        *,
        obligation_id: UUID,
        expected_plan_hash: str,
        reason: str,
    ) -> tuple[FinanceObligation, FinanceSettlementPlan]:
        """Explicit plan replacement with atomic never-dispatched attempt cancellation (§12.6)."""
        if reason not in _REPLACEMENT_REASONS:
            raise FinanceValidationError("INVALID_REPLACEMENT_REASON")
        obligation = await self._session.scalar(
            select(FinanceObligation)
            .where(FinanceObligation.id == obligation_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if obligation is None:
            raise FinanceNotFoundError("OBLIGATION_NOT_FOUND")
        if obligation.operational_status in ("fulfilled", "exception"):
            raise FinanceConflictError("OBLIGATION_ALREADY_TERMINAL")
        if obligation.current_plan_id is None:
            raise FinanceConflictError("NO_CURRENT_PLAN")
        current_plan = await self._session.scalar(
            select(FinanceSettlementPlan)
            .where(FinanceSettlementPlan.id == obligation.current_plan_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if current_plan is None or current_plan.plan_hash != expected_plan_hash:
            raise FinanceConflictError("PLAN_CONFLICT")

        prior_credit = await self._session.scalar(
            select(FinancePointCredit.id).where(FinancePointCredit.obligation_id == obligation.id)
        )
        if prior_credit is not None:
            raise FinanceConflictError("OBLIGATION_ALREADY_FULFILLED")

        attempts = list(
            (
                await self._session.scalars(
                    select(FinanceTransferAttempt)
                    .where(FinanceTransferAttempt.obligation_id == obligation.id)
                    .order_by(FinanceTransferAttempt.attempt_ordinal.asc())
                    .with_for_update()
                    .execution_options(populate_existing=True)
                )
            ).all()
        )
        now = _now()
        for attempt in attempts:
            if attempt.status in ("failed", "canceled_before_dispatch"):
                continue
            if attempt.status == "pending_dispatch" and attempt.dispatch_started_at is None:
                obs_count = await self._session.scalar(
                    select(func.count(FinanceTransferObservation.id)).where(
                        FinanceTransferObservation.attempt_id == attempt.id
                    )
                )
                if int(obs_count or 0) > 0:
                    raise FinanceConflictError("ATTEMPT_NOT_CANCELABLE")
                attempt.status = "canceled_before_dispatch"
                attempt.canceled_at = now
                attempt.intent_generation += 1
                attempt.updated_at = now
                cancel_body = {"reason": reason, "canceled_before_dispatch": True}
                self._session.add(
                    FinanceTransferObservation(
                        id=new_record_id(),
                        obligation_id=obligation.id,
                        attempt_id=attempt.id,
                        observation_ordinal=1,
                        kind="canceled_before_dispatch",
                        provider_status=None,
                        observation_body=cancel_body,
                        observation_digest=canonical_json_hash(cancel_body),
                        observed_at=now,
                    )
                )
                continue
            raise FinanceConflictError("UNRESOLVED_OR_TERMINAL_ATTEMPT_BLOCKS_REPLACEMENT")

        # Cancel any pending point credit intents on old plan
        pending_intents = list(
            (
                await self._session.scalars(
                    select(FinancePointCreditIntent)
                    .where(
                        FinancePointCreditIntent.obligation_id == obligation.id,
                        FinancePointCreditIntent.status == "pending",
                    )
                    .with_for_update()
                )
            ).all()
        )
        for intent in pending_intents:
            intent.status = "canceled"
            intent.updated_at = now

        current_plan.status = "superseded"
        current_plan.updated_at = now
        next_version = current_plan.plan_version + 1
        new_plan = await self._build_plan_for_locked_obligation(obligation, plan_version=next_version)
        if new_plan is None:
            raise FinancePreconditionError("CONFIGURATION_MISSING")

        obligation.current_plan_id = new_plan.id
        obligation.operational_status = "planned"
        obligation.updated_at = now
        if new_plan.plan_inputs["mode"] == "points_credit":
            max_gen = await self._session.scalar(
                select(func.coalesce(func.max(FinancePointCreditIntent.intent_generation), 0)).where(
                    FinancePointCreditIntent.obligation_id == obligation.id
                )
            )
            self._session.add(
                FinancePointCreditIntent(
                    id=new_record_id(),
                    obligation_id=obligation.id,
                    plan_id=new_plan.id,
                    intent_generation=int(max_gen or 0) + 1,
                    status="pending",
                )
            )
        await self._session.flush()
        return obligation, new_plan

    async def execute_points_credit(
        self,
        *,
        obligation_id: UUID,
    ) -> tuple[FinancePointCredit, FinanceFulfillmentEvent]:
        """Atomically credit points_credit plan, mark fulfilled, and append fulfilled event (§12.3)."""
        obligation = await self._session.scalar(
            select(FinanceObligation)
            .where(FinanceObligation.id == obligation_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if obligation is None:
            raise FinanceNotFoundError("OBLIGATION_NOT_FOUND")
        await self._require_execution_enabled(obligation)
        if obligation.current_plan_id is None:
            raise FinancePreconditionError("NO_CURRENT_PLAN")
        plan = await self._session.scalar(
            select(FinanceSettlementPlan)
            .where(FinanceSettlementPlan.id == obligation.current_plan_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if plan is None or plan.plan_inputs.get("mode") != "points_credit":
            raise FinanceConflictError("PLAN_NOT_POINTS_CREDIT")

        profile = await self._session.get(
            FinancePayeeProjectProfile, UUID(plan.plan_inputs["payee_project_profile_id"])
        )
        arrangement = await self._session.get(FinanceArrangementVersion, plan.arrangement_version_id)
        if profile is None or profile.suspended or arrangement is None or arrangement.status != "active":
            raise FinancePreconditionError("PAYEE_OR_ARRANGEMENT_INELIGIBLE")

        intent = await self._session.scalar(
            select(FinancePointCreditIntent)
            .where(
                FinancePointCreditIntent.obligation_id == obligation.id,
                FinancePointCreditIntent.plan_id == plan.id,
                FinancePointCreditIntent.status == "pending",
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if intent is None:
            raise FinanceConflictError("POINTS_CREDIT_INTENT_UNAVAILABLE")

        now = _now()
        credit = FinancePointCredit(
            id=new_record_id(),
            obligation_id=obligation.id,
            plan_id=plan.id,
            credit_intent_id=intent.id,
            project_id=obligation.project_id,
            contributor_id=obligation.contributor_id,
            unit_code=obligation.unit_code,
            quantity_text=str(obligation.envelope_body["quantity"]),
            credited_at=now,
        )
        self._session.add(credit)
        intent.status = "credited"
        intent.updated_at = now
        plan.status = "fulfilled"
        plan.updated_at = now
        obligation.operational_status = "fulfilled"
        obligation.updated_at = now

        event_id = new_record_id()
        event_body = {
            "contract_version": 1,
            "external_event_id": str(event_id),
            "source_instance_id": str(obligation.source_instance_id),
            "fulfillment_root_id": str(obligation.fulfillment_root_id),
            "award_id": str(obligation.award_id),
            "adapter_binding_id": str(obligation.canonical_binding_id),
            "reported_status": "fulfilled",
            "fulfilled_instrument_type": obligation.instrument,
            "fulfilled_unit_code": obligation.unit_code,
            "fulfilled_quantity": str(obligation.envelope_body["quantity"]),
            "occurred_at": now.isoformat(timespec="microseconds").replace("+00:00", "Z"),
            "finance_point_credit_id": str(credit.id),
        }
        event = FinanceFulfillmentEvent(
            id=event_id,
            obligation_id=obligation.id,
            event_kind="fulfillment_report",
            reported_status="fulfilled",
            exception_kind=None,
            prerequisite_event_id=None,
            event_body=event_body,
            event_digest=canonical_json_hash(event_body),
            created_at=now,
        )
        self._session.add(event)
        await self._session.flush()
        return credit, event

    async def authorize_bank_transfer(
        self,
        *,
        obligation_id: UUID,
        expected_plan_hash: str,
        expected_source_award_digest: str,
        agreement_reference: str,
        agreement_sha256: str,
        prior_payment_checked: bool,
        prior_payment_result: str,
        verification_reference: str,
        expected_previous_attempt_id: UUID | None,
        authorizer_actor_id: UUID,
        authorizer_identity_link_id: UUID,
        authorizer_grant_id: UUID,
        authorization_decision_id: UUID,
        source_evidence_digest: str,
    ) -> AuthorizationCreatedResult:
        """Record one human's bank-transfer authorization and stage attempt atomically (§11.6, §12.4)."""
        if prior_payment_checked is not True or prior_payment_result != "not_fulfilled":
            raise FinanceValidationError(
                "PRIOR_FULFILLMENT_UNRESOLVED",
                "Prior fulfillment check must confirm not_fulfilled.",
            )
        if not verification_reference or not verification_reference.isascii() or len(verification_reference) > 128:
            raise FinanceValidationError("INVALID_VERIFICATION_REFERENCE")

        obligation = await self._session.scalar(
            select(FinanceObligation)
            .where(FinanceObligation.id == obligation_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if obligation is None:
            raise FinanceNotFoundError("OBLIGATION_NOT_FOUND")
        await self._require_execution_enabled(obligation)
        if obligation.source_award_digest != expected_source_award_digest:
            raise FinanceConflictError("SOURCE_EVIDENCE_CONFLICT")
        if obligation.current_plan_id is None:
            raise FinanceConflictError("PLAN_CONFLICT")

        plan = await self._session.scalar(
            select(FinanceSettlementPlan)
            .where(FinanceSettlementPlan.id == obligation.current_plan_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if plan is None or plan.plan_hash != expected_plan_hash:
            raise FinanceConflictError("PLAN_CONFLICT")
        if plan.plan_inputs.get("mode") == "points_credit":
            raise FinanceConflictError(
                "AUTHORIZATION_NOT_REQUIRED",
                "points_credit obligations execute automatically and do not accept manual authorization.",
            )
        if (
            plan.plan_inputs.get("agreement_reference") != agreement_reference
            or plan.plan_inputs.get("agreement_sha256") != agreement_sha256
        ):
            raise FinanceConflictError("AGREEMENT_ATTESTATION_MISMATCH")

        # Recheck pinned payee, arrangement, destination
        profile = await self._session.get(
            FinancePayeeProjectProfile, UUID(plan.plan_inputs["payee_project_profile_id"])
        )
        arrangement = await self._session.get(FinanceArrangementVersion, plan.arrangement_version_id)
        dest = await self._session.get(FinancePayeeDestinationVersion, plan.destination_version_id)
        if (
            profile is None
            or profile.suspended
            or arrangement is None
            or arrangement.status != "active"
            or dest is None
            or dest.status != "active"
        ):
            raise FinanceConflictError("PAYEE_OR_DESTINATION_INELIGIBLE")

        if obligation.operational_status in ("fulfilled", "exception"):
            raise FinanceConflictError("AUTHORIZATION_CONFLICT")

        attempts = list(
            (
                await self._session.scalars(
                    select(FinanceTransferAttempt)
                    .where(FinanceTransferAttempt.obligation_id == obligation.id)
                    .order_by(FinanceTransferAttempt.attempt_ordinal.asc())
                    .with_for_update()
                    .execution_options(populate_existing=True)
                )
            ).all()
        )
        if not attempts:
            if expected_previous_attempt_id is not None:
                raise FinanceConflictError("AUTHORIZATION_CONFLICT")
            next_ordinal = 1
        else:
            latest = attempts[-1]
            if latest.status not in ("failed", "canceled_before_dispatch"):
                raise FinanceConflictError("AUTHORIZATION_CONFLICT")
            if expected_previous_attempt_id != latest.id:
                raise FinanceConflictError("AUTHORIZATION_CONFLICT")
            next_ordinal = latest.attempt_ordinal + 1

        now = _now()
        auth_id = new_record_id()
        auth = FinanceFulfillmentAuthorization(
            id=auth_id,
            obligation_id=obligation.id,
            plan_id=plan.id,
            plan_hash=plan.plan_hash,
            authorizer_actor_id=authorizer_actor_id,
            authorizer_identity_link_id=authorizer_identity_link_id,
            authorizer_grant_id=authorizer_grant_id,
            authorization_decision_id=authorization_decision_id,
            source_evidence_digest=source_evidence_digest,
            agreement_attested=True,
            prior_fulfillment_attested=True,
            predecessor_attempt_id=expected_previous_attempt_id,
            created_at=now,
        )
        self._session.add(auth)
        await self._session.flush()

        attempt_id = new_record_id()
        attempt = FinanceTransferAttempt(
            id=attempt_id,
            obligation_id=obligation.id,
            plan_id=plan.id,
            authorization_id=auth.id,
            destination_version_id=dest.id,
            attempt_ordinal=next_ordinal,
            provider_account_key=self._provider_account_key,
            provider_reference=provider_transfer_reference(attempt_id),
            currency="NGN",
            amount_minor_units=int(plan.payout_minor_units or 0),
            intent_generation=1,
            status="pending_dispatch",
            created_at=now,
            updated_at=now,
        )
        self._session.add(attempt)
        obligation.operational_status = "authorized"
        obligation.updated_at = now
        await self._session.flush()
        return AuthorizationCreatedResult(
            authorization_id=auth.id,
            obligation_id=obligation.id,
            plan_hash=plan.plan_hash,
            attempt_id=attempt.id,
            attempt_ordinal=attempt.attempt_ordinal,
            processing_status="ready",
            replay=False,
        )

    async def begin_transfer_dispatch(
        self,
        *,
        attempt_id: UUID,
        expected_intent_generation: int = 1,
    ) -> FinanceTransferAttempt:
        """Commit dispatch_started linearization marker before calling Paystack (§12.5)."""
        attempt = await self._session.scalar(
            select(FinanceTransferAttempt)
            .where(FinanceTransferAttempt.id == attempt_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if attempt is None:
            raise FinanceNotFoundError("ATTEMPT_NOT_FOUND")
        obligation = await self._session.scalar(
            select(FinanceObligation)
            .where(FinanceObligation.id == attempt.obligation_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        assert obligation is not None
        await self._require_execution_enabled(obligation)
        if attempt.status != "pending_dispatch" or attempt.dispatch_started_at is not None:
            raise FinanceConflictError("ATTEMPT_NOT_DISPATCHABLE")
        if attempt.intent_generation != expected_intent_generation:
            raise FinanceConflictError("STALE_INTENT_GENERATION")
        if obligation.current_plan_id != attempt.plan_id:
            raise FinanceConflictError("PLAN_SUPERSEDED")
        dest = await self._session.get(FinancePayeeDestinationVersion, attempt.destination_version_id)
        if dest is None or dest.status != "active":
            raise FinanceConflictError("DESTINATION_INELIGIBLE")

        now = _now()
        attempt.status = "dispatch_started"
        attempt.dispatch_started_at = now
        attempt.updated_at = now
        obligation.operational_status = "dispatching"
        obligation.updated_at = now
        obs_body = {"reference": attempt.provider_reference, "purpose": "first_dispatch"}
        self._session.add(
            FinanceTransferObservation(
                id=new_record_id(),
                obligation_id=obligation.id,
                attempt_id=attempt.id,
                observation_ordinal=1,
                kind="dispatch_started",
                provider_status=None,
                observation_body=obs_body,
                observation_digest=canonical_json_hash(obs_body),
                observed_at=now,
            )
        )
        await self._session.flush()
        return attempt

    async def record_transfer_outcome(
        self,
        *,
        attempt_id: UUID,
        normalized_status: str,
        provider_transfer_code: str | None = None,
        provider_transfer_id: str | None = None,
        failure_reason_code: str | None = None,
        source_kind: str = "verification_poll",
    ) -> tuple[FinanceTransferAttempt, FinanceFulfillmentEvent | None]:
        """Persist normalized provider observation and emit report/exception preserving history (§13.7)."""
        attempt = await self._session.scalar(
            select(FinanceTransferAttempt)
            .where(FinanceTransferAttempt.id == attempt_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if attempt is None:
            raise FinanceNotFoundError("ATTEMPT_NOT_FOUND")
        obligation = await self._session.scalar(
            select(FinanceObligation)
            .where(FinanceObligation.id == attempt.obligation_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        assert obligation is not None
        max_ord = await self._session.scalar(
            select(func.coalesce(func.max(FinanceTransferObservation.observation_ordinal), 0)).where(
                FinanceTransferObservation.attempt_id == attempt.id
            )
        )
        now = _now()
        obs_body = {
            "source_kind": source_kind,
            "normalized_status": normalized_status,
            "provider_transfer_code": provider_transfer_code,
            "provider_transfer_id": provider_transfer_id,
            "failure_reason_code": failure_reason_code,
        }
        self._session.add(
            FinanceTransferObservation(
                id=new_record_id(),
                obligation_id=obligation.id,
                attempt_id=attempt.id,
                observation_ordinal=int(max_ord or 0) + 1,
                kind=source_kind,
                provider_status=normalized_status,
                observation_body=obs_body,
                observation_digest=canonical_json_hash(obs_body),
                observed_at=now,
            )
        )

        # Check if a fulfilled report already exists for this obligation
        existing_fulfilled = await self._session.scalar(
            select(FinanceFulfillmentEvent).where(
                FinanceFulfillmentEvent.obligation_id == obligation.id,
                FinanceFulfillmentEvent.event_kind == "fulfillment_report",
                FinanceFulfillmentEvent.reported_status == "fulfilled",
            )
        )

        emitted_event: FinanceFulfillmentEvent | None = None
        if normalized_status == "otp":
            if attempt.status not in ("succeeded", "failed", "reversed", "canceled_before_dispatch"):
                attempt.status = "otp_required"
                obligation.operational_status = "otp_required"
        elif normalized_status in ("pending", "unknown"):
            if attempt.status not in ("succeeded", "failed", "reversed", "canceled_before_dispatch"):
                attempt.status = "pending_provider"
                obligation.operational_status = "pending_provider"
        elif normalized_status == "success":
            if existing_fulfilled is None and attempt.status != "reversed":
                attempt.status = "succeeded"
                obligation.operational_status = "fulfilled"
                plan = await self._session.get(FinanceSettlementPlan, attempt.plan_id)
                if plan is not None:
                    plan.status = "fulfilled"
                    plan.updated_at = now
                event_id = new_record_id()
                body = {
                    "contract_version": 1,
                    "external_event_id": str(event_id),
                    "source_instance_id": str(obligation.source_instance_id),
                    "fulfillment_root_id": str(obligation.fulfillment_root_id),
                    "award_id": str(obligation.award_id),
                    "adapter_binding_id": str(obligation.canonical_binding_id),
                    "reported_status": "fulfilled",
                    "fulfilled_instrument_type": obligation.instrument,
                    "fulfilled_unit_code": obligation.unit_code,
                    "fulfilled_quantity": str(obligation.envelope_body["quantity"]),
                    "occurred_at": now.isoformat(timespec="microseconds").replace("+00:00", "Z"),
                }
                emitted_event = FinanceFulfillmentEvent(
                    id=event_id,
                    obligation_id=obligation.id,
                    event_kind="fulfillment_report",
                    reported_status="fulfilled",
                    exception_kind=None,
                    prerequisite_event_id=None,
                    event_body=body,
                    event_digest=canonical_json_hash(body),
                    created_at=now,
                )
                self._session.add(emitted_event)
        elif normalized_status == "failed":
            if existing_fulfilled is not None:
                # Contradictory terminal observation after persisted success -> linked exception (§13.7)
                attempt.status = "conflict"
                obligation.operational_status = "exception"
                existing_exc = await self._session.scalar(
                    select(FinanceFulfillmentEvent.id).where(
                        FinanceFulfillmentEvent.obligation_id == obligation.id,
                        FinanceFulfillmentEvent.event_kind == "fulfillment_exception",
                        FinanceFulfillmentEvent.exception_kind == "provider_status_conflict",
                    )
                )
                if existing_exc is None:
                    exc_id = new_record_id()
                    body = {
                        "contract_version": 1,
                        "exception_event_id": str(exc_id),
                        "original_fulfillment_event_id": str(existing_fulfilled.id),
                        "kind": "provider_status_conflict",
                        "occurred_at": now.isoformat(timespec="microseconds").replace("+00:00", "Z"),
                    }
                    emitted_event = FinanceFulfillmentEvent(
                        id=exc_id,
                        obligation_id=obligation.id,
                        event_kind="fulfillment_exception",
                        reported_status=None,
                        exception_kind="provider_status_conflict",
                        prerequisite_event_id=existing_fulfilled.id,
                        event_body=body,
                        event_digest=canonical_json_hash(body),
                        created_at=now,
                    )
                    self._session.add(emitted_event)
            elif attempt.status not in ("failed", "reversed", "canceled_before_dispatch"):
                attempt.status = "failed"
                obligation.operational_status = "failed"
                event_id = new_record_id()
                body = {
                    "contract_version": 1,
                    "external_event_id": str(event_id),
                    "source_instance_id": str(obligation.source_instance_id),
                    "fulfillment_root_id": str(obligation.fulfillment_root_id),
                    "award_id": str(obligation.award_id),
                    "adapter_binding_id": str(obligation.canonical_binding_id),
                    "reported_status": "failed",
                    "failure_reason_code": failure_reason_code or "UNKNOWN_PROVIDER_FAILURE",
                    "occurred_at": now.isoformat(timespec="microseconds").replace("+00:00", "Z"),
                }
                emitted_event = FinanceFulfillmentEvent(
                    id=event_id,
                    obligation_id=obligation.id,
                    event_kind="fulfillment_report",
                    reported_status="failed",
                    exception_kind=None,
                    prerequisite_event_id=None,
                    event_body=body,
                    event_digest=canonical_json_hash(body),
                    created_at=now,
                )
                self._session.add(emitted_event)
        elif normalized_status == "reversed":
            attempt.status = "reversed"
            obligation.operational_status = "exception"
            if existing_fulfilled is not None:
                # Never suppress/rewrite persisted fulfilled report; emit linked exception once (§13.7)
                existing_rev_exc = await self._session.scalar(
                    select(FinanceFulfillmentEvent.id).where(
                        FinanceFulfillmentEvent.obligation_id == obligation.id,
                        FinanceFulfillmentEvent.event_kind == "fulfillment_exception",
                        FinanceFulfillmentEvent.exception_kind == "provider_reversal",
                    )
                )
                if existing_rev_exc is None:
                    exc_id = new_record_id()
                    body = {
                        "contract_version": 1,
                        "exception_event_id": str(exc_id),
                        "original_fulfillment_event_id": str(existing_fulfilled.id),
                        "kind": "provider_reversal",
                        "occurred_at": now.isoformat(timespec="microseconds").replace("+00:00", "Z"),
                    }
                    emitted_event = FinanceFulfillmentEvent(
                        id=exc_id,
                        obligation_id=obligation.id,
                        event_kind="fulfillment_exception",
                        reported_status=None,
                        exception_kind="provider_reversal",
                        prerequisite_event_id=existing_fulfilled.id,
                        event_body=body,
                        event_digest=canonical_json_hash(body),
                        created_at=now,
                    )
                    self._session.add(emitted_event)

        attempt.updated_at = now
        obligation.updated_at = now
        await self._session.flush()
        return attempt, emitted_event

    async def admit_provider_webhook_event(
        self,
        *,
        provider_event_key: str,
        event_type: str,
        reference: str | None,
        normalized_body: dict[str, Any],
    ) -> tuple[FinanceProviderEventInbox, FinanceTransferAttempt | None, bool]:
        """Deduplicate and persist private normalized webhook event (zero raw body/sig) (§13.3)."""
        existing = await self._session.scalar(
            select(FinanceProviderEventInbox)
            .where(
                FinanceProviderEventInbox.provider_account_key == self._provider_account_key,
                FinanceProviderEventInbox.provider_event_key == provider_event_key,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        matched_attempt: FinanceTransferAttempt | None = None
        if reference is not None:
            matched_attempt = await self._session.scalar(
                select(FinanceTransferAttempt).where(
                    FinanceTransferAttempt.provider_account_key == self._provider_account_key,
                    FinanceTransferAttempt.provider_reference == reference,
                )
            )
        if existing is not None:
            return existing, matched_attempt, False

        stored_body = {
            **dict(normalized_body),
            "match_status": "matched" if matched_attempt is not None else "unmatched_reference",
        }
        row = FinanceProviderEventInbox(
            id=new_record_id(),
            provider_key="paystack",
            provider_account_key=self._provider_account_key,
            provider_event_key=provider_event_key,
            event_type=event_type,
            provider_reference=reference,
            normalized_body=stored_body,
            normalized_digest=canonical_json_hash(stored_body),
            processing_status="received",
        )
        try:
            async with self._session.begin_nested():
                self._session.add(row)
                await self._session.flush()
        except IntegrityError:
            raced = await self._session.scalar(
                select(FinanceProviderEventInbox)
                .where(
                    FinanceProviderEventInbox.provider_account_key == self._provider_account_key,
                    FinanceProviderEventInbox.provider_event_key == provider_event_key,
                )
                .with_for_update()
                .execution_options(populate_existing=True)
            )
            if raced is None:
                raise
            return raced, matched_attempt, False
        return row, matched_attempt, True
