"""Finance non-authoritative equivalent quote & capability read service (§15.1)."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.finance.conversion import (
    FinanceConversionError,
    compute_money_ngn_payout,
    compute_points_to_ngn_payout,
)
from app.modules.finance.models import (
    FinanceProjectExecution,
    FinanceRuleVersion,
    FinanceSourceBinding,
    FinanceSourceInstance,
)
from app.modules.finance.schemas import FinanceEquivalentQuoteResponse


class FinanceQuoteService:
    """Read-only Finance quote and capability service; never invents default rates."""

    def __init__(
        self,
        session: AsyncSession,
        *,
        min_transfer_kobo: int,
        max_transfer_kobo: int,
    ) -> None:
        """Handle init for Finance."""
        self._session = session
        self._min_kobo = min_transfer_kobo
        self._max_kobo = max_transfer_kobo

    async def quote_equivalent(
        self,
        *,
        source_instance_id: UUID,
        project_id: UUID,
        instrument_type: str,
        unit_code: str,
        quantity: str,
    ) -> FinanceEquivalentQuoteResponse:
        """Compute exact NGN equivalent using the current published Finance rule (§15.1)."""
        rule = await self._session.scalar(
            select(FinanceRuleVersion).where(
                FinanceRuleVersion.source_instance_id == source_instance_id,
                FinanceRuleVersion.project_id == project_id,
                FinanceRuleVersion.instrument == instrument_type,
                FinanceRuleVersion.unit_code == unit_code,
                FinanceRuleVersion.status == "published",
            )
        )
        if rule is None:
            return FinanceEquivalentQuoteResponse(
                available=False,
                instrument_type=instrument_type,
                unit_code=unit_code,
                quantity=quantity,
            )
        try:
            if instrument_type == "money":
                conv = compute_money_ngn_payout(
                    quantity, min_kobo=self._min_kobo, max_kobo=self._max_kobo
                )
                return FinanceEquivalentQuoteResponse(
                    available=True,
                    instrument_type=instrument_type,
                    unit_code=unit_code,
                    quantity=quantity,
                    ngn_per_point=None,
                    exact_ngn_product=conv.exact_ngn_product,
                    payout_ngn=conv.payout_ngn,
                    payout_kobo=conv.payout_kobo,
                    rule_version_id=rule.id,
                )
            rate = rule.rule_body.get("ngn_per_point")
            if rate is None:
                return FinanceEquivalentQuoteResponse(
                    available=False,
                    instrument_type=instrument_type,
                    unit_code=unit_code,
                    quantity=quantity,
                    rule_version_id=rule.id,
                )
            conv = compute_points_to_ngn_payout(
                quantity, str(rate), min_kobo=self._min_kobo, max_kobo=self._max_kobo
            )
            return FinanceEquivalentQuoteResponse(
                available=True,
                instrument_type=instrument_type,
                unit_code=unit_code,
                quantity=quantity,
                ngn_per_point=str(rate),
                exact_ngn_product=conv.exact_ngn_product,
                payout_ngn=conv.payout_ngn,
                payout_kobo=conv.payout_kobo,
                rule_version_id=rule.id,
            )
        except FinanceConversionError:
            return FinanceEquivalentQuoteResponse(
                available=False,
                instrument_type=instrument_type,
                unit_code=unit_code,
                quantity=quantity,
                rule_version_id=rule.id,
            )

    async def read_capabilities(
        self,
        *,
        source_instance_id: UUID,
        project_id: UUID,
    ) -> dict[str, object]:
        """Return non-secret Finance execution readiness for one source/project."""
        source = await self._session.scalar(
            select(FinanceSourceInstance).where(
                FinanceSourceInstance.source_instance_id == source_instance_id
            )
        )
        proj_exec = await self._session.scalar(
            select(FinanceProjectExecution).where(
                FinanceProjectExecution.source_instance_id == source_instance_id,
                FinanceProjectExecution.project_id == project_id,
            )
        )
        bindings = list(
            (
                await self._session.scalars(
                    select(FinanceSourceBinding).where(
                        FinanceSourceBinding.source_instance_id == source_instance_id,
                        FinanceSourceBinding.project_id == project_id,
                    )
                )
            ).all()
        )
        rules = list(
            (
                await self._session.scalars(
                    select(FinanceRuleVersion).where(
                        FinanceRuleVersion.source_instance_id == source_instance_id,
                        FinanceRuleVersion.project_id == project_id,
                        FinanceRuleVersion.status == "published",
                    )
                )
            ).all()
        )
        return {
            "source_registered": source is not None,
            "source_enabled": bool(source and source.enabled),
            "project_execution_enabled": bool(proj_exec and proj_exec.enabled),
            "enabled_bindings": [
                {
                    "canonical_binding_id": str(b.canonical_binding_id),
                    "instrument": b.instrument,
                    "unit_code": b.unit_code,
                    "route_key": b.route_key,
                }
                for b in bindings
                if b.enabled
            ],
            "published_rules": [
                {
                    "rule_id": str(r.id),
                    "instrument": r.instrument,
                    "unit_code": r.unit_code,
                    "points_credit_enabled": bool(r.rule_body.get("points_credit_enabled")),
                    "has_ngn_rate": r.rule_body.get("ngn_per_point") is not None,
                }
                for r in rules
            ],
        }
