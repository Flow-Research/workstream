"""Human Finance administration & authorization routes (/api/v1/finance/admin/*, §11.2–11.6)."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.finance import (
    FinanceCallerPrincipal,
    authorize_finance_project_access,
    finance_http_error,
    get_finance_encryption_key,
    get_finance_payout_adapter,
    get_finance_settings,
    get_finance_source_instance_id,
    get_fulfillment_currentness_port,
    require_finance_authority_human,
    require_finance_human_identity,
    require_system_finance_authority_human,
)
from app.core.api_controls import ApiErrorResponse, StructuredHTTPException
from app.core.config import Settings
from app.core.identifiers import new_record_id
from app.db.session import get_db_session, get_session_factory
from app.interfaces.finance_payout import FinancePayoutAdapter, FinancePayoutError
from app.interfaces.fulfillment_currentness import (
    FulfillmentSourceCurrentnessError,
    FulfillmentSourceCurrentnessPort,
)
from app.modules.finance.config_service import FinanceConfigService
from app.modules.finance.errors import FinanceError, FinanceNotFoundError
from app.modules.finance.execution_service import FinanceExecutionService
from app.modules.finance.models import (
    FinanceFulfillmentAuthorization,
    FinanceFulfillmentEvent,
    FinanceObligation,
    FinanceRuleVersion,
    FinanceSettlementPlan,
    FinanceTransferAttempt,
    FinanceTransferObservation,
)
from app.modules.finance.payout_batch_service import (
    preview_project_payout_batch,
    release_project_payout_batch,
)
from app.modules.finance.schemas import (
    FinanceArrangementCreateRequest,
    FinanceArrangementResponse,
    FinanceBindingConfigureRequest,
    FinanceBindingListResponse,
    FinanceBindingResponse,
    FinanceDestinationActivateRequest,
    FinanceDestinationCreateRequest,
    FinanceDestinationResponse,
    FinanceDestinationRevokeRequest,
    FinanceEmptyRequest,
    FinanceFulfillmentAuthorizationRequest,
    FinanceFulfillmentAuthorizationResponse,
    FinanceObligationDetailResponse,
    FinanceObligationSummaryResponse,
    FinancePayeeCreateRequest,
    FinancePayeeResponse,
    FinancePayeeSuspensionRequest,
    FinancePayoutBatchPayeeSummary,
    FinancePayoutBatchPreviewResponse,
    FinancePayoutBatchReleaseItem,
    FinancePayoutBatchReleaseRequest,
    FinancePayoutBatchReleaseResponse,
    FinancePlanReplaceRequest,
    FinanceProjectExecutionRequest,
    FinanceProjectExecutionResponse,
    FinanceRuleDraftCreateRequest,
    FinanceRuleDraftUpdateRequest,
    FinanceRulePublishRequest,
    FinanceRuleResponse,
    FinanceSourceConfigureRequest,
    FinanceSourceResponse,
    FinanceTransferOtpRequest,
    FinanceTransferOtpResponse,
)

router = APIRouter(
    prefix="/finance/admin",
    tags=["finance-admin"],
    responses={code: {"model": ApiErrorResponse} for code in (401, 403, 404, 409, 422, 503)},
)


@router.get("/source-instances/{source_instance_id}", response_model=FinanceSourceResponse)
async def get_source_instance(
    source_instance_id: UUID,
    _actor: Annotated[FinanceCallerPrincipal, Depends(require_system_finance_authority_human)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> FinanceSourceResponse:
    """Handle get source instance for Finance."""
    try:
        row = await FinanceConfigService(session).get_source_instance(source_instance_id)
    except FinanceError as exc:
        raise finance_http_error(exc) from None
    return FinanceSourceResponse(
        id=row.id,
        source_instance_id=row.source_instance_id,
        workstream_origin=row.workstream_origin,
        sender_actor_id=row.sender_actor_id,
        reporter_actor_id=row.reporter_actor_id,
        enabled=row.enabled,
        revision=row.revision,
    )


@router.put(
    "/source-instances/{source_instance_id}",
    response_model=FinanceSourceResponse,
    status_code=201,
    responses={200: {"model": FinanceSourceResponse}},
)
async def configure_source_instance(
    source_instance_id: UUID,
    body: FinanceSourceConfigureRequest,
    response: Response,
    actor: Annotated[FinanceCallerPrincipal, Depends(require_system_finance_authority_human)],
    configured_source_id: Annotated[UUID, Depends(get_finance_source_instance_id)],
    settings: Annotated[Settings, Depends(get_finance_settings)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> FinanceSourceResponse:
    """Handle configure source instance for Finance."""
    if source_instance_id != configured_source_id:
        raise StructuredHTTPException(
            status_code=404,
            detail="Source instance not found.",
            error_code="source_not_found",
            error_message="Source instance not found.",
        )
    origin = settings.finance_workstream_origin or "https://api.workstream.local"
    actor_uuid = actor.actor_id
    try:
        async with session.begin():
            row, created = await FinanceConfigService(session).configure_source_instance(
                source_instance_id=source_instance_id,
                workstream_origin=origin,
                sender_actor_id=actor_uuid,
                reporter_actor_id=actor_uuid,
                enabled=body.enabled,
                expected_revision=body.expected_revision,
            )
    except FinanceError as exc:
        raise finance_http_error(exc) from None
    response.status_code = 201 if created else 200
    return FinanceSourceResponse(
        id=row.id,
        source_instance_id=row.source_instance_id,
        workstream_origin=row.workstream_origin,
        sender_actor_id=row.sender_actor_id,
        reporter_actor_id=row.reporter_actor_id,
        enabled=row.enabled,
        revision=row.revision,
    )


@router.put(
    "/source-instances/{source_instance_id}/bindings/{binding_id}",
    response_model=FinanceBindingResponse,
    status_code=201,
    responses={200: {"model": FinanceBindingResponse}},
)
async def configure_source_binding(
    source_instance_id: UUID,
    binding_id: UUID,
    body: FinanceBindingConfigureRequest,
    response: Response,
    actor: Annotated[FinanceCallerPrincipal, Depends(require_finance_human_identity)],
    currentness: Annotated[FulfillmentSourceCurrentnessPort, Depends(get_fulfillment_currentness_port)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> FinanceBindingResponse:
    """Handle configure source binding for Finance."""
    try:
        async with session.begin():
            try:
                canonical = await currentness.lock_binding(binding_id)
            except FulfillmentSourceCurrentnessError as exc:
                raise FinanceNotFoundError("CANONICAL_BINDING_NOT_FOUND") from exc
            await authorize_finance_project_access(
                session,
                actor,
                canonical.project_id,
                conceal_as_not_found=("canonical_binding_not_found", "Canonical binding not found."),
            )
            cfg = FinanceConfigService(
                session,
                currentness=currentness,
            )
            row, created = await cfg.configure_source_binding(
                source_instance_id=source_instance_id,
                canonical_binding_id=binding_id,
                unit_code=body.unit_code,
                enabled=body.enabled,
                expected_revision=body.expected_revision,
            )
    except FinanceError as exc:
        raise finance_http_error(exc) from None
    response.status_code = 201 if created else 200
    return FinanceBindingResponse(
        id=row.id,
        source_instance_id=row.source_instance_id,
        canonical_binding_id=row.canonical_binding_id,
        project_id=row.project_id,
        route_key=row.route_key,
        instrument=row.instrument,
        unit_code=row.unit_code,
        adapter_actor_id=row.adapter_actor_id,
        enabled=row.enabled,
        revision=row.revision,
    )


@router.get("/source-instances/{source_instance_id}/bindings", response_model=FinanceBindingListResponse)
async def list_source_bindings(
    source_instance_id: UUID,
    project_id: UUID,
    actor: Annotated[FinanceCallerPrincipal, Depends(require_finance_human_identity)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> FinanceBindingListResponse:
    """Handle list source bindings for Finance."""
    await authorize_finance_project_access(session, actor, project_id)
    rows = await FinanceConfigService(session).list_source_bindings(
        source_instance_id=source_instance_id,
        project_id=project_id,
    )
    return FinanceBindingListResponse(
        items=[
            FinanceBindingResponse(
                id=r.id,
                source_instance_id=r.source_instance_id,
                canonical_binding_id=r.canonical_binding_id,
                project_id=r.project_id,
                route_key=r.route_key,
                instrument=r.instrument,
                unit_code=r.unit_code,
                adapter_actor_id=r.adapter_actor_id,
                enabled=r.enabled,
                revision=r.revision,
            )
            for r in rows
        ]
    )


@router.post("/projects/{project_id}/execution", response_model=FinanceProjectExecutionResponse)
async def set_project_execution(
    project_id: UUID,
    body: FinanceProjectExecutionRequest,
    _actor: Annotated[FinanceCallerPrincipal, Depends(require_finance_authority_human)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> FinanceProjectExecutionResponse:
    """Handle set project execution for Finance."""
    try:
        async with session.begin():
            row = await FinanceConfigService(session).set_project_execution(
                source_instance_id=body.source_instance_id,
                project_id=project_id,
                enabled=body.enabled,
                expected_revision=body.expected_revision,
                payout_cadence=body.payout_cadence,
                payout_cutoff_weekday=body.payout_cutoff_weekday,
                payout_cutoff_hour_utc=body.payout_cutoff_hour_utc,
                payout_cutoff_minute_utc=body.payout_cutoff_minute_utc,
            )
    except FinanceError as exc:
        raise finance_http_error(exc) from None
    return FinanceProjectExecutionResponse(
        id=row.id,
        source_instance_id=row.source_instance_id,
        project_id=row.project_id,
        enabled=row.enabled,
        revision=row.revision,
        payout_cadence=row.payout_cadence,
        payout_cutoff_weekday=row.payout_cutoff_weekday,
        payout_cutoff_hour_utc=row.payout_cutoff_hour_utc,
        payout_cutoff_minute_utc=row.payout_cutoff_minute_utc,
    )


@router.get(
    "/projects/{project_id}/payout-batches/preview",
    response_model=FinancePayoutBatchPreviewResponse,
)
async def preview_payout_batch(
    project_id: UUID,
    _actor: Annotated[FinanceCallerPrincipal, Depends(require_finance_authority_human)],
    source_instance_id: Annotated[UUID, Depends(get_finance_source_instance_id)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    cutoff_at: Annotated[datetime | None, Query()] = None,
) -> FinancePayoutBatchPreviewResponse:
    """Preview planned NGN bank obligations up to the weekly cutoff before approving disbursement."""
    try:
        preview = await preview_project_payout_batch(
            session,
            source_instance_id=source_instance_id,
            project_id=project_id,
            cutoff_at=cutoff_at,
        )
    except FinanceError as exc:
        raise finance_http_error(exc) from None
    return FinancePayoutBatchPreviewResponse(
        project_id=preview.project_id,
        payout_cadence=preview.payout_cadence,
        window_start=preview.window_start,
        window_end=preview.window_end,
        cutoff_at=preview.cutoff_at,
        total_obligations=preview.total_obligations,
        total_payees=preview.total_payees,
        total_payout_kobo=preview.total_payout_kobo,
        payees=[
            FinancePayoutBatchPayeeSummary(
                payee_id=p.payee_id,
                contributor_id=p.contributor_id,
                masked_label=p.masked_label,
                obligation_count=p.obligation_count,
                total_payout_kobo=p.total_payout_kobo,
                obligation_ids=list(p.obligation_ids),
            )
            for p in preview.payees
        ],
    )


@router.post(
    "/projects/{project_id}/payout-batches/release",
    response_model=FinancePayoutBatchReleaseResponse,
    status_code=202,
)
async def release_payout_batch(
    project_id: UUID,
    body: FinancePayoutBatchReleaseRequest,
    actor: Annotated[FinanceCallerPrincipal, Depends(require_finance_authority_human)],
    source_instance_id: Annotated[UUID, Depends(get_finance_source_instance_id)],
    settings: Annotated[Settings, Depends(get_finance_settings)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> FinancePayoutBatchReleaseResponse:
    """Atomically authorize all eligible planned NGN bank obligations up to cutoff_at."""
    try:
        async with session.begin():
            result = await release_project_payout_batch(
                session,
                source_instance_id=source_instance_id,
                project_id=project_id,
                cutoff_at=body.cutoff_at,
                max_total_kobo=body.max_total_kobo,
                verification_reference=body.verification_reference,
                prior_payment_checked=body.prior_payment_checked,
                prior_payment_result=body.prior_payment_result,
                authorizer_actor_id=actor.actor_id,
                authorizer_identity_link_id=actor.identity_link_id,
                authorizer_grant_id=actor.grant_id or new_record_id(),
                min_transfer_kobo=settings.finance_paystack_min_transfer_kobo,
                max_transfer_kobo=settings.finance_paystack_max_transfer_kobo,
                provider_account_key=f"paystack:{settings.finance_paystack_expected_domain}",
            )
    except FinanceError as exc:
        raise finance_http_error(exc) from None
    return FinancePayoutBatchReleaseResponse(
        project_id=result.project_id,
        cutoff_at=result.cutoff_at,
        authorized_count=result.authorized_count,
        replayed_count=result.replayed_count,
        total_authorized_kobo=result.total_authorized_kobo,
        items=[
            FinancePayoutBatchReleaseItem(
                obligation_id=item.obligation_id,
                authorization_id=item.authorization_id,
                attempt_id=item.attempt_id,
                payout_kobo=item.payout_kobo,
                replay=item.replay,
            )
            for item in result.items
        ],
    )


@router.post(
    "/source-instances/{source_instance_id}/projects/{project_id}/payees",
    response_model=FinancePayeeResponse,
    status_code=201,
)
async def create_payee(
    source_instance_id: UUID,
    project_id: UUID,
    body: FinancePayeeCreateRequest,
    _actor: Annotated[FinanceCallerPrincipal, Depends(require_finance_authority_human)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> FinancePayeeResponse:
    """Handle create payee for Finance."""
    try:
        async with session.begin():
            payee, profile = await FinanceConfigService(session).create_payee(
                source_instance_id=source_instance_id,
                project_id=project_id,
                contributor_id=body.contributor_id,
                verification_reference=body.verification_reference,
            )
    except FinanceError as exc:
        raise finance_http_error(exc) from None
    return FinancePayeeResponse(
        payee_id=payee.id,
        payee_project_profile_id=profile.id,
        source_instance_id=source_instance_id,
        project_id=project_id,
        contributor_id=payee.contributor_id,
        verification_status=profile.verification_status,
        suspended=profile.suspended,
        revision=profile.revision,
    )


@router.get(
    "/source-instances/{source_instance_id}/projects/{project_id}/payees/{payee_id}",
    response_model=FinancePayeeResponse,
)
async def get_payee(
    source_instance_id: UUID,
    project_id: UUID,
    payee_id: UUID,
    _actor: Annotated[FinanceCallerPrincipal, Depends(require_finance_authority_human)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> FinancePayeeResponse:
    """Handle get payee for Finance."""
    try:
        payee, profile = await FinanceConfigService(session).get_payee_profile(
            source_instance_id=source_instance_id,
            project_id=project_id,
            payee_id=payee_id,
        )
    except FinanceError as exc:
        raise finance_http_error(exc) from None
    return FinancePayeeResponse(
        payee_id=payee.id,
        payee_project_profile_id=profile.id,
        source_instance_id=source_instance_id,
        project_id=project_id,
        contributor_id=payee.contributor_id,
        verification_status=profile.verification_status,
        suspended=profile.suspended,
        revision=profile.revision,
    )


@router.post(
    "/source-instances/{source_instance_id}/projects/{project_id}/payees/{payee_id}/suspension",
    response_model=FinancePayeeResponse,
)
async def set_payee_suspension(
    source_instance_id: UUID,
    project_id: UUID,
    payee_id: UUID,
    body: FinancePayeeSuspensionRequest,
    _actor: Annotated[FinanceCallerPrincipal, Depends(require_finance_authority_human)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> FinancePayeeResponse:
    """Handle set payee suspension for Finance."""
    try:
        async with session.begin():
            cfg = FinanceConfigService(session)
            profile = await cfg.set_payee_suspension(
                source_instance_id=source_instance_id,
                project_id=project_id,
                payee_id=payee_id,
                suspended=body.suspended,
                reason=body.reason,
            )
            payee, _ = await cfg.get_payee_profile(
                source_instance_id=source_instance_id,
                project_id=project_id,
                payee_id=payee_id,
            )
    except FinanceError as exc:
        raise finance_http_error(exc) from None
    return FinancePayeeResponse(
        payee_id=payee.id,
        payee_project_profile_id=profile.id,
        source_instance_id=source_instance_id,
        project_id=project_id,
        contributor_id=payee.contributor_id,
        verification_status=profile.verification_status,
        suspended=profile.suspended,
        revision=profile.revision,
    )


@router.post(
    "/source-instances/{source_instance_id}/projects/{project_id}/payees/{payee_id}/destinations",
    response_model=FinanceDestinationResponse,
    status_code=201,
)
async def register_destination(
    source_instance_id: UUID,
    project_id: UUID,
    payee_id: UUID,
    body: FinanceDestinationCreateRequest,
    _actor: Annotated[FinanceCallerPrincipal, Depends(require_finance_authority_human)],
    enc: Annotated[tuple[str, bytes], Depends(get_finance_encryption_key)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> FinanceDestinationResponse:
    """Handle register destination for Finance."""
    key_id, key_bytes = enc
    try:
        async with session.begin():
            dest, _ = await FinanceConfigService(
                session, encryption_key=key_bytes, encryption_key_id=key_id
            ).register_destination(
                source_instance_id=source_instance_id,
                project_id=project_id,
                payee_id=payee_id,
                recipient_code=body.recipient_code,
                currency=body.currency,
                verification_reference=body.verification_reference,
            )
    except FinanceError as exc:
        raise finance_http_error(exc) from None
    return FinanceDestinationResponse(
        destination_id=dest.id,
        payee_profile_id=dest.payee_profile_id,
        version=dest.version,
        currency=dest.currency,
        provider_key=dest.provider_key,
        masked_label=dest.masked_label,
        destination_digest=dest.recipient_fingerprint,
        status=dest.status,
    )


@router.post(
    "/source-instances/{source_instance_id}/projects/{project_id}/payees/{payee_id}"
    "/destinations/{destination_id}/activation",
    response_model=FinanceDestinationResponse,
)
async def activate_destination(
    source_instance_id: UUID,
    project_id: UUID,
    payee_id: UUID,
    destination_id: UUID,
    body: FinanceDestinationActivateRequest,
    _actor: Annotated[FinanceCallerPrincipal, Depends(require_finance_authority_human)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> FinanceDestinationResponse:
    """Handle activate destination for Finance."""
    try:
        async with session.begin():
            dest = await FinanceConfigService(session).activate_destination(
                source_instance_id=source_instance_id,
                project_id=project_id,
                payee_id=payee_id,
                destination_id=destination_id,
                expected_destination_digest=body.expected_destination_digest,
            )
    except FinanceError as exc:
        raise finance_http_error(exc) from None
    return FinanceDestinationResponse(
        destination_id=dest.id,
        payee_profile_id=dest.payee_profile_id,
        version=dest.version,
        currency=dest.currency,
        provider_key=dest.provider_key,
        masked_label=dest.masked_label,
        destination_digest=dest.recipient_fingerprint,
        status=dest.status,
    )


@router.post(
    "/source-instances/{source_instance_id}/projects/{project_id}/payees/{payee_id}"
    "/destinations/{destination_id}/revocation",
    response_model=FinanceDestinationResponse,
)
async def revoke_destination(
    source_instance_id: UUID,
    project_id: UUID,
    payee_id: UUID,
    destination_id: UUID,
    body: FinanceDestinationRevokeRequest,
    _actor: Annotated[FinanceCallerPrincipal, Depends(require_finance_authority_human)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> FinanceDestinationResponse:
    """Handle revoke destination for Finance."""
    try:
        async with session.begin():
            dest = await FinanceConfigService(session).revoke_destination(
                source_instance_id=source_instance_id,
                project_id=project_id,
                payee_id=payee_id,
                destination_id=destination_id,
                reason=body.reason,
            )
    except FinanceError as exc:
        raise finance_http_error(exc) from None
    return FinanceDestinationResponse(
        destination_id=dest.id,
        payee_profile_id=dest.payee_profile_id,
        version=dest.version,
        currency=dest.currency,
        provider_key=dest.provider_key,
        masked_label=dest.masked_label,
        destination_digest=dest.recipient_fingerprint,
        status=dest.status,
    )


@router.post("/rules/drafts", response_model=FinanceRuleResponse, status_code=201)
async def create_rule_draft(
    body: FinanceRuleDraftCreateRequest,
    actor: Annotated[FinanceCallerPrincipal, Depends(require_finance_human_identity)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> FinanceRuleResponse:
    """Handle create rule draft for Finance."""
    try:
        async with session.begin():
            await authorize_finance_project_access(session, actor, body.project_id)
            row = await FinanceConfigService(session).create_rule_draft(
                source_instance_id=body.source_instance_id,
                project_id=body.project_id,
                instrument_type=body.instrument_type,
                unit_code=body.unit_code,
                points_credit_enabled=body.points_credit_enabled,
                ngn_per_point=body.ngn_per_point,
            )
    except FinanceError as exc:
        raise finance_http_error(exc) from None
    return FinanceRuleResponse(
        rule_id=row.id,
        source_instance_id=row.source_instance_id,
        project_id=row.project_id,
        instrument_type=row.instrument,
        unit_code=row.unit_code,
        version=row.version,
        status=row.status,
        draft_revision=row.draft_revision,
        rule_digest=row.rule_digest,
        rule_body=row.rule_body,
    )


@router.put("/rules/{rule_id}", response_model=FinanceRuleResponse)
async def update_rule_draft(
    rule_id: UUID,
    body: FinanceRuleDraftUpdateRequest,
    actor: Annotated[FinanceCallerPrincipal, Depends(require_finance_human_identity)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> FinanceRuleResponse:
    """Handle update rule draft for Finance."""
    try:
        async with session.begin():
            existing = await session.get(FinanceRuleVersion, rule_id)
            if existing is None:
                raise StructuredHTTPException(
                    status_code=404,
                    detail="Rule not found.",
                    error_code="rule_not_found",
                    error_message="Rule not found.",
                )
            await authorize_finance_project_access(
                session,
                actor,
                existing.project_id,
                conceal_as_not_found=("rule_not_found", "Rule not found."),
            )
            row = await FinanceConfigService(session).update_rule_draft(
                rule_id=rule_id,
                expected_revision=body.expected_revision,
                points_credit_enabled=body.points_credit_enabled,
                ngn_per_point=body.ngn_per_point,
            )
    except FinanceError as exc:
        raise finance_http_error(exc) from None
    return FinanceRuleResponse(
        rule_id=row.id,
        source_instance_id=row.source_instance_id,
        project_id=row.project_id,
        instrument_type=row.instrument,
        unit_code=row.unit_code,
        version=row.version,
        status=row.status,
        draft_revision=row.draft_revision,
        rule_digest=row.rule_digest,
        rule_body=row.rule_body,
    )


@router.post("/rules/{rule_id}/publication", response_model=FinanceRuleResponse)
async def publish_rule(
    rule_id: UUID,
    body: FinanceRulePublishRequest,
    actor: Annotated[FinanceCallerPrincipal, Depends(require_finance_human_identity)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> FinanceRuleResponse:
    """Handle publish rule for Finance."""
    try:
        async with session.begin():
            existing = await session.get(FinanceRuleVersion, rule_id)
            if existing is None:
                raise StructuredHTTPException(
                    status_code=404,
                    detail="Rule not found.",
                    error_code="rule_not_found",
                    error_message="Rule not found.",
                )
            await authorize_finance_project_access(
                session,
                actor,
                existing.project_id,
                conceal_as_not_found=("rule_not_found", "Rule not found."),
            )
            row = await FinanceConfigService(session).publish_rule(
                rule_id=rule_id,
                expected_revision=body.expected_revision,
                expected_active_rule_id=body.expected_active_rule_id,
            )
    except FinanceError as exc:
        raise finance_http_error(exc) from None
    return FinanceRuleResponse(
        rule_id=row.id,
        source_instance_id=row.source_instance_id,
        project_id=row.project_id,
        instrument_type=row.instrument,
        unit_code=row.unit_code,
        version=row.version,
        status=row.status,
        draft_revision=row.draft_revision,
        rule_digest=row.rule_digest,
        rule_body=row.rule_body,
    )


@router.get("/rules/{rule_id}", response_model=FinanceRuleResponse)
async def get_rule(
    rule_id: UUID,
    actor: Annotated[FinanceCallerPrincipal, Depends(require_finance_human_identity)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> FinanceRuleResponse:
    """Handle get rule for Finance."""
    row = await session.get(FinanceRuleVersion, rule_id)
    if row is None:
        raise StructuredHTTPException(
            status_code=404,
            detail="Rule not found.",
            error_code="rule_not_found",
            error_message="Rule not found.",
        )
    await authorize_finance_project_access(
        session,
        actor,
        row.project_id,
        conceal_as_not_found=("rule_not_found", "Rule not found."),
    )
    return FinanceRuleResponse(
        rule_id=row.id,
        source_instance_id=row.source_instance_id,
        project_id=row.project_id,
        instrument_type=row.instrument,
        unit_code=row.unit_code,
        version=row.version,
        status=row.status,
        draft_revision=row.draft_revision,
        rule_digest=row.rule_digest,
        rule_body=row.rule_body,
    )


@router.post(
    "/source-instances/{source_instance_id}/projects/{project_id}/payees/{payee_id}/arrangements",
    response_model=FinanceArrangementResponse,
    status_code=201,
)
async def create_arrangement(
    source_instance_id: UUID,
    project_id: UUID,
    payee_id: UUID,
    body: FinanceArrangementCreateRequest,
    request: Request,
    _actor: Annotated[FinanceCallerPrincipal, Depends(require_finance_authority_human)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> FinanceArrangementResponse:
    """Handle create arrangement for Finance."""
    key_id = "k1"
    key_bytes: bytes | None = None
    if body.mode in ("money_ngn", "points_to_ngn") and body.destination_id is None:
        key_id, key_bytes = get_finance_encryption_key(request)
    try:
        async with session.begin():
            row = await FinanceConfigService(
                session, encryption_key=key_bytes, encryption_key_id=key_id
            ).create_arrangement(
                source_instance_id=source_instance_id,
                project_id=project_id,
                payee_id=payee_id,
                instrument_type=body.instrument_type,
                unit_code=body.unit_code,
                mode=body.mode,
                destination_id=body.destination_id,
                agreement_reference=body.agreement_reference,
                agreement_sha256=body.agreement_sha256,
                expected_active_arrangement_id=body.expected_active_arrangement_id,
            )
    except FinanceError as exc:
        raise finance_http_error(exc) from None
    return FinanceArrangementResponse(
        arrangement_id=row.id,
        payee_profile_id=row.payee_profile_id,
        instrument_type=row.instrument,
        unit_code=row.unit_code,
        mode=row.mode,
        version=row.version,
        destination_id=row.destination_version_id,
        agreement_reference=row.agreement_ref,
        agreement_sha256=row.agreement_sha256,
        status=row.status,
    )


@router.get("/obligations", response_model=list[FinanceObligationSummaryResponse])
async def list_obligations(
    project_id: UUID,
    actor: Annotated[FinanceCallerPrincipal, Depends(require_finance_human_identity)],
    source_instance_id: Annotated[UUID, Depends(get_finance_source_instance_id)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    status: str | None = None,
    limit: int = Query(default=50, ge=1, le=100),
) -> list[FinanceObligationSummaryResponse]:
    """Handle list obligations for Finance."""
    await authorize_finance_project_access(session, actor, project_id)
    stmt = select(FinanceObligation).where(
        FinanceObligation.source_instance_id == source_instance_id,
        FinanceObligation.project_id == project_id,
    )
    if status is not None:
        stmt = stmt.where(FinanceObligation.operational_status == status)
    stmt = stmt.order_by(FinanceObligation.admitted_at.desc(), FinanceObligation.id.desc()).limit(limit)
    rows = list((await session.scalars(stmt)).all())
    return [
        FinanceObligationSummaryResponse(
            obligation_id=r.id,
            source_instance_id=r.source_instance_id,
            project_id=r.project_id,
            award_id=r.award_id,
            fulfillment_root_id=r.fulfillment_root_id,
            contributor_id=r.contributor_id,
            instrument=r.instrument,
            unit_code=r.unit_code,
            operational_status=r.operational_status,
            current_plan_id=r.current_plan_id,
            admitted_at=r.admitted_at,
        )
        for r in rows
    ]


@router.get("/obligations/{obligation_id}", response_model=FinanceObligationDetailResponse)
async def get_obligation_detail(
    obligation_id: UUID,
    actor: Annotated[FinanceCallerPrincipal, Depends(require_finance_human_identity)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> FinanceObligationDetailResponse:
    """Handle get obligation detail for Finance."""
    ob = await session.get(FinanceObligation, obligation_id)
    if ob is None:
        raise StructuredHTTPException(
            status_code=404,
            detail="Obligation not found.",
            error_code="obligation_not_found",
            error_message="Obligation not found.",
        )
    await authorize_finance_project_access(
        session,
        actor,
        ob.project_id,
        conceal_as_not_found=("obligation_not_found", "Obligation not found."),
    )
    plan_data = None
    if ob.current_plan_id is not None:
        plan = await session.get(FinanceSettlementPlan, ob.current_plan_id)
        if plan is not None:
            plan_data = {
                "plan_id": str(plan.id),
                "plan_version": plan.plan_version,
                "plan_hash": plan.plan_hash,
                "status": plan.status,
                "plan_inputs": plan.plan_inputs,
            }
    attempts = list(
        (
            await session.scalars(
                select(FinanceTransferAttempt)
                .where(FinanceTransferAttempt.obligation_id == ob.id)
                .order_by(FinanceTransferAttempt.attempt_ordinal.asc())
            )
        ).all()
    )
    events = list(
        (
            await session.scalars(
                select(FinanceFulfillmentEvent)
                .where(FinanceFulfillmentEvent.obligation_id == ob.id)
                .order_by(FinanceFulfillmentEvent.created_at.asc())
            )
        ).all()
    )
    return FinanceObligationDetailResponse(
        obligation_id=ob.id,
        source_instance_id=ob.source_instance_id,
        project_id=ob.project_id,
        award_id=ob.award_id,
        fulfillment_root_id=ob.fulfillment_root_id,
        contributor_id=ob.contributor_id,
        instrument=ob.instrument,
        unit_code=ob.unit_code,
        operational_status=ob.operational_status,
        current_plan_id=ob.current_plan_id,
        admitted_at=ob.admitted_at,
        source_award_digest=ob.source_award_digest,
        obligation_digest=ob.obligation_digest,
        envelope_body=ob.envelope_body,
        current_plan=plan_data,
        attempts=[
            {
                "attempt_id": str(a.id),
                "attempt_ordinal": a.attempt_ordinal,
                "status": a.status,
                "amount_minor_units": a.amount_minor_units,
                "currency": a.currency,
            }
            for a in attempts
        ],
        events=[
            {
                "event_id": str(e.id),
                "event_kind": e.event_kind,
                "reported_status": e.reported_status,
                "exception_kind": e.exception_kind,
                "callback_acknowledged": e.callback_acknowledged_at is not None,
            }
            for e in events
        ],
    )


@router.post("/obligations/{obligation_id}/planning", response_model=FinanceObligationSummaryResponse)
async def request_obligation_planning(
    obligation_id: UUID,
    _body: FinanceEmptyRequest,
    actor: Annotated[FinanceCallerPrincipal, Depends(require_finance_human_identity)],
    settings: Annotated[Settings, Depends(get_finance_settings)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> FinanceObligationSummaryResponse:
    """Handle request obligation planning for Finance."""
    try:
        async with session.begin():
            existing = await session.get(FinanceObligation, obligation_id)
            if existing is None:
                raise StructuredHTTPException(
                    status_code=404,
                    detail="Obligation not found.",
                    error_code="obligation_not_found",
                    error_message="Obligation not found.",
                )
            await authorize_finance_project_access(
                session,
                actor,
                existing.project_id,
                conceal_as_not_found=("obligation_not_found", "Obligation not found."),
            )
            exe = FinanceExecutionService(
                session,
                min_transfer_kobo=settings.finance_paystack_min_transfer_kobo,
                max_transfer_kobo=settings.finance_paystack_max_transfer_kobo,
                provider_account_key=f"paystack:{settings.finance_paystack_expected_domain}",
            )
            ob, _ = await exe.plan_obligation(obligation_id=obligation_id)
    except FinanceError as exc:
        raise finance_http_error(exc) from None
    return FinanceObligationSummaryResponse(
        obligation_id=ob.id,
        source_instance_id=ob.source_instance_id,
        project_id=ob.project_id,
        award_id=ob.award_id,
        fulfillment_root_id=ob.fulfillment_root_id,
        contributor_id=ob.contributor_id,
        instrument=ob.instrument,
        unit_code=ob.unit_code,
        operational_status=ob.operational_status,
        current_plan_id=ob.current_plan_id,
        admitted_at=ob.admitted_at,
    )


@router.post("/obligations/{obligation_id}/plan-replacements", response_model=FinanceObligationSummaryResponse)
async def replace_obligation_plan(
    obligation_id: UUID,
    body: FinancePlanReplaceRequest,
    actor: Annotated[FinanceCallerPrincipal, Depends(require_finance_human_identity)],
    settings: Annotated[Settings, Depends(get_finance_settings)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> FinanceObligationSummaryResponse:
    """Handle replace obligation plan for Finance."""
    try:
        async with session.begin():
            existing = await session.get(FinanceObligation, obligation_id)
            if existing is None:
                raise StructuredHTTPException(
                    status_code=404,
                    detail="Obligation not found.",
                    error_code="obligation_not_found",
                    error_message="Obligation not found.",
                )
            await authorize_finance_project_access(
                session,
                actor,
                existing.project_id,
                conceal_as_not_found=("obligation_not_found", "Obligation not found."),
            )
            exe = FinanceExecutionService(
                session,
                min_transfer_kobo=settings.finance_paystack_min_transfer_kobo,
                max_transfer_kobo=settings.finance_paystack_max_transfer_kobo,
                provider_account_key=f"paystack:{settings.finance_paystack_expected_domain}",
            )
            ob, _ = await exe.replace_plan(
                obligation_id=obligation_id,
                expected_plan_hash=body.expected_plan_hash,
                reason=body.reason,
            )
    except FinanceError as exc:
        raise finance_http_error(exc) from None
    return FinanceObligationSummaryResponse(
        obligation_id=ob.id,
        source_instance_id=ob.source_instance_id,
        project_id=ob.project_id,
        award_id=ob.award_id,
        fulfillment_root_id=ob.fulfillment_root_id,
        contributor_id=ob.contributor_id,
        instrument=ob.instrument,
        unit_code=ob.unit_code,
        operational_status=ob.operational_status,
        current_plan_id=ob.current_plan_id,
        admitted_at=ob.admitted_at,
    )


@router.post(
    "/obligations/{obligation_id}/fulfillment-authorizations",
    response_model=FinanceFulfillmentAuthorizationResponse,
    status_code=202,
)
async def authorize_obligation_transfer(
    obligation_id: UUID,
    body: FinanceFulfillmentAuthorizationRequest,
    actor: Annotated[FinanceCallerPrincipal, Depends(require_finance_human_identity)],
    settings: Annotated[Settings, Depends(get_finance_settings)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> FinanceFulfillmentAuthorizationResponse:
    """Record one Finance human's bank-transfer authorization and stage attempt atomically (§11.6)."""
    try:
        async with session.begin():
            existing = await session.get(FinanceObligation, obligation_id)
            if existing is None:
                raise StructuredHTTPException(
                    status_code=404,
                    detail="Obligation not found.",
                    error_code="obligation_not_found",
                    error_message="Obligation not found.",
                )
            grant_id = await authorize_finance_project_access(
                session,
                actor,
                existing.project_id,
                conceal_as_not_found=("obligation_not_found", "Obligation not found."),
            )
            exe = FinanceExecutionService(
                session,
                min_transfer_kobo=settings.finance_paystack_min_transfer_kobo,
                max_transfer_kobo=settings.finance_paystack_max_transfer_kobo,
                provider_account_key=f"paystack:{settings.finance_paystack_expected_domain}",
            )
            res = await exe.authorize_bank_transfer(
                obligation_id=obligation_id,
                expected_plan_hash=body.expected_plan_hash,
                expected_source_award_digest=body.expected_source_award_digest,
                agreement_reference=body.agreement_reference or "",
                agreement_sha256=body.agreement_sha256 or "",
                prior_payment_checked=body.prior_payment_checked,
                prior_payment_result=body.prior_payment_result,
                verification_reference=body.verification_reference,
                expected_previous_attempt_id=body.expected_previous_attempt_id,
                authorizer_actor_id=actor.actor_id,
                authorizer_identity_link_id=actor.identity_link_id,
                authorizer_grant_id=grant_id,
                authorization_decision_id=new_record_id(),
                source_evidence_digest=body.expected_source_award_digest,
            )
    except FinanceError as exc:
        raise finance_http_error(exc) from None
    return FinanceFulfillmentAuthorizationResponse(
        authorization_id=res.authorization_id,
        obligation_id=res.obligation_id,
        plan_hash=res.plan_hash,
        attempt_id=res.attempt_id,
        attempt_ordinal=res.attempt_ordinal,
        processing_status="ready",
        replay=res.replay,
    )


