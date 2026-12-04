"""Weekly payout cadence window math, batch preview/release, and contributor earnings summary.

Extends existing FinanceExecutionService.authorize_bank_transfer rather than introducing
a parallel transfer path: every released obligation commits the exact same authorization,
attempt, idempotency, and audit trail in one transaction.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.identifiers import new_record_id
from app.modules.finance.errors import (
    FinanceConflictError,
    FinanceNotFoundError,
    FinancePreconditionError,
)
from app.modules.finance.execution_service import FinanceExecutionService
from app.modules.finance.models import (
    FinanceArrangementVersion,
    FinanceObligation,
    FinancePayeeDestinationVersion,
    FinancePayeeProjectProfile,
    FinanceProjectExecution,
    FinanceSettlementPlan,
)


def _now() -> datetime:
    """Handle now for Finance."""
    return datetime.now(UTC)


def compute_weekly_payout_window(
    now: datetime,
    *,
    cutoff_weekday: int = 3,
    cutoff_hour_utc: int = 23,
    cutoff_minute_utc: int = 59,
) -> tuple[datetime, datetime]:
    """Return the active 7-day weekly payout cycle (window_start, window_end) containing `now`.

    Default cutoff_weekday=3 (Thursday) at 23:59 UTC means the work week runs
    Friday 00:00 UTC -> Thursday 23:59:59 UTC, paid on Thursday/Friday.
    """
    utc_now = now.astimezone(UTC)
    days_ahead = (cutoff_weekday - utc_now.weekday()) % 7
    candidate_end = utc_now.replace(
        hour=cutoff_hour_utc,
        minute=cutoff_minute_utc,
        second=59,
        microsecond=0,
    ) + timedelta(days=days_ahead)
    if candidate_end < utc_now:
        candidate_end += timedelta(days=7)
    window_start = candidate_end - timedelta(days=7) + timedelta(seconds=1)
    return window_start, candidate_end


@dataclass(frozen=True, slots=True)
class PayoutBatchPayeeGroup:
    """Finance Payout Batch Payee Group."""
    payee_id: UUID
    contributor_id: UUID | None
    masked_label: str | None
    obligation_count: int
    total_payout_kobo: int
    obligation_ids: tuple[UUID, ...]


@dataclass(frozen=True, slots=True)
class PayoutBatchPreview:
    """Finance Payout Batch Preview."""
    project_id: UUID
    payout_cadence: str
    window_start: datetime
    window_end: datetime
    cutoff_at: datetime
    total_obligations: int
    total_payees: int
    total_payout_kobo: int
    payees: tuple[PayoutBatchPayeeGroup, ...]


@dataclass(frozen=True, slots=True)
class PayoutBatchReleaseItem:
    """Finance Payout Batch Release Item."""
    obligation_id: UUID
    authorization_id: UUID
    attempt_id: UUID
    payout_kobo: int
    replay: bool


@dataclass(frozen=True, slots=True)
class PayoutBatchReleaseResult:
    """Finance Payout Batch Release Result."""
    project_id: UUID
    cutoff_at: datetime
    authorized_count: int
    replayed_count: int
    total_authorized_kobo: int
    items: tuple[PayoutBatchReleaseItem, ...]


@dataclass(frozen=True, slots=True)
class ContributorEarningsSummary:
    """Finance Contributor Earnings Summary."""
    accrued_pending_kobo: int
    in_flight_kobo: int
    paid_kobo: int
    pending_obligation_count: int
    in_flight_obligation_count: int
    paid_obligation_count: int
    next_payout_cutoff_at: datetime


async def _load_eligible_planned_bank_rows(
    session: AsyncSession,
    *,
    source_instance_id: UUID,
    project_id: UUID,
    cutoff_at: datetime,
    limit: int | None = None,
    for_update: bool = False,
) -> list[
    tuple[
        FinanceObligation,
        FinanceSettlementPlan,
        FinancePayeeDestinationVersion,
        FinancePayeeProjectProfile,
        FinanceArrangementVersion,
    ]
]:
    """Handle load eligible planned bank rows for Finance."""
    stmt = (
        select(
            FinanceObligation,
            FinanceSettlementPlan,
            FinancePayeeDestinationVersion,
            FinancePayeeProjectProfile,
            FinanceArrangementVersion,
        )
        .join(
            FinanceSettlementPlan,
            FinanceObligation.current_plan_id == FinanceSettlementPlan.id,
        )
        .join(
            FinancePayeeDestinationVersion,
            FinanceSettlementPlan.destination_version_id == FinancePayeeDestinationVersion.id,
        )
        .join(
            FinancePayeeProjectProfile,
            FinancePayeeDestinationVersion.payee_profile_id == FinancePayeeProjectProfile.id,
        )
        .join(
            FinanceArrangementVersion,
            FinanceSettlementPlan.arrangement_version_id == FinanceArrangementVersion.id,
        )
        .where(
            FinanceObligation.source_instance_id == source_instance_id,
            FinanceObligation.project_id == project_id,
            FinanceObligation.operational_status == "planned",
            FinanceObligation.admitted_at <= cutoff_at,
            FinanceSettlementPlan.status == "ready",
            FinanceSettlementPlan.payout_currency == "NGN",
            FinanceSettlementPlan.payout_minor_units.is_not(None),
        )
        .order_by(FinanceObligation.id.asc())
    )
    if limit is not None:
        stmt = stmt.limit(limit)
    if for_update:
        stmt = stmt.with_for_update(of=FinanceObligation)
    return list((await session.execute(stmt)).all())


async def preview_project_payout_batch(
    session: AsyncSession,
    *,
    source_instance_id: UUID,
    project_id: UUID,
    cutoff_at: datetime | None = None,
) -> PayoutBatchPreview:
    """Summarize all planned NGN bank obligations up to the weekly cutoff for Finance review."""
    execution = await session.scalar(
        select(FinanceProjectExecution).where(
            FinanceProjectExecution.source_instance_id == source_instance_id,
            FinanceProjectExecution.project_id == project_id,
        )
    )
    if execution is None:
        raise FinanceNotFoundError("PROJECT_EXECUTION_NOT_FOUND")

    window_start, window_end = compute_weekly_payout_window(
        _now(),
        cutoff_weekday=execution.payout_cutoff_weekday,
        cutoff_hour_utc=execution.payout_cutoff_hour_utc,
        cutoff_minute_utc=execution.payout_cutoff_minute_utc,
    )
    effective_cutoff = cutoff_at.astimezone(UTC) if cutoff_at is not None else window_end
    rows = await _load_eligible_planned_bank_rows(
        session,
        source_instance_id=source_instance_id,
        project_id=project_id,
        cutoff_at=effective_cutoff,
    )

    grouped: dict[
        UUID, list[tuple[FinanceObligation, FinanceSettlementPlan, FinancePayeeDestinationVersion]]
    ] = defaultdict(list)
    for ob, plan, dest, profile, _arr in rows:
        grouped[profile.payee_id].append((ob, plan, dest))

    summaries: list[PayoutBatchPayeeGroup] = []
    total_kobo = 0
    for payee_id in sorted(grouped.keys()):
        items = grouped[payee_id]
        payee_kobo = sum(int(plan.payout_minor_units or 0) for _, plan, _ in items)
        total_kobo += payee_kobo
        summaries.append(
            PayoutBatchPayeeGroup(
                payee_id=payee_id,
                contributor_id=items[0][0].contributor_id,
                masked_label=items[-1][2].masked_label,
                obligation_count=len(items),
                total_payout_kobo=payee_kobo,
                obligation_ids=tuple(ob.id for ob, _, _ in items),
            )
        )

    return PayoutBatchPreview(
        project_id=project_id,
        payout_cadence=execution.payout_cadence,
        window_start=window_start,
        window_end=window_end,
        cutoff_at=effective_cutoff,
        total_obligations=len(rows),
        total_payees=len(summaries),
        total_payout_kobo=total_kobo,
        payees=tuple(summaries),
    )


async def release_project_payout_batch(
    session: AsyncSession,
    *,
    source_instance_id: UUID,
    project_id: UUID,
    cutoff_at: datetime | None,
    max_total_kobo: int | None,
    verification_reference: str | None,
    prior_payment_checked: bool,
    prior_payment_result: str,
    authorizer_actor_id: UUID,
    authorizer_identity_link_id: UUID,
    authorizer_grant_id: UUID,
    min_transfer_kobo: int,
    max_transfer_kobo: int,
    provider_account_key: str,
) -> PayoutBatchReleaseResult:
    """Atomically authorize all eligible planned NGN bank obligations up to `cutoff_at`."""
    execution = await session.scalar(
        select(FinanceProjectExecution)
        .where(
            FinanceProjectExecution.source_instance_id == source_instance_id,
            FinanceProjectExecution.project_id == project_id,
        )
        .with_for_update()
    )
    if execution is None:
        raise FinanceNotFoundError("PROJECT_EXECUTION_NOT_FOUND")
    if not execution.enabled:
        raise FinancePreconditionError(
            "PROJECT_EXECUTION_DISABLED",
            "Enable project Finance execution before releasing a payout batch.",
        )

    _, window_end = compute_weekly_payout_window(
        _now(),
        cutoff_weekday=execution.payout_cutoff_weekday,
        cutoff_hour_utc=execution.payout_cutoff_hour_utc,
        cutoff_minute_utc=execution.payout_cutoff_minute_utc,
    )
    effective_cutoff = cutoff_at.astimezone(UTC) if cutoff_at is not None else window_end
    rows = await _load_eligible_planned_bank_rows(
        session,
        source_instance_id=source_instance_id,
        project_id=project_id,
        cutoff_at=effective_cutoff,
        limit=251,
        for_update=True,
    )
    if len(rows) > 250:
        raise FinanceConflictError(
            "BATCH_SIZE_EXCEEDS_LIMIT",
            "Payout batch exceeds the 250-obligation per-release safety limit; pass an earlier cutoff_at to release in smaller batches.",
        )

    batch_total_kobo = sum(int(plan.payout_minor_units or 0) for _, plan, _, _, _ in rows)
    if max_total_kobo is not None and batch_total_kobo > max_total_kobo:
        raise FinanceConflictError(
            "BATCH_TOTAL_EXCEEDS_CEILING",
            f"Batch total ({batch_total_kobo} kobo) exceeds max_total_kobo ceiling ({max_total_kobo} kobo).",
        )

    exe = FinanceExecutionService(
        session,
        min_transfer_kobo=min_transfer_kobo,
        max_transfer_kobo=max_transfer_kobo,
        provider_account_key=provider_account_key,
    )
    released: list[PayoutBatchReleaseItem] = []
    authorized_count = 0
    replayed_count = 0
    total_authorized_kobo = 0
    for ob, plan, _dest, _profile, arr in rows:
        res = await exe.authorize_bank_transfer(
            obligation_id=ob.id,
            expected_plan_hash=plan.plan_hash,
            expected_source_award_digest=ob.source_award_digest,
            agreement_reference=arr.agreement_ref or "",
            agreement_sha256=arr.agreement_sha256 or "",
            prior_payment_checked=prior_payment_checked,
            prior_payment_result=prior_payment_result,
            verification_reference=verification_reference,
            expected_previous_attempt_id=None,
            authorizer_actor_id=authorizer_actor_id,
            authorizer_identity_link_id=authorizer_identity_link_id,
            authorizer_grant_id=authorizer_grant_id,
            authorization_decision_id=new_record_id(),
            source_evidence_digest=ob.source_award_digest,
        )
        kobo = int(plan.payout_minor_units or 0)
        total_authorized_kobo += kobo
        if res.replay:
            replayed_count += 1
        else:
            authorized_count += 1
        released.append(
            PayoutBatchReleaseItem(
                obligation_id=res.obligation_id,
                authorization_id=res.authorization_id,
                attempt_id=res.attempt_id,
                payout_kobo=kobo,
                replay=res.replay,
            )
        )

    return PayoutBatchReleaseResult(
        project_id=project_id,
        cutoff_at=effective_cutoff,
        authorized_count=authorized_count,
        replayed_count=replayed_count,
        total_authorized_kobo=total_authorized_kobo,
        items=tuple(released),
    )


async def get_contributor_earnings_summary(
    session: AsyncSession,
    *,
    source_instance_id: UUID,
    contributor_id: UUID,
) -> ContributorEarningsSummary:
    """Compute a contributor's accrued pending, in-flight, and paid NGN earnings via SQL aggregation."""
    stmt = (
        select(
            FinanceObligation.operational_status,
            func.count().label("ob_count"),
            func.coalesce(func.sum(FinanceSettlementPlan.payout_minor_units), 0).label("total_minor_units"),
        )
        .join(
            FinanceSettlementPlan,
            FinanceObligation.current_plan_id == FinanceSettlementPlan.id,
        )
        .where(
            FinanceObligation.source_instance_id == source_instance_id,
            FinanceObligation.contributor_id == contributor_id,
            FinanceSettlementPlan.payout_currency == "NGN",
            FinanceSettlementPlan.payout_minor_units.is_not(None),
        )
        .group_by(FinanceObligation.operational_status)
    )
    rows = (await session.execute(stmt)).all()
    accrued_kobo = 0
    in_flight_kobo = 0
    paid_kobo = 0
    pending_count = 0
    in_flight_count = 0
    paid_count = 0
    for status, ob_count, total_minor_units in rows:
        amount = int(total_minor_units or 0)
        count = int(ob_count or 0)
        if status == "planned":
            accrued_kobo += amount
            pending_count += count
        elif status in {"authorized", "dispatching", "otp_required", "pending_provider"}:
            in_flight_kobo += amount
            in_flight_count += count
        elif status == "fulfilled":
            paid_kobo += amount
            paid_count += count

    _, next_cutoff = compute_weekly_payout_window(_now())
    return ContributorEarningsSummary(
        accrued_pending_kobo=accrued_kobo,
        in_flight_kobo=in_flight_kobo,
        paid_kobo=paid_kobo,
        pending_obligation_count=pending_count,
        in_flight_obligation_count=in_flight_count,
        paid_obligation_count=paid_count,
        next_payout_cutoff_at=next_cutoff,
    )
