"""Contributor self-service NGN bank account routes (/api/v1/finance/me/*)."""

from __future__ import annotations

from dataclasses import asdict
import time
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.finance import (
    FinanceCallerPrincipal,
    finance_http_error,
    get_finance_encryption_key,
    get_finance_payout_adapter,
    get_finance_source_instance_id,
    get_optional_finance_email_adapter,
    require_human_contributor,
)
from app.core.api_controls import ApiErrorResponse
from app.db.session import get_db_session, get_session_factory
from app.interfaces.finance_payout import FinancePayoutAdapter
from app.interfaces.submission_feedback_email import SubmissionFeedbackEmailAdapter
from app.modules.finance.contributor_bank_service import (
    add_contributor_bank_account,
    list_contributor_bank_accounts,
    list_supported_banks,
    notify_contributor_bank_account_change,
    revoke_contributor_bank_account,
    set_default_contributor_bank_account,
)
from app.modules.finance.errors import FinanceError
from app.modules.finance.payout_batch_service import get_contributor_earnings_summary
from app.modules.finance.schemas import (
    BankDirectoryItemResponse,
    BankDirectoryResponse,
    ContributorBankAccountAddRequest,
    ContributorBankAccountListResponse,
    ContributorBankAccountResponse,
    ContributorEarningsSummaryResponse,
)

router = APIRouter(
    prefix="/finance/me",
    tags=["finance-contributor"],
    responses={code: {"model": ApiErrorResponse} for code in (401, 403, 404, 409, 422, 503)},
)


