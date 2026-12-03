"""SQLAlchemy implementation of FulfillmentSourceCurrentnessPort (§8.5)."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.compensation.api.currentness import (
    CanonicalBindingFacts,
    FulfillmentSourceCurrentnessError,
    FulfillmentSourceCurrentnessFacts,
)
from app.modules.compensation.fulfillment.models import (
    CompensationFulfillmentException,
    CompensationFulfillmentReceipt,
    CompensationFulfillmentRoot,
)
from app.modules.compensation.models import ProjectCompensationAdapterBinding


def _binding_facts(row: ProjectCompensationAdapterBinding) -> CanonicalBindingFacts:
    return CanonicalBindingFacts(
        binding_id=row.id,
        project_id=UUID(str(row.project_id)),
        instrument_type=row.instrument_type,
        route_key=row.route_key,
        adapter_actor_id=UUID(str(row.adapter_actor_id)),
        status=row.status,
        binding_lifecycle_version=row.binding_lifecycle_version,
    )


class SqlAlchemyFulfillmentSourceCurrentnessPort:
    """Lock canonical compensation binding/root rows under caller's active transaction."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def lock_binding(self, binding_id: UUID) -> CanonicalBindingFacts:
        row = await self._session.scalar(
            select(ProjectCompensationAdapterBinding)
            .where(ProjectCompensationAdapterBinding.id == binding_id)
            .with_for_update(read=True)
            .execution_options(populate_existing=True)
        )
        if row is None:
            raise FulfillmentSourceCurrentnessError("binding_not_found")
        return _binding_facts(row)

    async def _lock_root_and_facts(
        self,
        *,
        source_instance_id: UUID,
        award_id: UUID,
    ) -> FulfillmentSourceCurrentnessFacts:
        root = await self._session.scalar(
            select(CompensationFulfillmentRoot)
            .where(CompensationFulfillmentRoot.award_id == award_id)
            .with_for_update(read=True)
            .execution_options(populate_existing=True)
        )
        if root is None:
            raise FulfillmentSourceCurrentnessError("root_not_found")
        if root.source_instance_id != source_instance_id:
            raise FulfillmentSourceCurrentnessError("source_mismatch")
        binding = await self.lock_binding(root.adapter_binding_id)
        fulfilled = await self._session.scalar(
            select(CompensationFulfillmentReceipt)
            .where(
                CompensationFulfillmentReceipt.fulfillment_root_id == root.id,
                CompensationFulfillmentReceipt.reported_status == "fulfilled",
            )
            .execution_options(populate_existing=True)
        )
        latest_exception = await self._session.scalar(
            select(CompensationFulfillmentException)
            .where(CompensationFulfillmentException.fulfillment_root_id == root.id)
            .order_by(CompensationFulfillmentException.evidence_ordinal.desc())
            .limit(1)
            .execution_options(populate_existing=True)
        )
        return FulfillmentSourceCurrentnessFacts(
            source_instance_id=root.source_instance_id,
            fulfillment_root_id=root.id,
            award_id=root.award_id,
            project_id=UUID(str(root.project_id)),
            admission_generation=root.admission_generation,
            root_ordinal=root.ordinal,
            source_award_digest=root.source_award_digest,
            obligation_digest=root.obligation_digest,
            obligation_body=dict(root.obligation_body),
            binding=binding,
            has_fulfilled_receipt=fulfilled is not None,
            fulfilled_external_event_id=fulfilled.external_event_id if fulfilled else None,
            has_fulfillment_exception=latest_exception is not None,
            latest_exception_event_id=(
                latest_exception.exception_event_id if latest_exception else None
            ),
        )

    async def lock_source_for_admission(
        self,
        *,
        source_instance_id: UUID,
        award_id: UUID,
        current_generation: int,
        draining_cutoff_generation: int | None = None,
        draining_cutoff_ordinal: int | None = None,
    ) -> FulfillmentSourceCurrentnessFacts:
        facts = await self._lock_root_and_facts(
            source_instance_id=source_instance_id,
            award_id=award_id,
        )
        if facts.binding.status != "active":
            raise FulfillmentSourceCurrentnessError("binding_suspended")
        live_match = facts.admission_generation == current_generation
        draining_match = (
            draining_cutoff_generation is not None
            and draining_cutoff_ordinal is not None
            and facts.admission_generation == draining_cutoff_generation
            and facts.root_ordinal <= draining_cutoff_ordinal
        )
        if not (live_match or draining_match):
            raise FulfillmentSourceCurrentnessError("root_ineligible")
        return facts

    async def lock_source_for_effect(
        self,
        *,
        source_instance_id: UUID,
        award_id: UUID,
        expected_binding_id: UUID,
        expected_source_award_digest: str,
        expected_obligation_digest: str,
    ) -> FulfillmentSourceCurrentnessFacts:
        facts = await self._lock_root_and_facts(
            source_instance_id=source_instance_id,
            award_id=award_id,
        )
        if (
            facts.binding.binding_id != expected_binding_id
            or facts.source_award_digest != expected_source_award_digest
            or facts.obligation_digest != expected_obligation_digest
        ):
            raise FulfillmentSourceCurrentnessError("source_mismatch")
        if facts.binding.status != "active":
            raise FulfillmentSourceCurrentnessError("binding_suspended")
        if facts.has_fulfilled_receipt:
            raise FulfillmentSourceCurrentnessError("already_fulfilled")
        if facts.has_fulfillment_exception:
            raise FulfillmentSourceCurrentnessError("exception_present")
        return facts

    async def lock_source_for_observation(
        self,
        *,
        source_instance_id: UUID,
        award_id: UUID,
    ) -> FulfillmentSourceCurrentnessFacts:
        return await self._lock_root_and_facts(
            source_instance_id=source_instance_id,
            award_id=award_id,
        )
