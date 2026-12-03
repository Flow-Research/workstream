"""PostgreSQL 16 tests for weekly payout cadence, batch preview/release, and contributor earnings."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
import os

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.identifiers import new_record_id
from app.modules.finance.config_service import FinanceConfigService
from app.modules.finance.errors import FinanceConflictError
from app.modules.finance.execution_service import FinanceExecutionService
from app.modules.finance.models import (
    FinanceObligation,
    FinanceProjectExecution,
    FinanceSettlementPlan,
    FinanceSourceBinding,
    FinanceTransferAttempt,
)
from app.modules.finance.payout_batch_service import (
    compute_weekly_payout_window,
    get_contributor_earnings_summary,
    preview_project_payout_batch,
    release_project_payout_batch,
)


def test_weekly_payout_window_friday_to_thursday_math() -> None:
    """Default cutoff_weekday=3 (Thu 23:59:59 UTC) frames Friday 00:00 -> Thursday 23:59:59 UTC."""
    # 2026-12-02 is Wednesday
    wed = datetime(2026, 12, 2, 13, 0, 0, tzinfo=UTC)
    start, end = compute_weekly_payout_window(wed)
    assert start == datetime(2026, 11, 27, 0, 0, 0, tzinfo=UTC)  # Friday 00:00 UTC
    assert end == datetime(2026, 12, 3, 23, 59, 59, tzinfo=UTC)  # Thursday 23:59:59 UTC

    # Friday 00:00:00 UTC starts the next week's cycle
    fri = datetime(2026, 12, 4, 0, 0, 0, tzinfo=UTC)
    start2, end2 = compute_weekly_payout_window(fri)
    assert start2 == datetime(2026, 12, 4, 0, 0, 0, tzinfo=UTC)
    assert end2 == datetime(2026, 12, 10, 23, 59, 59, tzinfo=UTC)


async def test_weekly_payout_batch_preview_ceiling_release_and_earnings_postgresql(
    clean_postgres_database: str,
) -> None:
    """Preview aggregates planned NGN obligations, ceiling blocks overspend, release authorizes atomically."""
    engine = create_async_engine(clean_postgres_database, pool_pre_ping=True)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    enc_key = os.urandom(32)
    src_id = new_record_id()
    project_id = new_record_id()
    contrib_a = new_record_id()
    contrib_b = new_record_id()

    try:
        async with session_factory() as session:
            async with session.begin():
                cfg = FinanceConfigService(session, encryption_key=enc_key, encryption_key_id="k1")
                sender_id = new_record_id()
                reporter_id = new_record_id()
                await cfg.configure_source_instance(
                    source_instance_id=src_id,
                    workstream_origin="https://api.workstream.example",
                    sender_actor_id=sender_id,
                    reporter_actor_id=reporter_id,
                    enabled=False,
                    expected_revision=None,
                )
                await cfg.configure_source_instance(
                    source_instance_id=src_id,
                    workstream_origin="https://api.workstream.example",
                    sender_actor_id=sender_id,
                    reporter_actor_id=reporter_id,
                    enabled=True,
                    expected_revision=1,
                )
                binding = FinanceSourceBinding(
                    id=new_record_id(),
                    source_instance_id=src_id,
                    project_id=project_id,
                    canonical_binding_id=new_record_id(),
                    route_key="money:NGN",
                    instrument="money",
                    unit_code="NGN",
                    adapter_actor_id=reporter_id,
                    enabled=True,
                )
                session.add(binding)
                exec_row = FinanceProjectExecution(
                    id=new_record_id(),
                    source_instance_id=src_id,
                    project_id=project_id,
                    enabled=False,
                    revision=1,
                )
                session.add(exec_row)
                await session.flush()

                rule = await cfg.create_rule_draft(
                    source_instance_id=src_id,
                    project_id=project_id,
                    instrument_type="money",
                    unit_code="NGN",
                    points_credit_enabled=False,
                    ngn_per_point=None,
                )
                await cfg.publish_rule(
                    rule_id=rule.id,
                    expected_revision=1,
                    expected_active_rule_id=None,
                )

                # Verify default cadence is weekly (Thu 23:59 UTC) and can be updated
                updated_exec = await cfg.set_project_execution(
                    source_instance_id=src_id,
                    project_id=project_id,
                    enabled=True,
                    expected_revision=1,
                    payout_cadence="weekly",
                    payout_cutoff_weekday=3,
                    payout_cutoff_hour_utc=23,
                    payout_cutoff_minute_utc=59,
                )
                assert updated_exec.payout_cadence == "weekly"
                assert updated_exec.payout_cutoff_weekday == 3

                # Create payees + active destinations + arrangements
                from app.modules.finance.crypto import (
                    compute_destination_digest,
                    encrypt_destination_recipient,
                )
                from app.modules.finance.models import FinancePayeeDestinationVersion

                payees_dests = []
                for idx, cid in enumerate((contrib_a, contrib_b), start=1):
                    payee, _profile = await cfg.create_payee(
                        source_instance_id=src_id,
                        project_id=project_id,
                        contributor_id=cid,
                        verification_reference=f"kyc-weekly-{idx}",
                    )
                    rcp = f"RCP_batch_{idx:02d}"
                    enc = encrypt_destination_recipient(
                        recipient_code=rcp,
                        currency="NGN",
                        source_instance_id=src_id,
                        project_id=project_id,
                        payee_id=payee.id,
                        key_id="k1",
                        key=enc_key,
                    )
                    dest = FinancePayeeDestinationVersion(
                        id=new_record_id(),
                        source_instance_id=src_id,
                        project_id=project_id,
                        payee_profile_id=_profile.id,
                        version=1,
                        currency="NGN",
                        provider_key="paystack",
                        encrypted_recipient_payload=enc.ciphertext,
                        masked_label=f"OPay ****000{idx}",
                        recipient_fingerprint=compute_destination_digest(
                            source_instance_id=src_id,
                            project_id=project_id,
                            payee_id=payee.id,
                            currency="NGN",
                            recipient_code=rcp,
                            provider_recipient_id=f"9900{idx}",
                            provider_integration_id="2137011",
                        ),
                        provider_recipient_code=rcp,
                        status="active",
                    )
                    session.add(dest)
                    await session.flush()
                    arr = await cfg.create_arrangement(
                        source_instance_id=src_id,
                        project_id=project_id,
                        payee_id=payee.id,
                        instrument_type="money",
                        unit_code="NGN",
                        mode="money_ngn",
                        destination_id=dest.id,
                        agreement_reference=f"AGR-WEEKLY-{idx}",
                        agreement_sha256="sha256:" + "b" * 64,
                        expected_active_arrangement_id=None,
                    )
                    payees_dests.append((cid, payee, dest, arr))

                # Seed 3 planned obligations: 2 for contrib_a (150k + 250k = 400k kobo), 1 for contrib_b (300k kobo)
                now = datetime.now(UTC)
                created_obs: list[FinanceObligation] = []
                for idx, (cid, _payee, dest, arr, amount_kobo, admitted_at) in enumerate(
                    (
                        (contrib_a, payees_dests[0][1], payees_dests[0][2], payees_dests[0][3], 150_000, now - timedelta(hours=3)),
                        (contrib_a, payees_dests[0][1], payees_dests[0][2], payees_dests[0][3], 250_000, now - timedelta(hours=2)),
                        (contrib_b, payees_dests[1][1], payees_dests[1][2], payees_dests[1][3], 300_000, now - timedelta(hours=1)),
                    ),
                    start=1,
                ):
                    ob_id = new_record_id()
                    plan_id = new_record_id()
                    ob = FinanceObligation(
                        id=ob_id,
                        source_instance_id=src_id,
                        source_binding_id=binding.id,
                        canonical_binding_id=binding.canonical_binding_id,
                        project_id=project_id,
                        award_id=new_record_id(),
                        fulfillment_root_id=new_record_id(),
                        contributor_id=cid,
                        instrument="money",
                        unit_code="NGN",
                        route_key="money:NGN",
                        source_award_digest="sha256:" + f"{idx}" * 64,
                        obligation_digest="sha256:" + f"{idx+3}" * 64,
                        envelope_body={"quantity": str(amount_kobo // 100)},
                        current_plan_id=None,
                        operational_status="planned",
                        admitted_at=admitted_at,
                    )
                    session.add(ob)
                    await session.flush()
                    plan = FinanceSettlementPlan(
                        id=plan_id,
                        source_instance_id=src_id,
                        project_id=project_id,
                        obligation_id=ob_id,
                        plan_version=1,
                        plan_hash="sha256:" + f"{idx+6}" * 64,
                        plan_inputs={
                            "mode": "money_ngn",
                            "agreement_reference": arr.agreement_ref,
                            "agreement_sha256": arr.agreement_sha256,
                            "payee_project_profile_id": str(dest.payee_profile_id),
                        },
                        rule_version_id=rule.id,
                        arrangement_version_id=arr.id,
                        destination_version_id=dest.id,
                        payout_currency="NGN",
                        payout_minor_units=amount_kobo,
                        status="ready",
                    )
                    session.add(plan)
                    await session.flush()
                    ob.current_plan_id = plan_id
                    created_obs.append(ob)

        # 1. Contributor A sees 400,000 kobo accrued pending before Thursday/Friday release
        async with session_factory() as session:
            summary_a = await get_contributor_earnings_summary(
                session, source_instance_id=src_id, contributor_id=contrib_a
            )
            assert summary_a.accrued_pending_kobo == 400_000
            assert summary_a.pending_obligation_count == 2
            assert summary_a.in_flight_kobo == 0 and summary_a.paid_kobo == 0

            # 2. Preview shows exact 700,000 kobo total across 2 payees & 3 obligations
            preview = await preview_project_payout_batch(
                session,
                source_instance_id=src_id,
                project_id=project_id,
                cutoff_at=now + timedelta(minutes=5),
            )
            assert preview.payout_cadence == "weekly"
            assert preview.total_obligations == 3
            assert preview.total_payees == 2
            assert preview.total_payout_kobo == 700_000
            by_contrib = {p.contributor_id: p for p in preview.payees}
            assert by_contrib[contrib_a].total_payout_kobo == 400_000
            assert by_contrib[contrib_a].obligation_count == 2
            assert by_contrib[contrib_b].total_payout_kobo == 300_000

        # 3. Release with max_total_kobo ceiling below 700,000 fails closed with 0 attempts staged
        async with session_factory() as session:
            with pytest.raises(FinanceConflictError) as ceiling_exc:
                async with session.begin():
                    await release_project_payout_batch(
                        session,
                        source_instance_id=src_id,
                        project_id=project_id,
                        cutoff_at=now + timedelta(minutes=5),
                        max_total_kobo=500_000,
                        verification_reference="WEEKLY-2026-W49",
                        prior_payment_checked=True,
                        prior_payment_result="not_fulfilled",
                        authorizer_actor_id=new_record_id(),
                        authorizer_identity_link_id=new_record_id(),
                        authorizer_grant_id=new_record_id(),
                        min_transfer_kobo=100,
                        max_transfer_kobo=10_000_000,
                        provider_account_key="paystack:test",
                    )
            assert ceiling_exc.value.code == "BATCH_TOTAL_EXCEEDS_CEILING"

        async with session_factory() as session:
            assert len((await session.scalars(select(FinanceTransferAttempt))).all()) == 0

        # 4. Release with ceiling >= 700,000 atomically authorizes all 3 obligations
        async with session_factory() as session:
            async with session.begin():
                released = await release_project_payout_batch(
                    session,
                    source_instance_id=src_id,
                    project_id=project_id,
                    cutoff_at=now + timedelta(minutes=5),
                    max_total_kobo=700_000,
                    verification_reference="WEEKLY-2026-W49",
                    prior_payment_checked=True,
                    prior_payment_result="not_fulfilled",
                    authorizer_actor_id=new_record_id(),
                    authorizer_identity_link_id=new_record_id(),
                    authorizer_grant_id=new_record_id(),
                    min_transfer_kobo=100,
                    max_transfer_kobo=10_000_000,
                    provider_account_key="paystack:test",
                )
            assert released.authorized_count == 3
            assert released.replayed_count == 0
            assert released.total_authorized_kobo == 700_000

        # 5. Contributor A now sees 400,000 kobo in-flight and 0 pending; next preview is empty
        async with session_factory() as session:
            summary_after = await get_contributor_earnings_summary(
                session, source_instance_id=src_id, contributor_id=contrib_a
            )
            assert summary_after.accrued_pending_kobo == 0
            assert summary_after.in_flight_kobo == 400_000
            assert summary_after.in_flight_obligation_count == 2
            empty_preview = await preview_project_payout_batch(
                session,
                source_instance_id=src_id,
                project_id=project_id,
                cutoff_at=now + timedelta(minutes=5),
            )
            assert empty_preview.total_obligations == 0 and empty_preview.total_payout_kobo == 0
            assert FinanceExecutionService is not None
    finally:
        await engine.dispose()