@router.post("/transfer-attempts/{attempt_id}/otp", response_model=FinanceTransferOtpResponse)
async def submit_transfer_otp(
    attempt_id: UUID,
    body: FinanceTransferOtpRequest,
    request: Request,
    actor: Annotated[FinanceCallerPrincipal, Depends(require_finance_human_identity)],
    settings: Annotated[Settings, Depends(get_finance_settings)],
    payout_adapter: Annotated[FinancePayoutAdapter, Depends(get_finance_payout_adapter)],
) -> FinanceTransferOtpResponse:
    """Transient in-memory OTP finalization restricted to original authorizer; zero OTP persistence (§13.6)."""
    session_factory = getattr(request.app.state, "session_factory", None) or get_session_factory()
    # Transaction 1: verify original authorizer & attempt in otp_required, read transfer_code, end tx BEFORE HTTP
    async with session_factory() as session:
        attempt = await session.get(FinanceTransferAttempt, attempt_id)
        if attempt is None:
            raise StructuredHTTPException(
                status_code=404,
                detail="Transfer attempt not found.",
                error_code="attempt_not_found",
                error_message="Transfer attempt not found.",
            )
        ob = await session.get(FinanceObligation, attempt.obligation_id)
        if ob is None:
            raise StructuredHTTPException(
                status_code=404,
                detail="Transfer attempt not found.",
                error_code="attempt_not_found",
                error_message="Transfer attempt not found.",
            )
        await authorize_finance_project_access(
            session,
            actor,
            ob.project_id,
            conceal_as_not_found=("attempt_not_found", "Transfer attempt not found."),
        )
        auth = await session.get(FinanceFulfillmentAuthorization, attempt.authorization_id)
        if auth is None or auth.authorizer_actor_id != actor.actor_id:
            raise StructuredHTTPException(
                status_code=403,
                detail="Only the original authorizer may submit the transfer OTP.",
                error_code="permission_denied",
                error_message="Only the original authorizer may submit the transfer OTP.",
            )
        if attempt.status != "otp_required":
            raise StructuredHTTPException(
                status_code=409,
                detail="Transfer attempt is not awaiting OTP.",
                error_code="attempt_not_awaiting_otp",
                error_message="Transfer attempt is not awaiting OTP.",
            )
        obs = await session.scalar(
            select(FinanceTransferObservation)
            .where(FinanceTransferObservation.attempt_id == attempt.id)
            .order_by(FinanceTransferObservation.observation_ordinal.desc())
            .limit(1)
        )
        transfer_code = (obs.observation_body or {}).get("provider_transfer_code") if obs else None
        if not isinstance(transfer_code, str) or not transfer_code:
            raise StructuredHTTPException(
                status_code=409,
                detail="Transfer code is not available for OTP finalization.",
                error_code="transfer_code_missing",
                error_message="Transfer code is not available for OTP finalization.",
            )
        obligation_id = attempt.obligation_id

    # Provider HTTP strictly outside DB tx; OTP lives only in request memory
    try:
        fact = await payout_adapter.finalize_transfer_otp(
            transfer_code=transfer_code,
            otp=body.otp,
        )
    except FinancePayoutError as exc:
        raise StructuredHTTPException(
            status_code=503 if "ambiguous" in exc.code else 422,
            detail="Provider OTP finalization did not succeed.",
            error_code=exc.code.lower(),
            error_message="Provider OTP finalization did not succeed.",
            retryable="ambiguous" in exc.code,
        ) from None

    # Transaction 2: persist only normalized provider outcome (never the OTP!)
    async with session_factory() as session:
        async with session.begin():
            exe = FinanceExecutionService(
                session,
                min_transfer_kobo=settings.finance_paystack_min_transfer_kobo,
                max_transfer_kobo=settings.finance_paystack_max_transfer_kobo,
                provider_account_key=f"paystack:{settings.finance_paystack_expected_domain}",
            )
            updated, _ = await exe.record_transfer_outcome(
                attempt_id=attempt_id,
                normalized_status=fact.normalized_status,
                provider_transfer_code=fact.provider_transfer_code,
                provider_transfer_id=fact.provider_transfer_id,
                failure_reason_code=fact.failure_reason_code,
                source_kind="otp_submitted",
            )
    return FinanceTransferOtpResponse(
        attempt_id=attempt_id,
        obligation_id=obligation_id,
        status=updated.status,
        replay=False,
    )
