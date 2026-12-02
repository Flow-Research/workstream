"""Closed Pydantic v2 HTTP request/response schemas for Finance REST surfaces (§9, §11, §15)."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class _ClosedModel(BaseModel):
    """Finance schema/model for Closed Model."""
    model_config = ConfigDict(extra="forbid")


# --- §11.2 Source & Binding Configuration ---


class FinanceSourceConfigureRequest(_ClosedModel):
    """Finance schema/model for Finance Source Configure Request."""
    enabled: bool
    expected_revision: int | None


class FinanceSourceResponse(_ClosedModel):
    """Finance schema/model for Finance Source Response."""
    id: UUID
    source_instance_id: UUID
    workstream_origin: str
    sender_actor_id: UUID
    reporter_actor_id: UUID
    enabled: bool
    revision: int
    replay: bool = False


class FinanceBindingConfigureRequest(_ClosedModel):
    """Finance schema/model for Finance Binding Configure Request."""
    unit_code: str = Field(min_length=1, max_length=64)
    enabled: bool
    expected_revision: int | None


class FinanceBindingResponse(_ClosedModel):
    """Finance schema/model for Finance Binding Response."""
    id: UUID
    source_instance_id: UUID
    canonical_binding_id: UUID
    project_id: UUID
    route_key: str
    instrument: str
    unit_code: str
    adapter_actor_id: UUID
    enabled: bool
    revision: int
    replay: bool = False


class FinanceBindingListResponse(_ClosedModel):
    """Finance schema/model for Finance Binding List Response."""
    items: list[FinanceBindingResponse]


# --- §11.3 Payees & Destinations ---


class FinancePayeeCreateRequest(_ClosedModel):
    """Finance schema/model for Finance Payee Create Request."""
    contributor_id: UUID
    verification_reference: str = Field(min_length=1, max_length=128)


class FinancePayeeResponse(_ClosedModel):
    """Finance schema/model for Finance Payee Response."""
    payee_id: UUID
    payee_project_profile_id: UUID
    source_instance_id: UUID
    project_id: UUID
    contributor_id: UUID
    verification_status: str
    suspended: bool
    revision: int


class FinancePayeeSuspensionRequest(_ClosedModel):
    """Finance schema/model for Finance Payee Suspension Request."""
    suspended: bool
    reason: str = Field(min_length=1, max_length=200)


class FinanceDestinationCreateRequest(_ClosedModel):
    """Finance schema/model for Finance Destination Create Request."""
    recipient_code: str = Field(min_length=4, max_length=128)
    currency: Literal["NGN"] = "NGN"
    verification_reference: str = Field(min_length=1, max_length=128)


class FinanceDestinationActivateRequest(_ClosedModel):
    """Finance schema/model for Finance Destination Activate Request."""
    expected_destination_digest: str = Field(min_length=71, max_length=71)


class FinanceDestinationRevokeRequest(_ClosedModel):
    """Finance schema/model for Finance Destination Revoke Request."""
    reason: str = Field(min_length=1, max_length=200)


class FinanceDestinationResponse(_ClosedModel):
    """Finance schema/model for Finance Destination Response."""
    destination_id: UUID
    payee_profile_id: UUID
    version: int
    currency: str
    provider_key: str
    masked_label: str
    destination_digest: str
    status: str


# --- §11.4 Rules & Project Execution ---


class FinanceRuleDraftCreateRequest(_ClosedModel):
    """Finance schema/model for Finance Rule Draft Create Request."""
    source_instance_id: UUID
    project_id: UUID
    instrument_type: Literal["money", "project_points"]
    unit_code: str = Field(min_length=1, max_length=64)
    points_credit_enabled: bool
    ngn_per_point: str | None


class FinanceRuleDraftUpdateRequest(_ClosedModel):
    """Finance schema/model for Finance Rule Draft Update Request."""
    expected_revision: int = Field(ge=1)
    points_credit_enabled: bool
    ngn_per_point: str | None


class FinanceRulePublishRequest(_ClosedModel):
    """Finance schema/model for Finance Rule Publish Request."""
    expected_revision: int = Field(ge=1)
    expected_active_rule_id: UUID | None


class FinanceRuleResponse(_ClosedModel):
    """Finance schema/model for Finance Rule Response."""
    rule_id: UUID
    source_instance_id: UUID
    project_id: UUID
    instrument_type: str
    unit_code: str
    version: int
    status: str
    draft_revision: int
    rule_digest: str
    rule_body: dict[str, Any]


class FinanceProjectExecutionRequest(_ClosedModel):
    """Finance schema/model for Finance Project Execution Request."""
    source_instance_id: UUID
    enabled: bool
    expected_revision: int = Field(ge=1)
    payout_cadence: Literal["immediate", "weekly"] | None = None
    payout_cutoff_weekday: int | None = Field(default=None, ge=0, le=6)
    payout_cutoff_hour_utc: int | None = Field(default=None, ge=0, le=23)
    payout_cutoff_minute_utc: int | None = Field(default=None, ge=0, le=59)


class FinanceProjectExecutionResponse(_ClosedModel):
    """Finance schema/model for Finance Project Execution Response."""
    id: UUID
    source_instance_id: UUID
    project_id: UUID
    enabled: bool
    revision: int
    payout_cadence: Literal["immediate", "weekly"]
    payout_cutoff_weekday: int
    payout_cutoff_hour_utc: int
    payout_cutoff_minute_utc: int


class FinancePayoutBatchPayeeSummary(_ClosedModel):
    """Finance schema/model for Finance Payout Batch Payee Summary."""
    payee_id: UUID
    contributor_id: UUID | None
    masked_label: str | None
    obligation_count: int
    total_payout_kobo: int
    obligation_ids: list[UUID]


class FinancePayoutBatchPreviewResponse(_ClosedModel):
    """Finance schema/model for Finance Payout Batch Preview Response."""
    project_id: UUID
    payout_cadence: Literal["immediate", "weekly"]
    window_start: datetime
    window_end: datetime
    cutoff_at: datetime
    currency: Literal["NGN"] = "NGN"
    total_obligations: int
    total_payees: int
    total_payout_kobo: int
    payees: list[FinancePayoutBatchPayeeSummary]


class FinancePayoutBatchReleaseRequest(_ClosedModel):
    """Finance schema/model for Finance Payout Batch Release Request."""
    cutoff_at: datetime | None = None
    max_total_kobo: int | None = Field(default=None, ge=1)
    verification_reference: str | None = Field(default=None, max_length=200)
    prior_payment_checked: bool = True
    prior_payment_result: str = Field(default="not_fulfilled", min_length=1, max_length=64)


class FinancePayoutBatchReleaseItem(_ClosedModel):
    """Finance schema/model for Finance Payout Batch Release Item."""
    obligation_id: UUID
    authorization_id: UUID
    attempt_id: UUID
    payout_kobo: int
    replay: bool


class FinancePayoutBatchReleaseResponse(_ClosedModel):
    """Finance schema/model for Finance Payout Batch Release Response."""
    project_id: UUID
    cutoff_at: datetime
    currency: Literal["NGN"] = "NGN"
    authorized_count: int
    replayed_count: int
    total_authorized_kobo: int
    items: list[FinancePayoutBatchReleaseItem]


class ContributorEarningsSummaryResponse(_ClosedModel):
    """Finance schema/model for Contributor Earnings Summary Response."""
    currency: Literal["NGN"] = "NGN"
    accrued_pending_kobo: int
    in_flight_kobo: int
    paid_kobo: int
    pending_obligation_count: int
    in_flight_obligation_count: int
    paid_obligation_count: int
    next_payout_cutoff_at: datetime


# --- §11.5 Arrangements ---


class FinanceArrangementCreateRequest(_ClosedModel):
    """Finance schema/model for Finance Arrangement Create Request."""
    instrument_type: Literal["money", "project_points"]
    unit_code: str = Field(min_length=1, max_length=64)
    mode: Literal["money_ngn", "points_credit", "points_to_ngn"]
    destination_id: UUID | None
    agreement_reference: str | None
    agreement_sha256: str | None
    expected_active_arrangement_id: UUID | None


class FinanceArrangementResponse(_ClosedModel):
    """Finance schema/model for Finance Arrangement Response."""
    arrangement_id: UUID
    payee_profile_id: UUID
    instrument_type: str
    unit_code: str
    mode: str
    version: int
    destination_id: UUID | None
    agreement_reference: str | None
    agreement_sha256: str | None
    status: str


# --- §11.6 Obligation Operations ---


class FinanceEmptyRequest(_ClosedModel):
    """Finance schema/model for Finance Empty Request."""
    pass


class FinancePlanReplaceRequest(_ClosedModel):
    """Finance schema/model for Finance Plan Replace Request."""
    expected_plan_hash: str = Field(min_length=71, max_length=71)
    reason: Literal[
        "destination_change",
        "arrangement_change",
        "finance_rule_change",
        "authority_change",
    ]


class FinanceFulfillmentAuthorizationRequest(_ClosedModel):
    """Finance schema/model for Finance Fulfillment Authorization Request."""
    expected_plan_hash: str = Field(min_length=71, max_length=71)
    expected_source_award_digest: str = Field(min_length=71, max_length=71)
    agreement_reference: str | None
    agreement_sha256: str | None
    prior_payment_checked: bool
    prior_payment_result: str
    verification_reference: str = Field(min_length=1, max_length=128)
    expected_previous_attempt_id: UUID | None


class FinanceFulfillmentAuthorizationResponse(_ClosedModel):
    """Finance schema/model for Finance Fulfillment Authorization Response."""
    authorization_id: UUID
    obligation_id: UUID
    plan_hash: str
    attempt_id: UUID
    attempt_ordinal: int
    processing_status: Literal["ready"] = "ready"
    replay: bool


class FinanceTransferOtpRequest(_ClosedModel):
    """Finance schema/model for Finance Transfer Otp Request."""
    expected_attempt_revision: int = Field(ge=1)
    otp: str = Field(min_length=1, max_length=32)


class FinanceTransferOtpResponse(_ClosedModel):
    """Finance schema/model for Finance Transfer Otp Response."""
    attempt_id: UUID
    obligation_id: UUID
    status: str
    replay: bool = False


class FinanceObligationSummaryResponse(_ClosedModel):
    """Finance schema/model for Finance Obligation Summary Response."""
    obligation_id: UUID
    source_instance_id: UUID
    project_id: UUID
    award_id: UUID
    fulfillment_root_id: UUID
    contributor_id: UUID
    instrument: str
    unit_code: str
    operational_status: str
    current_plan_id: UUID | None
    admitted_at: datetime


class FinanceObligationDetailResponse(FinanceObligationSummaryResponse):
    """Finance schema/model for Finance Obligation Detail Response."""
    source_award_digest: str
    obligation_digest: str
    envelope_body: dict[str, Any]
    current_plan: dict[str, Any] | None = None
    attempts: list[dict[str, Any]] = Field(default_factory=list)
    events: list[dict[str, Any]] = Field(default_factory=list)


# --- §9 & §15 Workstream <-> Finance API ---


class FinanceObligationAdmissionResponse(_ClosedModel):
    """Finance schema/model for Finance Obligation Admission Response."""
    obligation_id: UUID
    source_instance_id: UUID
    award_id: UUID
    fulfillment_root_id: UUID
    operational_status: str
    admitted: bool


class FinanceEquivalentQuoteRequest(_ClosedModel):
    """Finance schema/model for Finance Equivalent Quote Request."""
    source_instance_id: UUID
    project_id: UUID
    instrument_type: Literal["money", "project_points"]
    unit_code: str = Field(min_length=1, max_length=64)
    quantity: str = Field(min_length=1, max_length=64)


class FinanceEquivalentQuoteResponse(_ClosedModel):
    """Finance schema/model for Finance Equivalent Quote Response."""
    available: bool
    instrument_type: str
    unit_code: str
    quantity: str
    ngn_per_point: str | None = None
    exact_ngn_product: str | None = None
    payout_ngn: str | None = None
    payout_kobo: int | None = None
    rule_version_id: UUID | None = None


# --- Contributor Self-Service Bank Accounts (/api/v1/finance/me/*) ---


class BankDirectoryItemResponse(_ClosedModel):
    """Finance schema/model for Bank Directory Item Response."""
    bank_code: str
    bank_name: str
    currency: str


class BankDirectoryResponse(_ClosedModel):
    """Finance schema/model for Bank Directory Response."""
    items: list[BankDirectoryItemResponse]


class ContributorBankAccountAddRequest(_ClosedModel):
    """Finance schema/model for Contributor Bank Account Add Request."""
    bank_code: str = Field(min_length=2, max_length=20)
    account_number: str = Field(min_length=10, max_length=10)
    set_as_default: bool = True


class ContributorBankAccountResponse(_ClosedModel):
    """Finance schema/model for Contributor Bank Account Response."""
    bank_account_id: UUID
    bank_code: str
    bank_name: str
    account_name: str
    account_last4: str
    masked_label: str
    currency: str
    is_default: bool
    status: str
    created_at: datetime


class ContributorBankAccountListResponse(_ClosedModel):
    """Finance schema/model for Contributor Bank Account List Response."""
    items: list[ContributorBankAccountResponse]
