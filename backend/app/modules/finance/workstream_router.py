"""Workstream -> Finance service routes (/api/v1/finance/workstream/*, §9, §15)."""

from __future__ import annotations

from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.finance import (
    FinanceCallerPrincipal,
    finance_http_error,
    get_finance_settings,
    get_finance_source_instance_id,
    require_compensation_executor,
)
from app.core.api_controls import ApiErrorResponse, StructuredHTTPException
from app.core.config import Settings
from app.db.session import get_db_session
from app.modules.finance.errors import FinanceError
from app.modules.finance.execution_service import FinanceExecutionService
from app.modules.finance.models import FinanceObligation
from app.modules.finance.quote_service import FinanceQuoteService
from app.modules.finance.schemas import (
    FinanceEquivalentQuoteRequest,
    FinanceEquivalentQuoteResponse,
    FinanceObligationAdmissionResponse,
)

router = APIRouter(
    prefix="/finance/workstream",
    tags=["finance-workstream"],
    responses={code: {"model": ApiErrorResponse} for code in (401, 403, 404, 409, 422, 503)},
)


@router.put(
    "/source-instances/{source_instance_id}/obligations/{award_id}",
    response_model=FinanceObligationAdmissionResponse,
    status_code=201,
    responses={200: {"model": FinanceObligationAdmissionResponse}},
)
async def admit_workstream_obligation(
    source_instance_id: UUID,
    award_id: UUID,
    envelope: dict[str, Any],
    response: Response,
    _actor: Annotated[FinanceCallerPrincipal, Depends(require_compensation_executor)],
    configured_source_id: Annotated[UUID, Depends(get_finance_source_instance_id)],
    settings: Annotated[Settings, Depends(get_finance_settings)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> FinanceObligationAdmissionResponse:
    """Admit or replay an immutable Workstream obligation envelope (§9.1)."""
    if source_instance_id != configured_source_id or str(award_id) != str(envelope.get("award_id")):
        raise StructuredHTTPException(
            status_code=409,
            detail="Obligation path does not match envelope identity.",
            error_code="obligation_identity_mismatch",
            error_message="Obligation path does not match envelope identity.",
        )
    try:
        async with session.begin():
            exe = FinanceExecutionService(
                session,
                min_transfer_kobo=settings.finance_paystack_min_transfer_kobo,
                max_transfer_kobo=settings.finance_paystack_max_transfer_kobo,
                provider_account_key=f"paystack:{settings.finance_paystack_expected_domain}",
            )
            ob, created = await exe.admit_obligation(
                source_instance_id=source_instance_id,
                envelope=envelope,
            )
    except FinanceError as exc:
        raise finance_http_error(exc) from None
    response.status_code = 201 if created else 200
    return FinanceObligationAdmissionResponse(
        obligation_id=ob.id,
        source_instance_id=ob.source_instance_id,
        award_id=ob.award_id,
        fulfillment_root_id=ob.fulfillment_root_id,
        operational_status=ob.operational_status,
        admitted=created,
    )


@router.get(
    "/source-instances/{source_instance_id}/obligations/{award_id}",
    response_model=FinanceObligationAdmissionResponse,
)
async def read_workstream_obligation_status(
    source_instance_id: UUID,
    award_id: UUID,
    _actor: Annotated[FinanceCallerPrincipal, Depends(require_compensation_executor)],
    configured_source_id: Annotated[UUID, Depends(get_finance_source_instance_id)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> FinanceObligationAdmissionResponse:
    """Read admitted Finance obligation status for reconciliation (§9.2)."""
    if source_instance_id != configured_source_id:
        raise StructuredHTTPException(
            status_code=404,
            detail="Obligation not found.",
            error_code="obligation_not_found",
            error_message="Obligation not found.",
        )
    ob = await session.scalar(
        select(FinanceObligation).where(
            FinanceObligation.source_instance_id == source_instance_id,
            FinanceObligation.award_id == award_id,
        )
    )
    if ob is None:
        raise StructuredHTTPException(
            status_code=404,
            detail="Obligation not found.",
            error_code="obligation_not_found",
            error_message="Obligation not found.",
        )
    return FinanceObligationAdmissionResponse(
        obligation_id=ob.id,
        source_instance_id=ob.source_instance_id,
        award_id=ob.award_id,
        fulfillment_root_id=ob.fulfillment_root_id,
        operational_status=ob.operational_status,
        admitted=False,
    )


@router.post("/quotes/equivalent", response_model=FinanceEquivalentQuoteResponse)
async def quote_equivalent_value(
    body: FinanceEquivalentQuoteRequest,
    _actor: Annotated[FinanceCallerPrincipal, Depends(require_compensation_executor)],
    configured_source_id: Annotated[UUID, Depends(get_finance_source_instance_id)],
    settings: Annotated[Settings, Depends(get_finance_settings)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> FinanceEquivalentQuoteResponse:
    """Return non-authoritative NGN equivalent using the current published Finance rule (§15.1)."""
    if body.source_instance_id != configured_source_id:
        return FinanceEquivalentQuoteResponse(
            available=False,
            instrument_type=body.instrument_type,
            unit_code=body.unit_code,
            quantity=body.quantity,
        )
    quotes = FinanceQuoteService(
        session,
        min_transfer_kobo=settings.finance_paystack_min_transfer_kobo,
        max_transfer_kobo=settings.finance_paystack_max_transfer_kobo,
    )
    return await quotes.quote_equivalent(
        source_instance_id=body.source_instance_id,
        project_id=body.project_id,
        instrument_type=body.instrument_type,
        unit_code=body.unit_code,
        quantity=body.quantity,
    )


@router.get("/capabilities")
async def read_finance_capabilities(
    project_id: UUID,
    _actor: Annotated[FinanceCallerPrincipal, Depends(require_compensation_executor)],
    configured_source_id: Annotated[UUID, Depends(get_finance_source_instance_id)],
    settings: Annotated[Settings, Depends(get_finance_settings)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, object]:
    """Return non-secret Finance execution readiness for one project (§9.3)."""
    quotes = FinanceQuoteService(
        session,
        min_transfer_kobo=settings.finance_paystack_min_transfer_kobo,
        max_transfer_kobo=settings.finance_paystack_max_transfer_kobo,
    )
    return await quotes.read_capabilities(
        source_instance_id=configured_source_id,
        project_id=project_id,
    )
