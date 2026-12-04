"""Finance worker orchestrators for destination verification, transfer I/O, and callbacks (§13–14).

Every external HTTP call runs strictly OUTSIDE any open SQLAlchemy transaction:
1. Short transaction 1: lock & commit linearization marker (e.g., dispatch_started).
2. External HTTP call (Paystack or Workstream §10 callback).
3. Short transaction 2: persist normalized outcome / callback acknowledgement.
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.interfaces.finance_payout import (
    FinancePayoutAdapter,
    FinancePayoutAmbiguousError,
    FinancePayoutRejectedError,
    FinancePayoutUnavailableError,
)
from app.modules.finance.config_service import FinanceConfigService
from app.modules.finance.crypto import decrypt_destination_recipient
from app.modules.finance.execution_service import FinanceExecutionService
from app.modules.finance.models import (
    FinanceFulfillmentEvent,
    FinanceObligation,
    FinancePayeeDestinationVersion,
    FinancePayeeProjectProfile,
    FinanceTransferAttempt,
)


async def run_destination_verification(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    destination_id: UUID,
    encryption_key: bytes,
    payout_adapter: FinancePayoutAdapter,
) -> str:
    """Verify a pending Paystack recipient outside DB tx and persist normalized result (§11.3)."""
    async with session_factory() as session:
        dest = await session.get(FinancePayeeDestinationVersion, destination_id)
        if dest is None or dest.status != "pending_verification":
            return "noop"
        profile = await session.get(FinancePayeeProjectProfile, dest.payee_profile_id)
        if profile is None:
            return "noop"
        recipient_code = decrypt_destination_recipient(
            ciphertext=dest.encrypted_recipient_payload,
            source_instance_id=dest.source_instance_id,
            project_id=dest.project_id,
            payee_id=profile.payee_id,
            key=encryption_key,
        )

    # Provider I/O strictly outside any DB transaction
    try:
        fact = await payout_adapter.verify_recipient(recipient_code)
    except FinancePayoutUnavailableError:
        return "retry"
    except FinancePayoutRejectedError as exc:
        async with session_factory() as session:
            async with session.begin():
                await FinanceConfigService(session).record_destination_verification(
                    destination_id=destination_id,
                    succeeded=False,
                    failure_code=exc.code,
                )
        return "failed"

    ok = fact.active and fact.currency == "NGN"
    async with session_factory() as session:
        async with session.begin():
            await FinanceConfigService(session).record_destination_verification(
                destination_id=destination_id,
                succeeded=ok,
                recipient_code=recipient_code,
                provider_recipient_id=fact.provider_recipient_id,
                provider_integration_id=fact.provider_integration_id,
                failure_code=None if ok else "RECIPIENT_INACTIVE_OR_WRONG_CURRENCY",
            )
    return "verified" if ok else "failed"


async def run_transfer_initiation(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    attempt_id: UUID,
    encryption_key: bytes,
    payout_adapter: FinancePayoutAdapter,
    min_transfer_kobo: int,
    max_transfer_kobo: int,
    provider_account_key: str = "paystack:default",
) -> str:
    """Commit dispatch_started before Paystack I/O, then persist normalized outcome (§12.5, §13.2)."""
    # Transaction 1: commit linearization marker BEFORE network I/O
    async with session_factory() as session:
        async with session.begin():
            exe = FinanceExecutionService(
                session,
                min_transfer_kobo=min_transfer_kobo,
                max_transfer_kobo=max_transfer_kobo,
                provider_account_key=provider_account_key,
            )
            attempt = await exe.begin_transfer_dispatch(attempt_id=attempt_id)
            dest = await session.get(FinancePayeeDestinationVersion, attempt.destination_version_id)
            assert dest is not None
            profile = await session.get(FinancePayeeProjectProfile, dest.payee_profile_id)
            assert profile is not None
            recipient_code = decrypt_destination_recipient(
                ciphertext=dest.encrypted_recipient_payload,
                source_instance_id=dest.source_instance_id,
                project_id=dest.project_id,
                payee_id=profile.payee_id,
                key=encryption_key,
            )
            reference = attempt.provider_reference
            amount_kobo = attempt.amount_minor_units

    # Network I/O strictly outside DB transaction
    try:
        obs = await payout_adapter.initiate_transfer(
            reference=reference,
            recipient_code=recipient_code,
            amount_kobo=amount_kobo,
            currency="NGN",
        )
    except (FinancePayoutAmbiguousError, FinancePayoutUnavailableError):
        async with session_factory() as session:
            async with session.begin():
                exe = FinanceExecutionService(
                    session,
                    min_transfer_kobo=min_transfer_kobo,
                    max_transfer_kobo=max_transfer_kobo,
                    provider_account_key=provider_account_key,
                )
                await exe.record_transfer_outcome(
                    attempt_id=attempt_id,
                    normalized_status="unknown",
                    source_kind="provider_response",
                )
        return "outcome_unknown"
    except FinancePayoutRejectedError as exc:
        async with session_factory() as session:
            async with session.begin():
                exe = FinanceExecutionService(
                    session,
                    min_transfer_kobo=min_transfer_kobo,
                    max_transfer_kobo=max_transfer_kobo,
                    provider_account_key=provider_account_key,
                )
                await exe.record_transfer_outcome(
                    attempt_id=attempt_id,
                    normalized_status="failed",
                    failure_reason_code=exc.code,
                    source_kind="provider_response",
                )
        return "failed"

    # Transaction 2: persist normalized provider response
    async with session_factory() as session:
        async with session.begin():
            exe = FinanceExecutionService(
                session,
                min_transfer_kobo=min_transfer_kobo,
                max_transfer_kobo=max_transfer_kobo,
                provider_account_key=provider_account_key,
            )
            await exe.record_transfer_outcome(
                attempt_id=attempt_id,
                normalized_status=obs.normalized_status,
                provider_transfer_code=obs.provider_transfer_code,
                provider_transfer_id=obs.provider_transfer_id,
                failure_reason_code=obs.failure_reason_code,
                source_kind="provider_response",
            )
    return obs.normalized_status


async def run_transfer_verification(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    attempt_id: UUID,
    payout_adapter: FinancePayoutAdapter,
    min_transfer_kobo: int,
    max_transfer_kobo: int,
    provider_account_key: str = "paystack:default",
) -> str:
    """Verify an existing transfer attempt by persisted reference outside DB tx (§13.4–13.5)."""
    async with session_factory() as session:
        attempt = await session.get(FinanceTransferAttempt, attempt_id)
        if attempt is None:
            return "not_found"
        reference = attempt.provider_reference

    try:
        obs = await payout_adapter.verify_transfer(reference)
    except FinancePayoutUnavailableError:
        return "retry"
    if obs is None:
        return "not_found_yet"

    async with session_factory() as session:
        async with session.begin():
            exe = FinanceExecutionService(
                session,
                min_transfer_kobo=min_transfer_kobo,
                max_transfer_kobo=max_transfer_kobo,
                provider_account_key=provider_account_key,
            )
            await exe.record_transfer_outcome(
                attempt_id=attempt_id,
                normalized_status=obs.normalized_status,
                provider_transfer_code=obs.provider_transfer_code,
                provider_transfer_id=obs.provider_transfer_id,
                failure_reason_code=obs.failure_reason_code,
                source_kind="verification_poll",
            )
    return obs.normalized_status


async def run_fulfillment_callback_delivery(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    event_id: UUID,
    workstream_client,
) -> str:
    """Deliver one Finance fulfillment report or linked exception over HTTP outside DB tx (§14.2)."""
    async with session_factory() as session:
        event = await session.get(FinanceFulfillmentEvent, event_id)
        if event is None:
            return "not_found"
        if event.callback_acknowledged_at is not None:
            return "already_acknowledged"
        obligation = await session.get(FinanceObligation, event.obligation_id)
        assert obligation is not None
        if event.event_kind == "fulfillment_exception" and event.prerequisite_event_id is not None:
            prereq = await session.get(FinanceFulfillmentEvent, event.prerequisite_event_id)
            if prereq is None or prereq.callback_acknowledged_at is None:
                return "waiting_prerequisite"
        award_id = obligation.award_id
        event_kind = event.event_kind
        event_body = dict(event.event_body)

    # HTTP callback strictly outside DB transaction
    if event_kind == "fulfillment_report":
        ack = await workstream_client.submit_fulfillment_report(award_id, event_body)
        receipt_id_raw = ack.get("receipt_id")
    else:
        ack = await workstream_client.submit_fulfillment_exception(award_id, event_body)
        receipt_id_raw = ack.get("exception_id")

    async with session_factory() as session:
        async with session.begin():
            event = await session.scalar(
                select(FinanceFulfillmentEvent)
                .where(FinanceFulfillmentEvent.id == event_id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
            if event is not None and event.callback_acknowledged_at is None:
                event.callback_acknowledged_at = datetime.now(UTC)
                if receipt_id_raw:
                    event.callback_receipt_id = UUID(str(receipt_id_raw))
    return "acknowledged"
