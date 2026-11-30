"""End-to-end PostgreSQL 16 + HTTP drill for Finance quotes, Paystack, recovery, and callbacks."""

from __future__ import annotations

from datetime import UTC, datetime
import json
import os
from uuid import UUID

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.adapters.finance.paystack import PaystackAdapterConfig, PaystackPayoutAdapter
from app.adapters.finance.workstream_http import (
    FinanceToWorkstreamHttpClient,
    OAuthClientCredentialsConfig,
    OAuthClientCredentialsTokenProvider,
)
from app.core.hashing import canonical_json_hash
from app.core.identifiers import new_record_id
from app.interfaces.fulfillment_currentness import CanonicalBindingFacts
from app.modules.finance.config_service import FinanceConfigService
from app.modules.finance.execution_service import FinanceExecutionService
from app.modules.finance.models import FinanceFulfillmentEvent, FinanceTransferAttempt
from app.modules.finance.outbox_handlers import (
    run_destination_verification,
    run_fulfillment_callback_delivery,
    run_transfer_initiation,
    run_transfer_verification,
)
from app.modules.finance.quote_service import FinanceQuoteService


class _StubCurrentness:
    def __init__(self, binding: CanonicalBindingFacts) -> None:
        self._binding = binding

    async def lock_binding(self, binding_id: UUID) -> CanonicalBindingFacts:
        assert binding_id == self._binding.binding_id
        return self._binding


