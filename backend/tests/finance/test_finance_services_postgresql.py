"""Real PostgreSQL 16 proof for FinanceConfigService and FinanceExecutionService (§11–13)."""

from __future__ import annotations

from datetime import UTC, datetime
import os
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.hashing import canonical_json_hash
from app.core.identifiers import new_record_id
from app.modules.compensation.api.currentness import CanonicalBindingFacts
from app.modules.finance.config_service import FinanceConfigService
from app.modules.finance.errors import (
    FinanceConflictError,
    FinancePreconditionError,
    FinanceValidationError,
)
from app.modules.finance.execution_service import FinanceExecutionService


class _StubCurrentness:
    def __init__(self, binding: CanonicalBindingFacts) -> None:
        self._binding = binding

    async def lock_binding(self, binding_id: UUID) -> CanonicalBindingFacts:
        assert binding_id == self._binding.binding_id
        return self._binding


def _make_envelope(
    *,
    source_instance_id: UUID,
    project_id: UUID,
    contributor_id: UUID,
    binding_id: UUID,
    route_key: str,
    instrument_type: str,
    unit_code: str,
    quantity: str,
) -> dict:
    award_id = new_record_id()
    root_id = new_record_id()
    body = {
        "contract_version": 1,
        "source_instance_id": str(source_instance_id),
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
        "route_key": route_key,
        "instrument_type": instrument_type,
        "unit_code": unit_code,
        "quantity": quantity,
        "awarded_at": datetime.now(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z"),
        "correlation_id": str(new_record_id()),
    }
    body["source_award_digest"] = canonical_json_hash({"award_id": str(award_id), "quantity": quantity})
    body["obligation_digest"] = canonical_json_hash(body)
    return body


async def test_finance_config_points_credit_and_bank_transfer_lifecycle_postgresql(
    clean_postgres_database: str,
) -> None:
    """Exercise full Finance config, points_credit, bank transfer, cancel-before-dispatch, and reversal."""
    engine = create_async_engine(clean_postgres_database, pool_pre_ping=True)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    enc_key = os.urandom(32)
    src_id = new_record_id()
    project_id = new_record_id()
    sender_actor = new_record_id()
    reporter_actor = new_record_id()
    binding_id = new_record_id()
    contributor_points = new_record_id()
    contributor_bank = new_record_id()
    human_actor = new_record_id()
    human_link = new_record_id()
    human_grant = new_record_id()
    decision_id = new_record_id()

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
        async with session_factory() as session:
            async with session.begin():
                cfg = FinanceConfigService(
                    session,
                    currentness=_StubCurrentness(stub_binding),
                    encryption_key=enc_key,
                    encryption_key_id="k1",
                )
                # Initial source must be disabled with expected_revision=None
                with pytest.raises(FinanceConflictError):
                    await cfg.configure_source_instance(
                        source_instance_id=src_id,
                        workstream_origin="https://api.workstream.test",
                        sender_actor_id=sender_actor,
                        reporter_actor_id=reporter_actor,
                        enabled=True,
                        expected_revision=None,
                    )
                source, created = await cfg.configure_source_instance(
                    source_instance_id=src_id,
                    workstream_origin="https://api.workstream.test",
                    sender_actor_id=sender_actor,
                    reporter_actor_id=reporter_actor,
                    enabled=False,
                    expected_revision=None,
                )
                assert created is True and source.revision == 1
                source, created = await cfg.configure_source_instance(
                    source_instance_id=src_id,
                    workstream_origin="https://api.workstream.test",
                    sender_actor_id=sender_actor,
                    reporter_actor_id=reporter_actor,
                    enabled=True,
                    expected_revision=1,
                )
                assert created is False and source.enabled is True and source.revision == 2

                # Register binding (initially disabled) and enable
                f_binding, b_created = await cfg.configure_source_binding(
                    source_instance_id=src_id,
                    canonical_binding_id=binding_id,
                    unit_code="FLOW",
                    enabled=False,
                    expected_revision=None,
                )
                assert b_created is True and f_binding.enabled is False
                # Project execution cannot enable before binding enabled + rule published
                with pytest.raises(FinancePreconditionError):
                    await cfg.set_project_execution(
                        source_instance_id=src_id,
                        project_id=project_id,
                        enabled=True,
                        expected_revision=1,
                    )
                f_binding, _ = await cfg.configure_source_binding(
                    source_instance_id=src_id,
                    canonical_binding_id=binding_id,
                    unit_code="FLOW",
                    enabled=True,
                    expected_revision=1,
                )
                assert f_binding.enabled is True

                # Create, update, and publish points rule enabling both points_credit and points_to_ngn
                rule = await cfg.create_rule_draft(
                    source_instance_id=src_id,
                    project_id=project_id,
                    instrument_type="project_points",
                    unit_code="FLOW",
                    points_credit_enabled=True,
                    ngn_per_point="1.005",
                )
                rule = await cfg.publish_rule(
                    rule_id=rule.id, expected_revision=1, expected_active_rule_id=None
                )
                assert rule.status == "published"

                # Enable project execution
                proj_exec = await cfg.set_project_execution(
                    source_instance_id=src_id,
                    project_id=project_id,
                    enabled=True,
                    expected_revision=1,
                )
                assert proj_exec.enabled is True

                # Payee 1: points_credit arrangement
                payee1, _ = await cfg.create_payee(
                    source_instance_id=src_id,
                    project_id=project_id,
                    contributor_id=contributor_points,
                    verification_reference="VER-PTS-001",
                )
                arr1 = await cfg.create_arrangement(
                    source_instance_id=src_id,
                    project_id=project_id,
                    payee_id=payee1.id,
                    instrument_type="project_points",
                    unit_code="FLOW",
                    mode="points_credit",
                    destination_id=None,
                    agreement_reference=None,
                    agreement_sha256=None,
                    expected_active_arrangement_id=None,
                )
                assert arr1.mode == "points_credit"

                # Payee 2: verified encrypted destination + points_to_ngn arrangement
                payee2, _ = await cfg.create_payee(
                    source_instance_id=src_id,
                    project_id=project_id,
                    contributor_id=contributor_bank,
                    verification_reference="VER-BNK-001",
                )
                dest, _ = await cfg.register_destination(
                    source_instance_id=src_id,
                    project_id=project_id,
                    payee_id=payee2.id,
                    recipient_code="RCP_live_00012345",
                    currency="NGN",
                    verification_reference="DEST-REF-001",
                )
                assert dest.status == "pending_verification"
                # Activation fails before verification
                with pytest.raises(FinanceConflictError):
                    await cfg.activate_destination(
                        source_instance_id=src_id,
                        project_id=project_id,
                        payee_id=payee2.id,
                        destination_id=dest.id,
                        expected_destination_digest=dest.recipient_fingerprint,
                    )
                dest = await cfg.record_destination_verification(
                    destination_id=dest.id,
                    succeeded=True,
                    recipient_code="RCP_live_00012345",
                    provider_recipient_id="990011",
                    provider_integration_id="4242",
                )
                dest = await cfg.activate_destination(
                    source_instance_id=src_id,
                    project_id=project_id,
                    payee_id=payee2.id,
                    destination_id=dest.id,
                    expected_destination_digest=dest.recipient_fingerprint,
                )
                assert dest.status == "active"

                agr_sha = "sha256:" + "d" * 64
                arr2 = await cfg.create_arrangement(
                    source_instance_id=src_id,
                    project_id=project_id,
                    payee_id=payee2.id,
                    instrument_type="project_points",
                    unit_code="FLOW",
                    mode="points_to_ngn",
                    destination_id=dest.id,
                    agreement_reference="AGR-2026-009",
                    agreement_sha256=agr_sha,
                    expected_active_arrangement_id=None,
                )
                assert arr2.mode == "points_to_ngn"

                # --- Execution Service ---
                exe = FinanceExecutionService(
                    session,
                    min_transfer_kobo=100,
                    max_transfer_kobo=10_000_000,
                    provider_account_key="paystack:test",
                )

                # 1) Points credit journey
                pts_env = _make_envelope(
                    source_instance_id=src_id,
                    project_id=project_id,
                    contributor_id=contributor_points,
                    binding_id=binding_id,
                    route_key="finance.points.flow",
                    instrument_type="project_points",
                    unit_code="FLOW",
                    quantity="5",
                )
                pts_ob, admitted = await exe.admit_obligation(source_instance_id=src_id, envelope=pts_env)
                assert admitted is True
                pts_ob, pts_plan = await exe.plan_obligation(obligation_id=pts_ob.id)
                assert pts_plan is not None and pts_plan.plan_inputs["mode"] == "points_credit"

                with pytest.raises(FinanceConflictError) as exc_not_req:
                    await exe.authorize_bank_transfer(
                        obligation_id=pts_ob.id,
                        expected_plan_hash=pts_plan.plan_hash,
                        expected_source_award_digest=pts_ob.source_award_digest,
                        agreement_reference="AGR",
                        agreement_sha256=agr_sha,
                        prior_payment_checked=True,
                        prior_payment_result="not_fulfilled",
                        verification_reference="CHK-1",
                        expected_previous_attempt_id=None,
                        authorizer_actor_id=human_actor,
                        authorizer_identity_link_id=human_link,
                        authorizer_grant_id=human_grant,
                        authorization_decision_id=decision_id,
                        source_evidence_digest=pts_ob.obligation_digest,
                    )
                assert exc_not_req.value.code == "AUTHORIZATION_NOT_REQUIRED"

                credit, fulfilled_evt = await exe.execute_points_credit(obligation_id=pts_ob.id)
                assert credit.quantity_text == "5"
                assert fulfilled_evt.reported_status == "fulfilled"
                assert pts_ob.operational_status == "fulfilled"

                # 2) Bank transfer (points_to_ngn: 3 FLOW * 1.005 = 302 kobo)
                bnk_env = _make_envelope(
                    source_instance_id=src_id,
                    project_id=project_id,
                    contributor_id=contributor_bank,
                    binding_id=binding_id,
                    route_key="finance.points.flow",
                    instrument_type="project_points",
                    unit_code="FLOW",
                    quantity="3",
                )
                bnk_ob, _ = await exe.admit_obligation(source_instance_id=src_id, envelope=bnk_env)
                bnk_ob, plan_v1 = await exe.plan_obligation(obligation_id=bnk_ob.id)
                assert plan_v1 is not None and plan_v1.payout_minor_units == 302

                # prior_payment_result != not_fulfilled -> 422 PRIOR_FULFILLMENT_UNRESOLVED
                with pytest.raises(FinanceValidationError) as exc_prior:
                    await exe.authorize_bank_transfer(
                        obligation_id=bnk_ob.id,
                        expected_plan_hash=plan_v1.plan_hash,
                        expected_source_award_digest=bnk_ob.source_award_digest,
                        agreement_reference="AGR-2026-009",
                        agreement_sha256=agr_sha,
                        prior_payment_checked=True,
                        prior_payment_result="unknown",
                        verification_reference="CHK-2",
                        expected_previous_attempt_id=None,
                        authorizer_actor_id=human_actor,
                        authorizer_identity_link_id=human_link,
                        authorizer_grant_id=human_grant,
                        authorization_decision_id=decision_id,
                        source_evidence_digest=bnk_ob.obligation_digest,
                    )
                assert exc_prior.value.code == "PRIOR_FULFILLMENT_UNRESOLVED"

                auth1 = await exe.authorize_bank_transfer(
                    obligation_id=bnk_ob.id,
                    expected_plan_hash=plan_v1.plan_hash,
                    expected_source_award_digest=bnk_ob.source_award_digest,
                    agreement_reference="AGR-2026-009",
                    agreement_sha256=agr_sha,
                    prior_payment_checked=True,
                    prior_payment_result="not_fulfilled",
                    verification_reference="CHK-3",
                    expected_previous_attempt_id=None,
                    authorizer_actor_id=human_actor,
                    authorizer_identity_link_id=human_link,
                    authorizer_grant_id=human_grant,
                    authorization_decision_id=decision_id,
                    source_evidence_digest=bnk_ob.obligation_digest,
                )
                assert auth1.attempt_ordinal == 1 and auth1.processing_status == "ready"

                # Replace plan before dispatch -> atomically cancels attempt 1
                bnk_ob, plan_v2 = await exe.replace_plan(
                    obligation_id=bnk_ob.id,
                    expected_plan_hash=plan_v1.plan_hash,
                    reason="authority_change",
                )
                assert plan_v2.plan_version == 2
                # Stale dispatch on canceled attempt 1 must fail
                with pytest.raises(FinanceConflictError):
                    await exe.begin_transfer_dispatch(attempt_id=auth1.attempt_id)

                # Fresh authorization on plan v2 referencing canceled attempt 1
                auth2 = await exe.authorize_bank_transfer(
                    obligation_id=bnk_ob.id,
                    expected_plan_hash=plan_v2.plan_hash,
                    expected_source_award_digest=bnk_ob.source_award_digest,
                    agreement_reference="AGR-2026-009",
                    agreement_sha256=agr_sha,
                    prior_payment_checked=True,
                    prior_payment_result="not_fulfilled",
                    verification_reference="CHK-4",
                    expected_previous_attempt_id=auth1.attempt_id,
                    authorizer_actor_id=human_actor,
                    authorizer_identity_link_id=human_link,
                    authorizer_grant_id=human_grant,
                    authorization_decision_id=decision_id,
                    source_evidence_digest=bnk_ob.obligation_digest,
                )
                assert auth2.attempt_ordinal == 2

                # Begin dispatch commits linearization marker; replacement is now blocked!
                attempt2 = await exe.begin_transfer_dispatch(attempt_id=auth2.attempt_id)
                assert attempt2.status == "dispatch_started"
                assert attempt2.dispatch_started_at is not None
                with pytest.raises(FinanceConflictError):
                    await exe.replace_plan(
                        obligation_id=bnk_ob.id,
                        expected_plan_hash=plan_v2.plan_hash,
                        reason="authority_change",
                    )

                # OTP -> Success -> Post-success Reversal (preserves fulfilled event + appends linked exception!)
                attempt2, ev_otp = await exe.record_transfer_outcome(
                    attempt_id=attempt2.id,
                    normalized_status="otp",
                    provider_transfer_code="TRF_002",
                )
                assert attempt2.status == "otp_required" and ev_otp is None

                attempt2, ev_ok = await exe.record_transfer_outcome(
                    attempt_id=attempt2.id,
                    normalized_status="success",
                    provider_transfer_code="TRF_002",
                    provider_transfer_id="999888",
                )
                assert attempt2.status == "succeeded" and ev_ok is not None
                assert ev_ok.reported_status == "fulfilled"

                attempt2, ev_rev = await exe.record_transfer_outcome(
                    attempt_id=attempt2.id,
                    normalized_status="reversed",
                    provider_transfer_code="TRF_002",
                    provider_transfer_id="999888",
                    source_kind="webhook_event",
                )
                assert attempt2.status == "reversed" and ev_rev is not None
                assert ev_rev.event_kind == "fulfillment_exception"
                assert ev_rev.exception_kind == "provider_reversal"
                assert ev_rev.prerequisite_event_id == ev_ok.id

                # Repeated reversal observation (e.g., poll after webhook) must NOT emit duplicate exception
                attempt2, ev_rev_dup = await exe.record_transfer_outcome(
                    attempt_id=attempt2.id,
                    normalized_status="reversed",
                    provider_transfer_code="TRF_002",
                    provider_transfer_id="999888",
                    source_kind="verification_poll",
                )
                assert ev_rev_dup is None

                # Webhook inbox deduplication (matched vs unmatched)
                inbox1, matched1, is_new1 = await exe.admit_provider_webhook_event(
                    provider_event_key="evt:1001",
                    event_type="transfer.reversed",
                    reference=attempt2.provider_reference,
                    normalized_body={"reference": attempt2.provider_reference, "status": "reversed"},
                )
                assert is_new1 is True and matched1 is not None and inbox1.processing_status == "received"
                assert inbox1.normalized_body["match_status"] == "matched"
                inbox1_dup, _, is_new1_dup = await exe.admit_provider_webhook_event(
                    provider_event_key="evt:1001",
                    event_type="transfer.reversed",
                    reference=attempt2.provider_reference,
                    normalized_body={"reference": attempt2.provider_reference, "status": "reversed"},
                )
                assert is_new1_dup is False and inbox1_dup.id == inbox1.id

                inbox_unm, matched_unm, _ = await exe.admit_provider_webhook_event(
                    provider_event_key="evt:9999",
                    event_type="transfer.success",
                    reference="fs_" + "f" * 32,
                    normalized_body={"reference": "fs_" + "f" * 32, "status": "success"},
                )
                assert matched_unm is None and inbox_unm.processing_status == "received"
                assert inbox_unm.normalized_body["match_status"] == "unmatched_reference"
    finally:
        async with engine.begin() as conn:
            await conn.execute(text("SELECT 1"))
        await engine.dispose()