@router.get("/earnings", response_model=ContributorEarningsSummaryResponse)
async def get_my_earnings_summary(
    actor: Annotated[FinanceCallerPrincipal, Depends(require_human_contributor)],
    source_instance_id: Annotated[UUID, Depends(get_finance_source_instance_id)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> ContributorEarningsSummaryResponse:
    """Return the authenticated contributor's accrued pending, in-flight, and paid NGN earnings."""
    summary = await get_contributor_earnings_summary(
        session,
        source_instance_id=source_instance_id,
        contributor_id=actor.actor_id,
    )
    return ContributorEarningsSummaryResponse(**asdict(summary))


_BANK_DIRECTORY_CACHE_TTL_SECONDS = 600.0


@router.get("/banks", response_model=BankDirectoryResponse)
async def get_supported_banks(
    request: Request,
    _actor: Annotated[FinanceCallerPrincipal, Depends(require_human_contributor)],
    payout_adapter: Annotated[FinancePayoutAdapter, Depends(get_finance_payout_adapter)],
) -> BankDirectoryResponse:
    """List active supported NGN banks from the payout provider directory (10-min app cache)."""
    now = time.monotonic()
    cached = getattr(request.app.state, "_finance_bank_directory_cache", None)
    if cached is not None:
        expires_at, cached_items = cached
        if now < expires_at:
            return BankDirectoryResponse(items=cached_items)
    try:
        banks = await list_supported_banks(payout_adapter)
    except FinanceError as exc:
        raise finance_http_error(exc) from None
    items = [
        BankDirectoryItemResponse(
            bank_code=b.bank_code, bank_name=b.bank_name, currency=b.currency
        )
        for b in banks
    ]
    if items:
        request.app.state._finance_bank_directory_cache = (
            now + _BANK_DIRECTORY_CACHE_TTL_SECONDS,
            items,
        )
    return BankDirectoryResponse(items=items)


@router.get("/bank-accounts", response_model=ContributorBankAccountListResponse)
async def get_my_bank_accounts(
    actor: Annotated[FinanceCallerPrincipal, Depends(require_human_contributor)],
    source_instance_id: Annotated[UUID, Depends(get_finance_source_instance_id)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> ContributorBankAccountListResponse:
    """List the authenticated contributor's active masked NGN bank accounts (default first)."""
    views = await list_contributor_bank_accounts(
        session,
        source_instance_id=source_instance_id,
        contributor_id=actor.actor_id,
    )
    return ContributorBankAccountListResponse(
        items=[ContributorBankAccountResponse(**asdict(v)) for v in views]
    )


@router.post("/bank-accounts", response_model=ContributorBankAccountResponse, status_code=201)
async def add_my_bank_account(
    body: ContributorBankAccountAddRequest,
    request: Request,
    actor: Annotated[FinanceCallerPrincipal, Depends(require_human_contributor)],
    source_instance_id: Annotated[UUID, Depends(get_finance_source_instance_id)],
    enc: Annotated[tuple[str, bytes], Depends(get_finance_encryption_key)],
    payout_adapter: Annotated[FinancePayoutAdapter, Depends(get_finance_payout_adapter)],
    email_adapter: Annotated[
        SubmissionFeedbackEmailAdapter | None, Depends(get_optional_finance_email_adapter)
    ],
) -> ContributorBankAccountResponse:
    """Verify NUBAN via Paystack, encrypt recipient, and save as contributor payout account."""
    key_id, key_bytes = enc
    session_factory = getattr(request.app.state, "session_factory", None) or get_session_factory()
    try:
        view = await add_contributor_bank_account(
            session_factory,
            source_instance_id=source_instance_id,
            contributor_id=actor.actor_id,
            expected_holder_name=actor.display_name,
            bank_code=body.bank_code,
            account_number=body.account_number,
            set_as_default=body.set_as_default,
            encryption_key=key_bytes,
            encryption_key_id=key_id,
            payout_adapter=payout_adapter,
        )
    except FinanceError as exc:
        raise finance_http_error(exc) from None
    await notify_contributor_bank_account_change(
        email_adapter=email_adapter,
        recipient_email=actor.email,
        action="added",
        view=view,
    )
    return ContributorBankAccountResponse(**asdict(view))


@router.post(
    "/bank-accounts/{bank_account_id}/default",
    response_model=ContributorBankAccountResponse,
)
async def set_my_default_bank_account(
    bank_account_id: UUID,
    actor: Annotated[FinanceCallerPrincipal, Depends(require_human_contributor)],
    source_instance_id: Annotated[UUID, Depends(get_finance_source_instance_id)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    email_adapter: Annotated[
        SubmissionFeedbackEmailAdapter | None, Depends(get_optional_finance_email_adapter)
    ],
) -> ContributorBankAccountResponse:
    """Atomically set one of the contributor's active bank accounts as their sole default."""
    try:
        async with session.begin():
            view = await set_default_contributor_bank_account(
                session,
                source_instance_id=source_instance_id,
                contributor_id=actor.actor_id,
                bank_account_id=bank_account_id,
            )
    except FinanceError as exc:
        raise finance_http_error(exc) from None
    await notify_contributor_bank_account_change(
        email_adapter=email_adapter,
        recipient_email=actor.email,
        action="default_changed",
        view=view,
    )
    return ContributorBankAccountResponse(**asdict(view))


@router.delete(
    "/bank-accounts/{bank_account_id}",
    response_model=ContributorBankAccountResponse,
)
async def revoke_my_bank_account(
    bank_account_id: UUID,
    actor: Annotated[FinanceCallerPrincipal, Depends(require_human_contributor)],
    source_instance_id: Annotated[UUID, Depends(get_finance_source_instance_id)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    email_adapter: Annotated[
        SubmissionFeedbackEmailAdapter | None, Depends(get_optional_finance_email_adapter)
    ],
) -> ContributorBankAccountResponse:
    """Soft-revoke one of the contributor's bank accounts without erasing historical audit."""
    try:
        async with session.begin():
            view = await revoke_contributor_bank_account(
                session,
                source_instance_id=source_instance_id,
                contributor_id=actor.actor_id,
                bank_account_id=bank_account_id,
            )
    except FinanceError as exc:
        raise finance_http_error(exc) from None
    await notify_contributor_bank_account_change(
        email_adapter=email_adapter,
        recipient_email=actor.email,
        action="revoked",
        view=view,
    )
    return ContributorBankAccountResponse(**asdict(view))