async def test_finance_e2e_quote_paystack_unknown_recovery_and_ordered_callbacks_postgresql(
    clean_postgres_database: str,
) -> None:
    """Prove quote -> destination verify -> ambiguous initiate -> verify -> ordered callbacks."""
    engine = create_async_engine(clean_postgres_database, pool_pre_ping=True)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    enc_key = os.urandom(32)
    src_id = new_record_id()
    project_id = new_record_id()
    binding_id = new_record_id()
    sender_actor = new_record_id()
    reporter_actor = new_record_id()
    contributor_id = new_record_id()
    award_id = new_record_id()
    root_id = new_record_id()

    stub_binding = CanonicalBindingFacts(
        binding_id=binding_id,
        project_id=project_id,
        instrument_type="project_points",
        route_key="finance.points.flow",
        adapter_actor_id=reporter_actor,
        status="active",
        binding_lifecycle_version=1,
    )

    try:
        # 1) Configure source, binding, rule (1.005 NGN/FLOW), project execution, payee, destination
        async with session_factory() as session:
            async with session.begin():
                cfg = FinanceConfigService(
                    session,
                    currentness=_StubCurrentness(stub_binding),
                    encryption_key=enc_key,
                )
                await cfg.configure_source_instance(
                    source_instance_id=src_id,
                    workstream_origin="https://api.workstream.test",
                    sender_actor_id=sender_actor,
                    reporter_actor_id=reporter_actor,
                    enabled=False,
                    expected_revision=None,
                )
                await cfg.configure_source_instance(
                    source_instance_id=src_id,
                    workstream_origin="https://api.workstream.test",
                    sender_actor_id=sender_actor,
                    reporter_actor_id=reporter_actor,
                    enabled=True,
                    expected_revision=1,
                )
                await cfg.configure_source_binding(
                    source_instance_id=src_id,
                    canonical_binding_id=binding_id,
                    unit_code="FLOW",
                    enabled=False,
                    expected_revision=None,
                )
                await cfg.configure_source_binding(
                    source_instance_id=src_id,
                    canonical_binding_id=binding_id,
                    unit_code="FLOW",
                    enabled=True,
                    expected_revision=1,
                )
                rule = await cfg.create_rule_draft(
                    source_instance_id=src_id,
                    project_id=project_id,
                    instrument_type="project_points",
                    unit_code="FLOW",
                    points_credit_enabled=False,
                    ngn_per_point="1.005",
                )
                await cfg.publish_rule(
                    rule_id=rule.id, expected_revision=1, expected_active_rule_id=None
                )
                await cfg.set_project_execution(
                    source_instance_id=src_id,
                    project_id=project_id,
                    enabled=True,
                    expected_revision=1,
                )
                payee, _ = await cfg.create_payee(
                    source_instance_id=src_id,
                    project_id=project_id,
                    contributor_id=contributor_id,
                    verification_reference="VER-DRILL-1",
                )
                dest, _ = await cfg.register_destination(
                    source_instance_id=src_id,
                    project_id=project_id,
                    payee_id=payee.id,
                    recipient_code="RCP_drill_999888",
                    currency="NGN",
                    verification_reference="DEST-DRILL-1",
                )
                dest_id = dest.id
                payee_id = payee.id

        # 2) Verify Quote & Capabilities read
        async with session_factory() as session:
            quotes = FinanceQuoteService(session, min_transfer_kobo=100, max_transfer_kobo=10_000_000)
            q = await quotes.quote_equivalent(
                source_instance_id=src_id,
                project_id=project_id,
                instrument_type="project_points",
                unit_code="FLOW",
                quantity="3",
            )
            assert q.available is True
            assert q.exact_ngn_product == "3.015"
            assert q.payout_ngn == "3.02"
            assert q.payout_kobo == 302
            caps = await quotes.read_capabilities(source_instance_id=src_id, project_id=project_id)
            assert caps["source_enabled"] is True
            assert caps["project_execution_enabled"] is True

        # 3) Paystack HTTP stub: recipient verify succeeds, initiate returns 502 (ambiguous!), verify returns success
        def paystack_handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/transferrecipient/RCP_drill_999888":
                return httpx.Response(
                    200,
                    json={
                        "status": True,
                        "data": {
                            "id": 7711,
                            "recipient_code": "RCP_drill_999888",
                            "currency": "NGN",
                            "active": True,
                            "is_deleted": False,
                            "domain": "test",
                            "integration": 4242,
                        },
                    },
                )
            if request.url.path == "/transfer":
                return httpx.Response(502, text="upstream timeout")
            if request.url.path.startswith("/transfer/verify/fs_"):
                ref = request.url.path.rsplit("/", 1)[1]
                return httpx.Response(
                    200,
                    json={
                        "status": True,
                        "data": {
                            "id": 8822,
                            "transfer_code": "TRF_drill_1",
                            "reference": ref,
                            "status": "success",
                            "amount": 302,
                            "currency": "NGN",
                            "recipient": {"id": 7711, "recipient_code": "RCP_drill_999888"},
                            "domain": "test",
                            "integration": 4242,
                        },
                    },
                )
            return httpx.Response(404, json={"status": False})

        paystack = PaystackPayoutAdapter(
            PaystackAdapterConfig(
                api_base_url="http://paystack.local",
                expected_domain="test",
                expected_integration_id="4242",
            ),
            "sk_test_drill",
            transport=httpx.MockTransport(paystack_handler),
        )

        verif_result = await run_destination_verification(
            session_factory,
            destination_id=dest_id,
            encryption_key=enc_key,
            payout_adapter=paystack,
        )
        assert verif_result == "verified"

        # 4) Activate destination, create arrangement, admit obligation, plan, authorize
        agr_sha = "sha256:" + "e" * 64
        async with session_factory() as session:
            async with session.begin():
                cfg = FinanceConfigService(session, encryption_key=enc_key)
                from app.modules.finance.models import FinancePayeeDestinationVersion

                dest_row = await session.get(FinancePayeeDestinationVersion, dest_id)
                assert dest_row is not None
                await cfg.activate_destination(
                    source_instance_id=src_id,
                    project_id=project_id,
                    payee_id=payee_id,
                    destination_id=dest_id,
                    expected_destination_digest=dest_row.recipient_fingerprint,
                )
                await cfg.create_arrangement(
                    source_instance_id=src_id,
                    project_id=project_id,
                    payee_id=payee_id,
                    instrument_type="project_points",
                    unit_code="FLOW",
                    mode="points_to_ngn",
                    destination_id=dest_id,
                    agreement_reference="AGR-DRILL-1",
                    agreement_sha256=agr_sha,
                    expected_active_arrangement_id=None,
                )
                exe = FinanceExecutionService(
                    session,
                    min_transfer_kobo=100,
                    max_transfer_kobo=10_000_000,
                    provider_account_key="paystack:test",
                )
                envelope = {
                    "contract_version": 1,
                    "source_instance_id": str(src_id),
                    "fulfillment_root_id": str(root_id),
                    "award_id": str(award_id),
                    "project_id": str(project_id),
                    "contributor_id": str(contributor_id),
                    "contribution_record_id": str(new_record_id()),
                    "contribution_type": "task_submission",
                    "task_id": str(new_record_id()),
                    "submission_id": str(new_record_id()),
                    "final_acceptance_id": str(new_record_id()),
                    "review_id": None,
                    "contribution_policy_version_id": str(new_record_id()),
                    "award_definition_id": str(new_record_id()),
                    "task_size": "small",
                    "adapter_binding_id": str(binding_id),
                    "route_key": "finance.points.flow",
                    "instrument_type": "project_points",
                    "unit_code": "FLOW",
                    "quantity": "3",
                    "awarded_at": datetime.now(UTC)
                    .isoformat(timespec="microseconds")
                    .replace("+00:00", "Z"),
                    "correlation_id": str(new_record_id()),
                }
                envelope["source_award_digest"] = canonical_json_hash({"award_id": str(award_id)})
                envelope["obligation_digest"] = canonical_json_hash(envelope)
                ob, _ = await exe.admit_obligation(source_instance_id=src_id, envelope=envelope)
                ob, plan = await exe.plan_obligation(obligation_id=ob.id)
                assert plan is not None
                auth = await exe.authorize_bank_transfer(
                    obligation_id=ob.id,
                    expected_plan_hash=plan.plan_hash,
                    expected_source_award_digest=ob.source_award_digest,
                    agreement_reference="AGR-DRILL-1",
                    agreement_sha256=agr_sha,
                    prior_payment_checked=True,
                    prior_payment_result="not_fulfilled",
                    verification_reference="DRILL-PRIOR-OK",
                    expected_previous_attempt_id=None,
                    authorizer_actor_id=new_record_id(),
                    authorizer_identity_link_id=new_record_id(),
                    authorizer_grant_id=new_record_id(),
                    authorization_decision_id=new_record_id(),
                    source_evidence_digest=ob.obligation_digest,
                )
                attempt_id = auth.attempt_id
                obligation_id = ob.id

        # 5) Initiate transfer -> 502 ambiguous -> outcome_unknown preserving exact reference
        init_res = await run_transfer_initiation(
            session_factory,
            attempt_id=attempt_id,
            encryption_key=enc_key,
            payout_adapter=paystack,
            min_transfer_kobo=100,
            max_transfer_kobo=10_000_000,
            provider_account_key="paystack:test",
        )
        assert init_res == "outcome_unknown"

        # 6) Verify same reference -> resolves success -> emits fulfilled event
        ver_res = await run_transfer_verification(
            session_factory,
            attempt_id=attempt_id,
            payout_adapter=paystack,
            min_transfer_kobo=100,
            max_transfer_kobo=10_000_000,
            provider_account_key="paystack:test",
        )
        assert ver_res == "success"

        # 7) Record subsequent reversal -> appends linked exception without suppressing fulfilled event
        async with session_factory() as session:
            async with session.begin():
                exe = FinanceExecutionService(
                    session,
                    min_transfer_kobo=100,
                    max_transfer_kobo=10_000_000,
                    provider_account_key="paystack:test",
                )
                _, rev_evt = await exe.record_transfer_outcome(
                    attempt_id=attempt_id,
                    normalized_status="reversed",
                    source_kind="webhook_event",
                )
                assert rev_evt is not None
                events = list(
                    (
                        await session.scalars(
                            select(FinanceFulfillmentEvent)
                            .where(FinanceFulfillmentEvent.obligation_id == obligation_id)
                            .order_by(FinanceFulfillmentEvent.created_at.asc())
                        )
                    ).all()
                )
                assert len(events) == 2
                fulfilled_event_id = events[0].id
                exception_event_id = events[1].id

        # 8) Deliver callbacks over authenticated OAuth2 HTTP: exception waits until fulfilled ack!
        delivered_paths: list[str] = []
        receipt_id = new_record_id()
        exception_receipt_id = new_record_id()

        def oauth_and_ws_handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/protocol/openid-connect/token":
                return httpx.Response(200, json={"access_token": "tok_drill_reporter", "expires_in": 300})
            assert request.headers["authorization"] == "Bearer tok_drill_reporter"
            delivered_paths.append(request.url.path)
            if request.url.path.endswith("/fulfillment-reports"):
                return httpx.Response(201, json={"receipt_id": str(receipt_id)})
            if request.url.path.endswith("/fulfillment-exceptions"):
                return httpx.Response(201, json={"exception_id": str(exception_receipt_id)})
            return httpx.Response(404, json={"error": "not_found"})

        transport = httpx.MockTransport(oauth_and_ws_handler)
        token_provider = OAuthClientCredentialsTokenProvider(
            OAuthClientCredentialsConfig(
                token_endpoint="http://keycloak.local/protocol/openid-connect/token",
                client_id="workstream-finance-reporter",
                client_secret="secret_reporter",
            ),
            transport=transport,
        )
        ws_client = FinanceToWorkstreamHttpClient(
            workstream_origin="http://workstream.local",
            token_provider=token_provider,
            transport=transport,
        )

        # Attempting exception callback first MUST wait for prerequisite fulfilled event!
        assert (
            await run_fulfillment_callback_delivery(
                session_factory, event_id=exception_event_id, workstream_client=ws_client
            )
            == "waiting_prerequisite"
        )
        assert delivered_paths == []

        # Deliver fulfilled report -> acknowledged
        assert (
            await run_fulfillment_callback_delivery(
                session_factory, event_id=fulfilled_event_id, workstream_client=ws_client
            )
            == "acknowledged"
        )
        # Now exception callback delivers cleanly!
        assert (
            await run_fulfillment_callback_delivery(
                session_factory, event_id=exception_event_id, workstream_client=ws_client
            )
            == "acknowledged"
        )
        assert delivered_paths == [
            f"/api/v1/compensation/awards/{award_id}/fulfillment-reports",
            f"/api/v1/compensation/awards/{award_id}/fulfillment-exceptions",
        ]
        # Re-delivering fulfilled report is idempotent no-op
        assert (
            await run_fulfillment_callback_delivery(
                session_factory, event_id=fulfilled_event_id, workstream_client=ws_client
            )
            == "already_acknowledged"
        )
        # Verify persisted attempt reference remained single and unchanged
        async with session_factory() as session:
            attempts = list(
                (
                    await session.scalars(
                        select(FinanceTransferAttempt).where(
                            FinanceTransferAttempt.obligation_id == obligation_id
                        )
                    )
                ).all()
            )
            assert len(attempts) == 1
            assert attempts[0].status == "reversed"
            assert json.dumps({"ok": True})  # sanity
    finally:
        await engine.dispose()
