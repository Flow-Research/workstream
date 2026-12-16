from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import re
from dataclasses import dataclass, replace
from typing import Any, cast
from urllib.parse import quote
from uuid import UUID, uuid4

import httpx2 as httpx
from jsonschema import Draft202012Validator, ValidationError  # type: ignore[import-untyped]

from workstream_mcp.config import Settings
from workstream_mcp.errors import SafeFailure
from workstream_mcp.limits import GUIDE_DOCUMENT_MEDIA_TYPES, TASK_IMPORT_SOURCE_MAX_BYTES
from workstream_mcp.schemas import (
    access_read_output_validator,
    actor_lifecycle_output_validator,
    admin_grant_output_validator,
    authorization_context_output_validator,
    checker_artifact_output_validator,
    contribution_policy_output_validator,
    guide_lifecycle_output_validator,
    guide_output_validator,
    policy_output_validator,
    profile_output_validator,
    profile_update_output_validator,
    project_grant_output_validator,
    project_output_validator,
    task_execution_api_output_validator,
    task_execution_output_validator,
    task_operation_output_validator,
    workspace_read_output_validator,
)

_SAFE_VALUE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[1-5][0-9a-fA-F]{3}-[89abAB][0-9a-fA-F]{3}-[0-9a-fA-F]{12}$",
    re.ASCII,
)
_CORRELATION_HEADERS = ("x-request-id", "x-correlation-id")
# Upload and PRE each need up to 300s, with a separate response margin.
_SUBMISSION_TIMEOUT_SECONDS = 660.0
_SUBMISSION_ERROR_CODES = frozenset({
    "submission_unavailable", "submission_packet_invalid", "submission_media_type_unsupported",
    "submission_archive_limit_exceeded", "submission_upload_timeout",
    "submission_capacity_exceeded",
    "submission_operation_in_progress", "submission_operation_terminal",
    "submission_operation_exists", "submission_idempotency_conflict",
    "submission_upload_binding_conflict", "submission_upload_authorization_limit",
    "submission_upload_content_mismatch", "submission_upload_unauthorized",
    "pre_submission_checker_failed", "revision_deadline_expired", "revision_limit_reached",
    "revision_context_blocked", "revision_context_changed", "task_submission_predecessor_changed",
})
_PUBLIC_ERROR_CODES = frozenset(
    {
        "actor_deactivated",
        "actor_deactivated_terminal",
        "actor_already_suspended",
        "actor_not_suspended",
        "actor_not_found",
        "actor_registry_error",
        "actor_suspended",
        "actor_resource_not_found",
        "admin_role_grant_exists",
        "approval_blocked",
        "artifact_input_mismatch",
        "artifact_integrity_failure",
        "artifact_limit_exceeded",
        "artifact_object_missing",
        "artifact_operation_conflict",
        "artifact_precondition_failed",
        "artifact_preparation_deadline_exceeded",
        "artifact_range_invalid",
        "artifact_scratch_capacity_exhausted",
        "artifact_scratch_integrity_failure",
        "artifact_storage_configuration_invalid",
        "artifact_storage_error",
        "artifact_storage_unavailable",
        "attempt_unavailable",
        "auth_unavailable",
        "authority_unavailable",
        "authorization_handle_invalid",
        "authorization_service_unavailable",
        "checker_recovery_source_not_found",
        "checker_recovery_unavailable",
        "checker_retry_request_conflict",
        "context_unavailable",
        "contribution_export_cursor_invalid",
        "contribution_export_invalid",
        "contribution_policy_conflict",
        "contribution_policy_not_found",
        "contribution_policy_storage_unavailable",
        "contributor_read_unavailable",
        "correction_unsupported",
        "duplicate_external_task_id",
        "empty_task_edit",
        "external_task_id_conflict",
        "forbidden",
        "grant_not_found",
        "guide_document_integrity_unavailable",
        "guide_document_not_uploaded",
        "guide_document_parser_rejected",
        "history_unavailable",
        "idempotency_mismatch",
        "idempotency_pending",
        "identity_link_already_revoked",
        "identity_link_conflict",
        "identity_link_not_revoked",
        "identity_link_revoked",
        "identity_verification_unavailable",
        "internal_error",
        "invalid_cursor",
        "invalid_idempotency_key",
        "invalid_if_match",
        "invalid_interval",
        "invalid_json",
        "invalid_request",
        "invalid_request_identifier",
        "invalid_role_scope",
        "invalid_token",
        "last_access_administrator",
        "lifecycle_transition_conflict",
        "lifecycle_transition_unavailable",
        "lifecycle_unavailable",
        "missing_token",
        "operation_conflict",
        "output_too_large",
        "permission_not_granted",
        "policy_precondition_failed",
        "policy_precondition_invalid",
        "policy_selector_invalid",
        "post_submit_delivery_not_found",
        "post_submit_delivery_reconciliation_unavailable",
        "post_submit_delivery_request_conflict",
        "pre_submission_checker_failed",
        "project_authorization_resource_not_found",
        "project_catalogue_unavailable",
        "project_read_unavailable",
        "project_role_grant_already_revoked",
        "project_role_grant_exists",
        "project_role_grant_replay_state_changed",
        "project_slug_conflict",
        "proposal_stale",
        "proposal_unavailable",
        "provider_outcome_unresolved",
        "provider_unavailable",
        "rate_limit_exceeded",
        "resource_guard_denied",
        "resource_not_found",
        "revision_context_blocked",
        "revision_context_changed",
        "revision_deadline_expired",
        "revision_limit_reached",
        "runtime_unavailable",
        "scope_not_authorized",
        "scope_project_id_mismatch",
        "self_grant_forbidden",
        "self_role_revoke_forbidden",
        "service_actor_not_provisioned",
        "service_unavailable",
        "source_state_unavailable",
        "storage_unavailable",
        "submission_archive_limit_exceeded",
        "submission_attestation_missing",
        "submission_cancelled",
        "submission_capacity_exceeded",
        "submission_foreground_expired",
        "submission_idempotency_conflict",
        "submission_infrastructure_unavailable",
        "submission_media_type_unsupported",
        "submission_operation_cancelled",
        "submission_operation_exists",
        "submission_operation_in_progress",
        "submission_operation_terminal",
        "submission_outcome_unknown",
        "submission_packet_invalid",
        "submission_summary_missing",
        "submission_unavailable",
        "submission_upload_authorization_limit",
        "submission_upload_binding_conflict",
        "submission_upload_content_mismatch",
        "submission_upload_timeout",
        "submission_upload_unauthorized",
        "task_assignment_conflict",
        "task_authority_unavailable",
        "task_batch_publication_failed",
        "task_batch_transition_custody_invalid",
        "task_draft_changed",
        "task_evidence_cursor_invalid",
        "task_examples_invalid",
        "task_examples_missing",
        "task_import_authority_unavailable",
        "task_import_batch_custody_invalid",
        "task_import_batch_not_found",
        "task_import_external_id_conflict",
        "task_import_idempotency_mismatch",
        "task_import_json_invalid",
        "task_import_media_type_invalid",
        "task_import_original_upload_required",
        "task_import_source_bytes_unavailable",
        "task_import_source_custody_invalid",
        "task_import_source_limit_exceeded",
        "task_import_source_not_found",
        "task_import_source_service_unavailable",
        "task_import_source_unavailable",
        "task_import_source_unverified",
        "task_locked_context_invalid",
        "task_project_not_ready",
        "task_submission_predecessor_changed",
        "task_transition_blocked",
        "task_validation_failed",
        "unsupported_subject_kind",
        "validation_error",
        # Finance domain error codes
        "active_arrangement_conflict",
        "active_binding_required",
        "active_destination_required",
        "active_rule_conflict",
        "agreement_attestation_mismatch",
        "attempt_not_awaiting_otp",
        "attempt_not_cancelable",
        "attempt_not_dispatchable",
        "attempt_not_found",
        "authorization_conflict",
        "authorization_not_required",
        "bank_account_already_exists",
        "bank_account_already_revoked",
        "bank_account_in_use_by_another_contributor",
        "bank_account_limit_reached",
        "bank_account_name_mismatch",
        "bank_account_not_found",
        "bank_account_verification_failed",
        "bank_directory_unavailable",
        "bank_transfer_requires_destination_and_agreement",
        "batch_size_exceeds_limit",
        "batch_total_exceeds_ceiling",
        "binding_envelope_mismatch",
        "binding_not_registered",
        "canonical_binding_not_found",
        "configuration_missing",
        "contributor_full_name_required",
        "currentness_port_required",
        "destination_crypto_failed",
        "destination_digest_mismatch",
        "destination_ineligible",
        "destination_not_found",
        "destination_not_verified",
        "encryption_failed",
        "encryption_key_required",
        "finance_execution_disabled",
        "idempotency_key_conflict",
        "initial_binding_requires_disabled",
        "initial_source_requires_disabled",
        "invalid_account_number",
        "invalid_arrangement_mode",
        "invalid_bank_code",
        "invalid_conversion_rate",
        "invalid_instrument_type",
        "invalid_money_rule",
        "invalid_recipient_code",
        "invalid_replacement_reason",
        "invalid_unit_code",
        "invalid_verification_reference",
        "mode_instrument_mismatch",
        "no_current_plan",
        "no_fulfillment_mode_enabled",
        "obligation_already_fulfilled",
        "obligation_already_terminal",
        "obligation_digest_conflict",
        "obligation_identity_mismatch",
        "obligation_not_found",
        "payee_not_found",
        "payee_or_arrangement_ineligible",
        "payee_or_destination_ineligible",
        "payee_profile_exists",
        "payee_suspended",
        "payout_provider_unavailable",
        "permission_denied",
        "plan_conflict",
        "plan_not_points_credit",
        "plan_superseded",
        "points_credit_forbids_destination",
        "points_credit_intent_unavailable",
        "prior_fulfillment_unresolved",
        "project_binding_required",
        "project_execution_disabled",
        "project_execution_not_found",
        "project_execution_not_registered",
        "published_conversion_rate_required",
        "published_rule_required",
        "reporter_actor_mismatch",
        "revision_conflict",
        "rule_not_draft",
        "rule_not_found",
        "source_evidence_conflict",
        "source_not_found",
        "stale_intent_generation",
        "transfer_code_missing",
        "unresolved_or_terminal_attempt_blocks_replacement",
        "unsupported_currency",
    }
)
_SAFE_ERROR_DETAIL_KEYS = frozenset(
    {
        "eligible_to_submit",
        "missing_capabilities",
        "next_action",
        "results",
        "status",
    }
)

ACCESS_READ_PATHS = {
    "permissions_list": "/api/v1/authorization/permissions",
    "admin_roles_list": "/api/v1/authorization/admin-role-definitions",
    "admin_grants_list": "/api/v1/admin-role-grants",
    "actor_admin_grants_list": "/api/v1/actors/{actor_profile_id}/admin-role-grants",
    "actor_get": "/api/v1/actors/{actor_profile_id}",
    "actor_identity_link_get": "/api/v1/actors/{actor_profile_id}/identity-links",
}
ACTOR_LIFECYCLE_MUTATIONS = {
    "actor_suspend": (
        "/api/v1/actors/{resource_id}/suspend",
        "actor_profile_id",
        "actor_profile",
    ),
    "actor_reactivate": (
        "/api/v1/actors/{resource_id}/reactivate",
        "actor_profile_id",
        "actor_profile",
    ),
    "actor_deactivate": (
        "/api/v1/actors/{resource_id}/deactivate",
        "actor_profile_id",
        "actor_profile",
    ),
    "identity_link_revoke": (
        "/api/v1/actor-identity-links/{resource_id}/revoke",
        "identity_link_id",
        "actor_identity_link",
    ),
    "identity_link_reactivate": (
        "/api/v1/actor-identity-links/{resource_id}/reactivate",
        "identity_link_id",
        "actor_identity_link",
    ),
}
WORKSPACE_READ_PATHS = {
    "actor_projects_list": "/api/v1/actors/me/projects",
    "actor_assignments_list": "/api/v1/actors/me/assignments",
    "actor_submissions_list": "/api/v1/actors/me/submissions",
    "actor_summary_get": "/api/v1/actors/me/summary",
    "contributions_list": "/api/v1/actors/me/contributions",
    "project_contributions_export": "/api/v1/projects/{project_id}/contributions/export",
    "project_submissions_list": "/api/v1/projects/{project_id}/submissions",
    "project_assignments_list": "/api/v1/projects/{project_id}/assignments",
    "project_summary_get": "/api/v1/projects/{project_id}/summary",
    "project_task_import_batches_list": "/api/v1/projects/{project_id}/task-import-batches",
    "active_guide_get": "/api/v1/projects/{project_id}/active-guide",
    "ready_tasks_list": "/api/v1/projects/{project_id}/tasks/ready",
}
GUIDE_LIFECYCLE_OPERATIONS = {
    "project_guides_list": ("GET", "/api/v1/projects/{project_id}/guides", 200),
    "project_guide_get": ("GET", "/api/v1/projects/{project_id}/guides/{guide_id}", 200),
    "guide_activate": ("POST", "/api/v1/projects/{project_id}/guides/{guide_id}/activate", 200),
    "guide_activation_readiness_get": (
        "GET",
        "/api/v1/projects/{project_id}/guides/{guide_id}/activation-readiness",
        200,
    ),
    "guide_proposal_correct": (
        "POST",
        "/api/v1/projects/{project_id}/guides/{guide_id}/compilations/{compilation_id}/corrections",
        201,
    ),
    "guide_correction_dispatch": (
        "POST",
        "/api/v1/projects/{project_id}/guides/{guide_id}/compilations/{compilation_id}/corrections/{correction_operation_id}/dispatch",
        202,
    ),
    "guide_post_policy_get": (
        "GET",
        "/api/v1/projects/{project_id}/guides/{guide_id}/compilations/{compilation_id}/post-submission-policies/{policy_id}",
        200,
    ),
    "guide_post_policy_approve": (
        "POST",
        "/api/v1/projects/{project_id}/guides/{guide_id}/compilations/{compilation_id}/post-submission-policies/{policy_id}/approval",
        200,
    ),
    "guide_post_policy_correct": (
        "POST",
        "/api/v1/projects/{project_id}/guides/{guide_id}/compilations/{compilation_id}/post-submission-policies/{policy_id}/corrections",
        201,
    ),
    "guide_pre_submission_approve": (
        "POST",
        "/api/v1/projects/{project_id}/guides/{guide_id}/compilations/{compilation_id}/pre-submission-approval",
        200,
    ),
    "guide_proposal_get": (
        "GET",
        "/api/v1/projects/{project_id}/guides/{guide_id}/compilations/{compilation_id}/proposal",
        200,
    ),
    "guide_document_upload_authorize": (
        "POST",
        "/api/v1/projects/{project_id}/guides/{guide_id}/documents/{document_id}/upload-authorizations",
        200,
    ),
    "guide_document_content_get": (
        "GET",
        "/api/v1/projects/{project_id}/guides/{guide_id}/documents/{document_id}/content",
        200,
    ),
    "guide_effective_submission_artifact_policy_get": (
        "GET",
        "/api/v1/projects/{project_id}/guides/{guide_id}/effective-submission-artifact-policy",
        200,
    ),
    "guide_pre_submit_checker_policy_get": (
        "GET",
        "/api/v1/projects/{project_id}/guides/{guide_id}/pre-submit-checker-policy",
        200,
    ),
    "guide_assistance_request": (
        "POST", "/api/v1/projects/{project_id}/guides/{guide_id}/setup", 202,
    ),
    "guide_setup_latest_get": (
        "GET",
        "/api/v1/projects/{project_id}/guides/{guide_id}/setup-runs/latest",
        200,
    ),
    "guide_submission_artifact_policies_list": (
        "GET",
        "/api/v1/projects/{project_id}/guides/{guide_id}/submission-artifact-policies",
        200,
    ),
    "guide_submission_artifact_policy_get": (
        "GET",
        "/api/v1/projects/{project_id}/guides/{guide_id}/submission-artifact-policies/{policy_id}",
        200,
    ),
    "guide_sufficiency_reports_list": (
        "GET",
        "/api/v1/projects/{project_id}/guides/{guide_id}/sufficiency-reports",
        200,
    ),
    "guide_sufficiency_report_get": (
        "GET",
        "/api/v1/projects/{project_id}/guides/{guide_id}/sufficiency-reports/{report_id}",
        200,
    ),
}
CHECKER_ARTIFACT_OPERATIONS = {
    "submission_checker_runs_list": (
        "GET",
        "/api/v1/submissions/{submission_id}/checker-runs",
        200,
    ),
    "submission_checker_runs_get": (
        "GET",
        "/api/v1/submissions/{submission_id}/checker-runs/{checker_run_id}",
        200,
    ),
    "project_checker_runs_list": (
        "GET",
        "/api/v1/projects/{project_id}/submissions/{submission_id}/checker-runs",
        200,
    ),
    "project_checker_runs_get": (
        "GET",
        "/api/v1/projects/{project_id}/submissions/{submission_id}/checker-runs/{checker_run_id}",
        200,
    ),
    "checker_retry_sources_list": (
        "GET",
        "/api/v1/operations/projects/{project_id}/checker-retry-sources",
        200,
    ),
    "checker_runs_retry": (
        "POST",
        "/api/v1/operations/projects/{project_id}/checker-runs/{source_run_id}/retry",
        201,
    ),
    "post_submit_deliveries_list": (
        "GET",
        "/api/v1/operations/projects/{project_id}/post-submit-deliveries",
        200,
    ),
    "post_submit_deliveries_reconcile": (
        "POST",
        "/api/v1/operations/projects/{project_id}/post-submit-deliveries/{event_id}/reconcile",
        201,
    ),
    "checker_registry_read": (
        "GET",
        "/api/v1/operations/external-checker-registry/{registry_entry_id}",
        200,
    ),
    "checker_registry_register": (
        "POST",
        "/api/v1/operations/external-checker-registry",
        201,
    ),
    "artifact_bindings_list": ("GET", "/api/v1/operator/artifacts/bindings", 200),
    "artifact_replicas_list": (
        "GET",
        "/api/v1/operator/artifacts/contents/{content_id}/replicas",
        200,
    ),
    "artifact_receipts_list": (
        "GET",
        "/api/v1/operator/artifacts/replicas/{replica_id}/receipts",
        200,
    ),
    "artifact_verification_job_get": (
        "GET",
        "/api/v1/operator/artifacts/verification-jobs/{verification_job_id}",
        200,
    ),
    "artifact_verification_job_retry": (
        "POST",
        "/api/v1/operator/artifacts/verification-jobs/{verification_job_id}/retry",
        202,
    ),
    "artifact_recovery_attempt_get": (
        "GET",
        "/api/v1/operator/artifacts/recovery-attempts/{recovery_attempt_id}",
        200,
    ),
    "artifact_admission_usage_get": (
        "GET",
        "/api/v1/operator/artifacts/admission-usage",
        200,
    ),
    "artifact_audit_events_list": (
        "GET",
        "/api/v1/operator/artifacts/audit-events",
        200,
    ),
}
_CHECKER_ARTIFACT_MUTATIONS = frozenset(
    {
        "checker_runs_retry",
        "post_submit_deliveries_reconcile",
        "checker_registry_register",
        "artifact_verification_job_retry",
    }
)

TASK_EXECUTION_OPERATIONS = {
    "task_get": ("GET", "/api/v1/tasks/{task_id}", 200),
    "task_submission_requirements_get": (
        "GET",
        "/api/v1/tasks/{task_id}/submission-requirements",
        200,
    ),
    "task_claim": ("POST", "/api/v1/tasks/{task_id}/claim", 200),
    "task_skip": ("POST", "/api/v1/tasks/{task_id}/skip", 200),
    "task_work_context_get": ("GET", "/api/v1/tasks/{task_id}/work-context", 200),
    "task_assignment_get": ("GET", "/api/v1/actors/me/assignments/{assignment_id}", 200),
    "project_contributor_guide_get": (
        "GET", "/api/v1/projects/{project_id}/contributor-guide", 200,
    ),
    "project_contributor_guide_document_get": (
        "GET",
        "/api/v1/projects/{project_id}/contributor-guide/{guide_id}/documents/{document_id}/content",
        200,
    ),
    "task_guide_document_content_get": (
        "GET",
        "/api/v1/tasks/{task_id}/guide/documents/{document_id}/content",
        200,
    ),
    "submission_operation_get": ("GET", "/api/v1/tasks/{task_id}/submission-operations", 200),
    "submission_upload_authorize": (
        "POST",
        "/api/v1/tasks/{task_id}/submission-upload-authorizations",
        200,
    ),
    "task_submissions_list": ("GET", "/api/v1/tasks/{task_id}/submissions", 200),
    "submission_get": ("GET", "/api/v1/submissions/{submission_id}", 200),
    "management_task_submissions_list": (
        "GET",
        "/api/v1/projects/{project_id}/tasks/{task_id}/submissions",
        200,
    ),
    "management_submission_get": (
        "GET",
        "/api/v1/projects/{project_id}/submissions/{submission_id}",
        200,
    ),
    "management_task_work_context_get": (
        "GET",
        "/api/v1/projects/{project_id}/tasks/{task_id}/work-context",
        200,
    ),
    "management_task_submission_requirements_get": (
        "GET",
        "/api/v1/projects/{project_id}/tasks/{task_id}/submission-requirements",
        200,
    ),
}
_TASK_EXECUTION_MUTATIONS = frozenset(
    {
        "task_claim",
        "task_skip",
        "submission_upload_authorize",
    }
)
_UPLOAD_TOKEN_RE = re.compile(
    r"^wsu1\.[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}\.[A-Za-z0-9_-]{43}$"
)

TASK_OPERATIONS = {
    "projects_list": ("GET", "/api/v1/projects", 200),
    "service_actor_create": ("POST", "/api/v1/service-actors", 201),
    "task_import_batch_create": (
        "POST",
        "/api/v1/projects/{project_id}/task-import-batches",
        201,
    ),
    "management_tasks_list": ("GET", "/api/v1/projects/{project_id}/tasks", 200),
    "management_task_create": ("POST", "/api/v1/projects/{project_id}/tasks", 201),
    "operational_tasks_list": (
        "GET",
        "/api/v1/operations/projects/{project_id}/tasks",
        200,
    ),
    "task_import_batch_publish": (
        "POST",
        "/api/v1/projects/{project_id}/task-import-batches/{batch_id}/publish",
        200,
    ),
    "task_import_batch_get": (
        "GET",
        "/api/v1/projects/{project_id}/task-import-batches/{batch_id}",
        200,
    ),
    "management_task_get": (
        "GET",
        "/api/v1/projects/{project_id}/tasks/{task_id}",
        200,
    ),
    "management_task_edit_draft": (
        "PATCH",
        "/api/v1/projects/{project_id}/tasks/{task_id}",
        200,
    ),
    "management_task_publish": (
        "POST",
        "/api/v1/projects/{project_id}/tasks/{task_id}/publish",
        200,
    ),
    "management_task_locked_context_get": (
        "GET",
        "/api/v1/projects/{project_id}/tasks/{task_id}/locked-context",
        200,
    ),
    "operational_task_locked_context_get": (
        "GET",
        "/api/v1/operations/projects/{project_id}/tasks/{task_id}/locked-context",
        200,
    ),
    "audit_task_locked_context_get": (
        "GET",
        "/api/v1/audit/projects/{project_id}/tasks/{task_id}/locked-context",
        200,
    ),
    "task_revision_context_repair": (
        "POST",
        "/api/v1/projects/{project_id}/tasks/{task_id}/revision-context/repair",
        200,
    ),
    "audit_task_evidence_get": (
        "GET",
        "/api/v1/audit/projects/{project_id}/tasks/{task_id}/evidence",
        200,
    ),
    "project_model_profile_provision": (
        "POST",
        "/api/v1/operations/projects/{project_id}/model-profiles",
        201,
    ),
    "project_model_budget_configure": (
        "POST",
        "/api/v1/operations/projects/{project_id}/model-budget-configurations",
        201,
    ),
    "project_model_usage_effect_get": (
        "GET",
        "/api/v1/operations/projects/{project_id}/model-usage/effects/{effect_id}",
        200,
    ),
    "project_model_recovery_child_create": (
        "POST",
        "/api/v1/operations/projects/{project_id}/model-call-attempts/"
        "{parent_attempt_id}/recovery-children",
        201,
    ),
    "task_import_source_content_get": (
        "GET",
        "/api/v1/projects/{project_id}/task-import-sources/{source_id}/content",
        200,
    ),
    "task_import_source_get": (
        "GET",
        "/api/v1/projects/{project_id}/task-import-sources/{source_id}",
        200,
    ),
}
_TASK_OPERATION_MUTATIONS = frozenset(
    name for name, (method, _, _) in TASK_OPERATIONS.items() if method != "GET"
)


@dataclass(frozen=True, slots=True)
class GatewayResult:
    data: dict[str, Any] | None = None
    failure: SafeFailure | None = None
    correlation_id: str | None = None
    etag: str | None = None


class ResponseTooLarge(Exception):
    """The upstream response exceeded the configured byte bound."""


class WorkstreamGateway:
    def __init__(self, settings: Settings, client: httpx.AsyncClient) -> None:
        self._settings = settings
        self._client = client
        self._slots = asyncio.Semaphore(settings.max_in_flight)

    async def profile_get(self, bearer: str, correlation_id: str | None = None) -> GatewayResult:
        return await self._request(
            "GET",
            "/api/v1/actors/me",
            bearer,
            profile_output_validator(),
            correlation_id,
        )

    async def profile_update(
        self,
        bearer: str,
        payload: dict[str, Any],
        correlation_id: str | None = None,
    ) -> GatewayResult:
        return await self._request(
            "PATCH",
            "/api/v1/actors/me",
            bearer,
            profile_update_output_validator(),
            correlation_id,
            json_body=payload,
            mutation=True,
        )

    async def authorization_context_get(
        self,
        bearer: str,
        project_id: str,
        correlation_id: str | None = None,
    ) -> GatewayResult:
        return await self._request(
            "GET",
            "/api/v1/actors/me/authorization-context",
            bearer,
            authorization_context_output_validator(),
            correlation_id,
            params={"project_id": project_id},
        )

    async def access_read(
        self,
        name: str,
        bearer: str,
        arguments: dict[str, Any],
        correlation_id: str | None = None,
    ) -> GatewayResult:
        """Dispatch a registered read; callers cannot supply an HTTP route."""
        path = ACCESS_READ_PATHS[name]
        if "{actor_profile_id}" in path:
            path = path.format(actor_profile_id=quote(arguments["actor_profile_id"], safe=""))
        params = {
            key: str(value)
            for key, value in arguments.items()
            if value is not None and key != "actor_profile_id"
        }
        return await self._request(
            "GET",
            path,
            bearer,
            access_read_output_validator(name),
            correlation_id,
            params=params or None,
        )

    async def admin_grant_mutation(
        self,
        name: str,
        bearer: str,
        arguments: dict[str, Any],
        correlation_id: str | None = None,
    ) -> GatewayResult:
        """Dispatch one fixed administrative grant mutation."""
        if name == "admin_grants_issue":
            path = "/api/v1/admin-role-grants"
            expected_status = 201
            expected_version = 1
        else:
            path = "/api/v1/admin-role-grants/{grant_id}/revoke".format(
                grant_id=quote(arguments["grant_id"], safe="")
            )
            expected_status = 200
            expected_version = 2
        return await self._request(
            "POST",
            path,
            bearer,
            admin_grant_output_validator(name),
            correlation_id,
            json_body=arguments.get("body", {}),
            idempotency_key=arguments["idempotency_key"],
            expected_status=expected_status,
            expected_payload={"http_status": expected_status, "version": expected_version},
            expected_resource_id=(arguments["grant_id"] if name == "admin_grants_revoke" else None),
            mutation=True,
        )

    async def actor_lifecycle_mutation(
        self,
        name: str,
        bearer: str,
        arguments: dict[str, Any],
        correlation_id: str | None = None,
    ) -> GatewayResult:
        """Dispatch one fixed actor-profile or identity-link lifecycle mutation."""
        path, resource_key, resource_type = ACTOR_LIFECYCLE_MUTATIONS[name]
        resource_id = arguments[resource_key]
        return await self._request(
            "POST",
            path.format(resource_id=quote(resource_id, safe="")),
            bearer,
            actor_lifecycle_output_validator(name),
            correlation_id,
            json_body=arguments.get("body", {}),
            idempotency_key=arguments["idempotency_key"],
            expected_status=200,
            expected_payload={
                "resource_type": resource_type,
                "http_status": 200,
                "version": None,
            },
            expected_resource_id=resource_id,
            mutation=True,
        )

    async def project_create(
        self,
        bearer: str,
        arguments: dict[str, Any],
        correlation_id: str | None = None,
    ) -> GatewayResult:
        """Create one project shell through the fixed public API route."""
        return await self._request(
            "POST",
            "/api/v1/projects",
            bearer,
            project_output_validator("projects_create"),
            correlation_id,
            json_body=arguments.get("body", {}),
            idempotency_key=arguments["idempotency_key"],
            expected_status=201,
            mutation=True,
        )

    async def project_get(
        self,
        bearer: str,
        project_id: str,
        correlation_id: str | None = None,
    ) -> GatewayResult:
        """Read one project and bind the response to the requested UUID."""
        outcome = await self._request(
            "GET",
            f"/api/v1/projects/{quote(project_id, safe='')}",
            bearer,
            project_output_validator("projects_get"),
            correlation_id,
        )
        if outcome.failure is not None:
            return outcome
        try:
            matches = UUID((outcome.data or {})["id"]) == UUID(project_id)
        except (KeyError, TypeError, ValueError):
            matches = False
        if not matches:
            return GatewayResult(
                failure=SafeFailure(
                    "invalid_api_response",
                    status=502,
                    correlation_id=correlation_id,
                )
            )
        return outcome

    async def project_grant_read(
        self,
        name: str,
        bearer: str,
        arguments: dict[str, Any],
        correlation_id: str | None = None,
    ) -> GatewayResult:
        """Dispatch one fixed project-participation read and bind its selectors."""
        project_id = arguments["project_id"]
        base = f"/api/v1/projects/{quote(project_id, safe='')}"
        if name == "contributor_candidates_list":
            path = f"{base}/contributor-candidates"
        elif name == "project_grants_list":
            path = f"{base}/role-grants"
        else:
            path = f"{base}/role-grants/{quote(arguments['grant_id'], safe='')}"
        params = {
            key: str(value)
            for key, value in arguments.items()
            if value is not None and key not in {"project_id", "grant_id"}
        }
        outcome = await self._request(
            "GET",
            path,
            bearer,
            project_grant_output_validator(name),
            correlation_id,
            params=params or None,
        )
        if outcome.failure is not None:
            return outcome
        data = outcome.data or {}
        if name == "contributor_candidates_list":
            items = data.get("items")
            if not self._unique_uuid_field(items, "actor_profile_id"):
                return self._invalid_read_response(correlation_id)
            return outcome
        grants = data.get("items") if name == "project_grants_list" else [data]
        if not isinstance(grants, list) or any(
            not isinstance(grant, dict)
            or not self._same_uuid(grant.get("project_id"), project_id)
            or not self._valid_grant_observation(grant)
            or (
                name == "project_grants_get"
                and not self._same_uuid(grant.get("id"), arguments["grant_id"])
            )
            for grant in grants
        ) or not self._unique_uuid_field(grants, "id"):
            return self._invalid_read_response(correlation_id)
        return outcome

    async def project_grant_mutation(
        self,
        name: str,
        bearer: str,
        arguments: dict[str, Any],
        correlation_id: str | None = None,
    ) -> GatewayResult:
        """Dispatch one fixed project-role mutation; Workstream owns replay state."""
        project_id = arguments["project_id"]
        base = f"/api/v1/projects/{quote(project_id, safe='')}/role-grants"
        issue = name == "project_grants_issue"
        path = base if issue else f"{base}/{quote(arguments['grant_id'], safe='')}/revoke"
        expected_status = 201 if issue else 200
        outcome = await self._request(
            "POST",
            path,
            bearer,
            project_grant_output_validator(name),
            correlation_id,
            json_body=arguments.get("body", {}),
            idempotency_key=arguments["idempotency_key"],
            expected_status=expected_status,
            mutation=True,
        )
        if outcome.failure is not None:
            return outcome
        data = outcome.data or {}
        expected = {
            "status": "active" if issue else "revoked",
            "version": 1 if issue else 2,
        }
        matches = self._same_uuid(data.get("project_id"), project_id) and all(
            data.get(key) == value for key, value in expected.items()
        )
        if issue:
            expected_actor = arguments["body"].get("target_actor_profile_id")
            actor_matches = (
                self._same_uuid(data.get("actor_profile_id"), expected_actor)
                if expected_actor is not None
                else self._is_uuid(data.get("actor_profile_id"))
            )
            matches = (
                matches
                and actor_matches
                and data.get("role") == arguments["body"]["role"]
            )
        else:
            matches = matches and self._same_uuid(data.get("id"), arguments["grant_id"])
        if not matches:
            return GatewayResult(
                failure=SafeFailure(
                    "workstream_execution_uncertain",
                    status=502,
                    correlation_id=correlation_id,
                )
            )
        return outcome

    async def guide_mutation(
        self,
        name: str,
        bearer: str,
        arguments: dict[str, Any],
        correlation_id: str | None = None,
    ) -> GatewayResult:
        """Dispatch one fixed guide metadata mutation and bind its selectors."""
        project_id = arguments["project_id"]
        base = f"/api/v1/projects/{quote(project_id, safe='')}/guides"
        create = name == "guides_create"
        path = (
            base
            if create
            else f"{base}/{quote(arguments['guide_id'], safe='')}"
        )
        outcome = await self._request(
            "POST" if create else "PATCH",
            path,
            bearer,
            guide_output_validator(name),
            correlation_id,
            json_body=arguments.get("body", {}),
            idempotency_key=arguments["idempotency_key"],
            expected_status=201 if create else 200,
            mutation=True,
        )
        if outcome.failure is not None:
            return outcome
        data = outcome.data or {}
        matches = self._same_uuid(data.get("project_id"), project_id)
        if create:
            body = arguments["body"]
            requested_examples = [
                {
                    "content": item["content"],
                    "title": item.get("title"),
                    "labels": item.get("labels", []),
                }
                for item in body["task_examples"]
            ]
            returned_documents = data.get("documents")
            requested_documents = body["documents"]
            matches = (
                matches
                and data.get("version") == body["version"]
                and data.get("status") == "draft"
                and data.get("change_summary") == body.get("change_summary")
                and data.get("task_examples") == requested_examples
                and isinstance(returned_documents, list)
                and len(returned_documents) == len(requested_documents)
                and self._unique_uuid_field(returned_documents, "document_id")
                and all(
                    isinstance(returned, dict)
                    and returned.get("label") == " ".join(requested["label"].split())
                    and returned.get("media_type") == requested.get("media_type")
                    and returned.get("order") == index
                    for index, (returned, requested) in enumerate(
                        zip(returned_documents, requested_documents, strict=True)
                    )
                )
                and isinstance(data.get("setup"), dict)
                and data["setup"].get("status") == "awaiting_documents"
            )
        else:
            matches = matches and self._same_uuid(data.get("id"), arguments["guide_id"])
            if "change_summary" in arguments["body"]:
                matches = (
                    matches
                    and data.get("change_summary") == arguments["body"]["change_summary"]
                )
        if not matches:
            return GatewayResult(
                failure=SafeFailure(
                    "workstream_execution_uncertain",
                    status=502,
                    correlation_id=correlation_id,
                )
            )
        return outcome

    async def policy_mutation(
        self,
        name: str,
        bearer: str,
        arguments: dict[str, Any],
        correlation_id: str | None = None,
    ) -> GatewayResult:
        """Dispatch one fixed policy mutation and bind its returned lineage."""
        project_id = arguments["project_id"]
        guide_id = arguments["guide_id"]
        policy_kind = "review" if name == "review_policy_put" else "revision"
        path = (
            f"/api/v1/projects/{quote(project_id, safe='')}/guides/"
            f"{quote(guide_id, safe='')}/{policy_kind}-policy"
        )
        outcome = await self._request(
            "PUT",
            path,
            bearer,
            policy_output_validator(name),
            correlation_id,
            json_body=arguments.get("body", {}),
            idempotency_key=arguments["idempotency_key"],
            if_match=arguments["if_match"],
            expected_status=200,
            mutation=True,
        )
        if outcome.failure is not None:
            return outcome
        data = outcome.data or {}
        lineage_matches = self._policy_lineage_matches(data, arguments["if_match"])
        matches = (
            self._same_uuid(data.get("project_id"), project_id)
            and lineage_matches
            and data.get("semantics_status") == "complete"
            and isinstance(data.get("policy_generation"), int)
            and data["policy_generation"] >= 1
            and isinstance(data.get("policy_hash"), str)
            and re.fullmatch(r"sha256:[0-9a-f]{64}", data["policy_hash"]) is not None
        )
        body = arguments["body"]
        matches = matches and all(data.get(key) == value for key, value in body.items())
        if not matches:
            return GatewayResult(
                failure=SafeFailure(
                    "workstream_execution_uncertain",
                    status=502,
                    correlation_id=correlation_id,
                )
            )
        return outcome

    async def workspace_read(
        self,
        name: str,
        bearer: str,
        arguments: dict[str, Any],
        correlation_id: str | None = None,
    ) -> GatewayResult:
        """Dispatch one fixed contributor/project read with JSON-only exports."""
        path = WORKSPACE_READ_PATHS[name]
        project_id_value = arguments.get("project_id")
        project_id = project_id_value if isinstance(project_id_value, str) else None
        if "{project_id}" in path:
            if project_id is None:  # guarded by the tool schema
                return self._invalid_read_response(correlation_id)
            path = path.format(project_id=quote(project_id, safe=""))
        params = {
            key: str(value)
            for key, value in arguments.items()
            if value is not None and key != "project_id"
        }
        if name in {"contributions_list", "project_contributions_export"}:
            params["format"] = "json"
            if name == "contributions_list" and project_id is not None:
                params["project_id"] = project_id
        elif name.startswith("actor_") and project_id is not None:
            params["project_id"] = project_id
        outcome = await self._request(
            "GET",
            path,
            bearer,
            workspace_read_output_validator(name),
            correlation_id,
            params=params or None,
        )
        if outcome.failure is not None or project_id is None:
            return outcome
        data = outcome.data or {}
        if not self._workspace_project_matches(name, data, project_id):
            return self._invalid_read_response(correlation_id)
        return outcome

    @classmethod
    def _workspace_project_matches(
        cls, name: str, data: dict[str, Any], project_id: str
    ) -> bool:
        candidates: list[dict[str, Any]] = [data]
        items = data.get("items")
        if isinstance(items, list):
            candidates.extend(item for item in items if isinstance(item, dict))
        if name == "active_guide_get":
            candidates.extend(item for item in data.values() if isinstance(item, dict))
        return all(
            "project_id" not in item
            or cls._same_uuid(item["project_id"], project_id)
            for item in candidates
        )

    async def contribution_policy_read(
        self,
        name: str,
        bearer: str,
        arguments: dict[str, Any],
        correlation_id: str | None = None,
    ) -> GatewayResult:
        """Read one fixed contribution-policy projection and bind selectors."""
        project_id = arguments["project_id"]
        base = f"/api/v1/projects/{quote(project_id, safe='')}/contribution-policies"
        if name == "contribution_policies_list":
            path = base
        elif name == "contribution_policy_current_get":
            path = f"{base}/current"
        else:
            path = f"{base}/{quote(arguments['policy_id'], safe='')}"
        params = {
            key: str(value)
            for key, value in arguments.items()
            if value is not None and key not in {"project_id", "policy_id"}
        }
        outcome = await self._request(
            "GET",
            path,
            bearer,
            contribution_policy_output_validator(name),
            correlation_id,
            params=params or None,
        )
        if outcome.failure is not None:
            return outcome
        data = outcome.data or {}
        items = data.get("items") if name == "contribution_policies_list" else [data]
        if not isinstance(items, list) or any(
            not isinstance(item, dict)
            or not self._same_uuid(item.get("project_id"), project_id)
            or (
                "policy_id" in arguments
                and not self._same_uuid(
                    item.get("contribution_policy_id"), arguments["policy_id"]
                )
            )
            or (
                "version_id" in arguments
                and not self._same_uuid(
                    item.get("contribution_policy_version_id"), arguments["version_id"]
                )
            )
            for item in items
        ):
            return self._invalid_read_response(correlation_id)
        if name == "contribution_policies_list" and not self._unique_uuid_field(
            items, "contribution_policy_version_id"
        ):
            return self._invalid_read_response(correlation_id)
        if name == "contribution_policy_current_get":
            published = data.get("current_published_version_id")
            draft = data.get("open_draft_version_id")
            if (published is None and draft is None) or (
                published is not None
                and draft is not None
                and self._same_uuid(published, str(draft))
            ):
                return self._invalid_read_response(correlation_id)
        return outcome

    async def contribution_policy_mutation(
        self,
        name: str,
        bearer: str,
        arguments: dict[str, Any],
        correlation_id: str | None = None,
    ) -> GatewayResult:
        """Mutate one contribution policy and bind its immutable receipt."""
        project_id = arguments["project_id"]
        base = f"/api/v1/projects/{quote(project_id, safe='')}/contribution-policies"
        if name == "contribution_policy_create":
            method, path, expected_status = "POST", f"{base}/drafts", 201
        else:
            policy_id = arguments["policy_id"]
            version_id = arguments["version_id"]
            path = (
                f"{base}/{quote(policy_id, safe='')}/versions/"
                f"{quote(version_id, safe='')}"
            )
            method, expected_status = "PUT", 200
            if name == "contribution_policy_publish":
                method, path = "POST", f"{path}/publication"
            elif name == "contribution_policy_retire":
                method, path = "POST", f"{path}/retirement"
        outcome = await self._request(
            method,
            path,
            bearer,
            contribution_policy_output_validator(name),
            correlation_id,
            json_body=arguments.get("body", {}),
            idempotency_key=arguments["idempotency_key"],
            expected_status=expected_status,
            mutation=True,
        )
        if outcome.failure is not None:
            return outcome
        data = outcome.data or {}
        matches = (
            self._same_uuid(data.get("operation_id"), arguments["idempotency_key"])
            and self._same_uuid(data.get("project_id"), project_id)
        )
        if name != "contribution_policy_create":
            matches = (
                matches
                and self._same_uuid(data.get("contribution_policy_id"), arguments["policy_id"])
                and self._same_uuid(
                    data.get("contribution_policy_version_id"), arguments["version_id"]
                )
            )
        matches = matches and self._contribution_policy_transition_matches(name, data)
        if not matches:
            return GatewayResult(
                failure=SafeFailure(
                    "workstream_execution_uncertain",
                    status=502,
                    correlation_id=correlation_id,
                )
            )
        return outcome

    @classmethod
    def _contribution_policy_transition_matches(
        cls, name: str, data: dict[str, Any]
    ) -> bool:
        version_number = data.get("version_number")
        digest = data.get("request_digest")
        prior_id = data.get("prior_current_version_id")
        prior_number = data.get("prior_current_version_number")
        if (
            not isinstance(version_number, int)
            or isinstance(version_number, bool)
            or version_number < 1
            or not isinstance(digest, str)
            or re.fullmatch(r"sha256:[0-9a-f]{64}", digest) is None
            or (prior_id is None) != (prior_number is None)
            or (
                prior_id is not None
                and (
                    not cls._same_uuid(prior_id, str(prior_id))
                    or not isinstance(prior_number, int)
                    or isinstance(prior_number, bool)
                    or prior_number < 1
                )
            )
        ):
            return False
        from_policy = data.get("from_policy_status")
        from_version = data.get("from_version_status")
        to_policy = data.get("to_policy_status")
        to_version = data.get("to_version_status")
        event = data.get("event_type")
        if name == "contribution_policy_create":
            return event == "draft_created" and from_version is None and to_version == "draft" and (
                (from_policy is None and to_policy == "draft" and prior_id is None)
                or (from_policy == "active" and to_policy == "active" and prior_id is not None)
            )
        consistent_prior = (from_policy == "draft" and prior_id is None) or (
            from_policy == "active" and prior_id is not None
        )
        if name == "contribution_policy_update":
            return (
                event == "draft_updated"
                and consistent_prior
                and from_version == "draft"
                and to_version == "draft"
                and to_policy == from_policy
            )
        if name == "contribution_policy_publish":
            return (
                event == "published"
                and consistent_prior
                and from_version == "draft"
                and to_version == "published"
                and to_policy == "active"
            )
        return (
            event == "retired"
            and from_policy == "active"
            and to_policy == "retired"
            and from_version == "published"
            and to_version == "retired"
            and prior_id is not None
            and cls._same_uuid(prior_id, str(data.get("contribution_policy_version_id")))
            and prior_number == version_number
        )

    async def guide_lifecycle(
        self,
        name: str,
        bearer: str,
        arguments: dict[str, Any],
        correlation_id: str | None = None,
        *,
        upload: bytes | None = None,
    ) -> GatewayResult:
        """Dispatch one fixed guide route and bind returned selectors."""
        method, path_template, expected_status = GUIDE_LIFECYCLE_OPERATIONS[name]
        selectors = set(re.findall(r"{([a-z_]+)}", path_template))
        path = path_template
        for selector in selectors:
            value = arguments.get(selector)
            if not isinstance(value, str):  # guarded by the tool schema
                return self._invalid_read_response(correlation_id)
            path = path.replace(f"{{{selector}}}", quote(value, safe=""))
        if name == "guide_document_content_get":
            return await self._request_binary(
                path,
                bearer,
                correlation_id,
            )
        query = {
            key: str(value)
            for key, value in arguments.items()
            if value is not None
            and key not in selectors
            and key not in {"body", "idempotency_key"}
        }
        mutation = method != "GET"
        outcome = await self._request(
            method,
            path,
            bearer,
            guide_lifecycle_output_validator(name),
            correlation_id,
            json_body=arguments.get("body"),
            params=query or None,
            idempotency_key=arguments.get("idempotency_key"),
            expected_status=expected_status,
            mutation=mutation,
            raw_body=upload,
            content_type=arguments.get("media_type"),
            array_envelope=name
            in {
                "guide_submission_artifact_policies_list",
                "guide_sufficiency_reports_list",
            },
        )
        if outcome.failure is not None:
            return outcome
        data = outcome.data or {}
        if name == "guide_document_upload_authorize":
            body = arguments.get("body") or {}
            expected_upload_path = (
                f"/api/v1/projects/{arguments['project_id']}/guides/{arguments['guide_id']}"
                f"/documents/{arguments['document_id']}/content"
            )
            matches = (
                self._same_uuid(data.get("project_id"), arguments["project_id"])
                and self._same_uuid(data.get("guide_id"), arguments["guide_id"])
                and self._same_uuid(data.get("document_id"), arguments["document_id"])
                and self._same_uuid(data.get("idempotency_key"), arguments["idempotency_key"])
                and data.get("media_type") == body.get("media_type")
                and data.get("byte_count") == body.get("byte_count")
                and data.get("sha256") == body.get("sha256")
                and data.get("token_type") == "GuideDocumentUpload"
                and data.get("upload_path") == expected_upload_path
            )
        else:
            matches = self._guide_lifecycle_response_matches(name, data, arguments)
        if matches:
            return outcome
        return GatewayResult(
            failure=SafeFailure(
                "workstream_execution_uncertain" if mutation else "invalid_api_response",
                status=502,
                correlation_id=outcome.correlation_id or correlation_id,
            )
        )

    async def _request_binary(
        self,
        path: str,
        bearer: str,
        correlation_id: str | None,
    ) -> GatewayResult:
        request_id = correlation_id or str(uuid4())
        try:
            async with asyncio.timeout(self._settings.document_timeout_seconds):
                async with self._slots:
                    async with self._client.stream(
                        "GET",
                        path,
                        headers={
                            "Authorization": bearer,
                            "Accept": ", ".join(GUIDE_DOCUMENT_MEDIA_TYPES),
                            "Accept-Encoding": "identity",
                            "X-Request-ID": request_id,
                        },
                        timeout=self._settings.document_timeout_seconds,
                    ) as response:
                        body = await self._bounded_body(
                            response, max_bytes=self._settings.max_document_bytes
                        )
                        response_id = self._correlation_id(response, request_id)
                        if response.status_code != 200:
                            return GatewayResult(
                                failure=self._api_failure(
                                    response.status_code,
                                    body,
                                    response_id,
                                )
                            )
                        media_type = (
                            response.headers.get("content-type", "")
                            .split(";", 1)[0]
                            .strip()
                            .lower()
                        )
                        if media_type not in GUIDE_DOCUMENT_MEDIA_TYPES or not body:
                            return self._invalid_read_response(response_id)
                        return GatewayResult(
                            data={
                                "media_type": media_type,
                                "content_base64": base64.b64encode(body).decode("ascii"),
                                "byte_count": len(body),
                                "sha256": f"sha256:{hashlib.sha256(body).hexdigest()}",
                            },
                            correlation_id=response_id,
                        )
        except asyncio.CancelledError:
            raise
        except TimeoutError:
            return GatewayResult(
                failure=SafeFailure("workstream_timeout", status=504, retryable=True)
            )
        except ResponseTooLarge:
            return GatewayResult(
                failure=SafeFailure("workstream_response_too_large", status=502)
            )
        except httpx.HTTPError:
            return GatewayResult(
                failure=SafeFailure("workstream_unavailable", status=502, retryable=True)
            )
        except Exception:  # pragma: no cover
            return GatewayResult(failure=SafeFailure("adapter_internal_error", status=500))

    @classmethod
    def _guide_lifecycle_response_matches(
        cls,
        name: str,
        data: dict[str, Any],
        arguments: dict[str, Any],
    ) -> bool:
        """Bind only authoritative response fields for one fixed guide route."""

        def matches(
            record: object, field: str, argument: str | None = None
        ) -> bool:
            argument = argument or field
            return (
                isinstance(record, dict)
                and argument in arguments
                and cls._same_uuid(record.get(field), arguments[argument])
            )

        if name == "project_guides_list":
            return True
        if name == "project_guide_get":
            guide = data.get("guide")
            return matches(guide, "project_id") and matches(guide, "guide_id")
        if name == "guide_activate":
            command = data.get("command")
            target = command.get("target") if isinstance(command, dict) else None
            proposal = target.get("proposal") if isinstance(target, dict) else None
            return (
                matches(proposal, "project_id")
                and matches(proposal, "guide_id")
            )
        if name in {
            "guide_activation_readiness_get",
            "guide_effective_submission_artifact_policy_get",
            "guide_pre_submit_checker_policy_get",
            "guide_setup_latest_get",
        }:
            return matches(data, "project_id") and matches(data, "guide_id")
        # Initial dispatch receipts intentionally expose no project/guide selectors.
        # The fixed route carries those selectors; the closed output schema validates
        # the operation/run identities without inventing a supplemental lookup.
        if name == "guide_assistance_request":
            return True
        if name in {"guide_proposal_correct", "guide_pre_submission_approve"}:
            return True
        if name == "guide_correction_dispatch":
            return matches(data, "correction_operation_id")
        if name == "guide_proposal_get":
            target = data.get("target")
            return (
                matches(target, "project_id")
                and matches(target, "guide_id")
                and matches(target, "compilation_id")
            )
        if name in {
            "guide_post_policy_get",
            "guide_post_policy_approve",
            "guide_post_policy_correct",
        }:
            target = data.get("target")
            proposal = target.get("proposal") if isinstance(target, dict) else None
            return (
                matches(target, "policy_id")
                and matches(proposal, "project_id")
                and matches(proposal, "guide_id")
                and matches(proposal, "compilation_id")
            )
        if name in {
            "guide_submission_artifact_policies_list",
            "guide_submission_artifact_policy_get",
        }:
            records = data.get("items") if name.endswith("policies_list") else [data]
            if not isinstance(records, list):
                return False
            return all(
                matches(record, "project_id")
                and matches(record, "guide_id")
                and (
                    "policy_id" not in arguments
                    or matches(record, "id", "policy_id")
                )
                for record in records
            )
        if name.startswith("guide_sufficiency"):
            records = data.get("items") if name.endswith("reports_list") else [data]
            if not isinstance(records, list):
                return False
            return all(
                matches(record, "project_id")
                and matches(record, "guide_id")
                and (
                    "report_id" not in arguments
                    or matches(record, "id", "report_id")
                )
                for record in records
            )
        return False

    async def task_execution_operation(
        self,
        name: str,
        bearer: str,
        arguments: dict[str, Any],
        correlation_id: str | None = None,
        *,
        upload: bytes | None = None,
    ) -> GatewayResult:
        """Dispatch one fixed task, preparation or submission operation."""
        method, path_template, expected_status = TASK_EXECUTION_OPERATIONS[name]
        selectors = set(re.findall(r"{([a-z_]+)}", path_template))
        path = path_template
        for selector in selectors:
            value = arguments.get(selector)
            if not isinstance(value, str):  # guarded by the tool schema
                return self._invalid_read_response(correlation_id)
            path = path.replace(f"{{{selector}}}", quote(value, safe=""))
        if name in {"task_guide_document_content_get", "project_contributor_guide_document_get"}:
            return await self._request_binary(path, bearer, correlation_id)

        excluded = {
            *selectors,
            "body",
            "assignment_id",
            "idempotency_key",
            "byte_count",
            "sha256",
            "feedback",
            "finding_responses",
        }
        if name == "submission_operation_get":
            excluded.remove("idempotency_key")
        params = {
            key: str(value)
            for key, value in arguments.items()
            if value is not None and key not in excluded
        }
        json_body = arguments.get("body")
        if name == "submission_upload_authorize":
            json_body = {
                "assignment_id": arguments["assignment_id"],
                "byte_count": arguments["byte_count"],
                "sha256": arguments["sha256"],
                "feedback": arguments.get("feedback"),
            }
            if "finding_responses" in arguments:
                json_body["finding_responses"] = arguments["finding_responses"]

        mutation = name in _TASK_EXECUTION_MUTATIONS
        validator = (
            task_execution_api_output_validator(name)
            if name == "submission_upload_authorize"
            else task_execution_output_validator(name)
        )
        outcome = await self._request(
            method,
            path,
            bearer,
            validator,
            correlation_id,
            json_body=json_body,
            params=params or None,
            idempotency_key=arguments.get("idempotency_key") if mutation else None,
            expected_status=expected_status,
            mutation=mutation,
        )
        if outcome.failure is not None:
            return outcome
        if not self._task_execution_response_matches(name, outcome.data or {}, arguments):
            return GatewayResult(
                failure=SafeFailure(
                    "workstream_execution_uncertain" if mutation else "invalid_api_response",
                    status=502,
                    correlation_id=outcome.correlation_id or correlation_id,
                )
            )
        if name == "submission_upload_authorize":
            descriptor = self._build_upload_descriptor(outcome.data or {}, arguments)
            try:
                task_execution_output_validator(name).validate(descriptor)
            except ValidationError:
                return GatewayResult(
                    failure=SafeFailure(
                        "workstream_execution_uncertain",
                        status=502,
                        correlation_id=outcome.correlation_id or correlation_id,
                    )
                )
            return GatewayResult(data=descriptor, correlation_id=outcome.correlation_id)
        return outcome

    def _build_upload_descriptor(
        self, data: dict[str, Any], arguments: dict[str, Any]
    ) -> dict[str, Any]:
        """Compose the closed public upload descriptor from validated backend facts."""
        public_origin = self._settings.public_api_url or self._settings.api_url
        task_id = str(data["task_id"])
        assignment_id = str(data["assignment_id"])
        idempotency_key = str(data["idempotency_key"])
        byte_count = int(data["byte_count"])
        headers: dict[str, str] = {
            "Authorization": f"SubmissionUpload {data['upload_token']}",
            "Content-Type": "application/zip",
            "Content-Length": str(byte_count),
            "Idempotency-Key": idempotency_key,
            "X-Task-Assignment-Id": assignment_id,
        }
        feedback = data.get("feedback")
        if isinstance(feedback, str):
            headers["X-Submission-Feedback"] = feedback
        return {
            "status": "upload_authorized",
            "authorization_id": str(data["authorization_id"]),
            "generation": int(data["generation"]),
            "expires_at": str(data["expires_at"]),
            "byte_count": byte_count,
            "sha256": str(data["sha256"]),
            "upload": {
                "method": "POST",
                "url": f"{public_origin}/api/v1/tasks/{task_id}/submissions",
                "headers": headers,
            },
            "recovery": {
                "tool": "workstream_submission_operation_get",
                "arguments": {
                    "task_id": task_id,
                    "idempotency_key": idempotency_key,
                },
            },
        }

    @classmethod
    def _task_execution_response_matches(
        cls, name: str, data: dict[str, Any], arguments: dict[str, Any]
    ) -> bool:
        task_id = arguments.get("task_id")
        project_id = arguments.get("project_id")
        if name in {"submission_get", "management_submission_get"}:
            return cls._same_uuid(data.get("id"), arguments["submission_id"])
        if name == "project_contributor_guide_get":
            return isinstance(project_id, str) and cls._same_uuid(
                data.get("project_id"), project_id,
            )
        if name == "task_assignment_get":
            assignment = data.get("assignment")
            assignment_id = arguments.get("assignment_id")
            return (
                isinstance(assignment, dict)
                and isinstance(assignment_id, str)
                and cls._same_uuid(assignment.get("assignment_id"), assignment_id)
            )
        if not isinstance(task_id, str):
            return False
        if project_id is not None and not isinstance(project_id, str):
            return False
        if name == "submission_operation_get":
            selector = "operation_id" if "operation_id" in arguments else "idempotency_key"
            return cls._fields_match(data, {"task_id": task_id, selector: arguments[selector]})
        if name == "task_get":
            terms = data.get("compensation")
            return (
                cls._same_uuid(data.get("task_id"), task_id)
                and isinstance(terms, dict)
                and data.get("task_size") in ("small", "medium", "large")
                and data["task_size"] == terms.get("task_size")
            )
        if name == "task_submission_requirements_get":
            return cls._same_uuid(data.get("task_id"), task_id)
        if name in {"task_claim", "task_skip"}:
            task = data.get("task")
            assignment = data.get("assignment")
            return (
                isinstance(task, dict)
                and isinstance(assignment, dict)
                and cls._same_uuid(task.get("id"), task_id)
                and cls._same_uuid(assignment.get("task_id"), task_id)
            )
        if name in {"task_work_context_get", "management_task_work_context_get"}:
            task = data.get("task")
            project = data.get("project")
            if name == "task_work_context_get":
                if not isinstance(task, dict):
                    return False
                terms = task.get("compensation")
                if (not isinstance(terms, dict)
                        or task.get("task_size") not in ("small", "medium", "large")
                        or task["task_size"] != terms.get("task_size")):
                    return False
            return (
                isinstance(task, dict)
                and cls._same_uuid(task.get("task_id"), task_id)
                and (
                    project_id is None
                    or (
                        isinstance(project, dict)
                        and cls._same_uuid(project.get("id"), project_id)
                        and cls._same_uuid(task.get("project_id"), project_id)
                    )
                )
            )
        if name == "submission_upload_authorize":
            token = data.get("upload_token")
            expected_path = f"/api/v1/tasks/{task_id}/submissions"
            return (
                cls._fields_match(
                    data,
                    {
                        "task_id": task_id,
                        "assignment_id": arguments["assignment_id"],
                        "idempotency_key": arguments["idempotency_key"],
                    },
                )
                and type(data.get("byte_count")) is int
                and data.get("byte_count") == arguments["byte_count"]
                and data.get("sha256") == arguments["sha256"]
                and data.get("feedback") == arguments.get("feedback")
                and data.get("token_type") == "SubmissionUpload"
                and isinstance(token, str)
                and _UPLOAD_TOKEN_RE.fullmatch(token) is not None
                and data.get("upload_path") == expected_path
            )
        if name in {"task_submissions_list", "management_task_submissions_list"}:
            return cls._items_match(data, {"task_id": task_id}, unique="id")
        if name == "management_task_submission_requirements_get":
            if not isinstance(project_id, str):
                return False
            return cls._fields_match(
                data,
                {"task_id": task_id, "project_id": project_id},
            )
        return False

    async def task_operation(
        self,
        name: str,
        bearer: str,
        arguments: dict[str, Any],
        correlation_id: str | None = None,
        *,
        upload: bytes | None = None,
    ) -> GatewayResult:
        """Dispatch one fixed management, import, audit or model operation."""
        method, path_template, expected_status = TASK_OPERATIONS[name]
        selectors = set(re.findall(r"{([a-z_]+)}", path_template))
        path = path_template
        for selector in selectors:
            value = arguments.get(selector)
            if not isinstance(value, str):
                return self._invalid_read_response(correlation_id)
            path = path.replace(f"{{{selector}}}", quote(value, safe=""))

        if name == "task_import_source_content_get":
            return await self._request_import_source_content(path, bearer, correlation_id)

        params = {
            key: str(value)
            for key, value in arguments.items()
            if value is not None
            and key not in selectors
            and key not in {"body", "idempotency_key", "if_match"}
        }
        mutation = name in _TASK_OPERATION_MUTATIONS
        outcome = await self._request(
            method,
            path,
            bearer,
            task_operation_output_validator(name),
            correlation_id,
            json_body=arguments.get("body"),
            params=params or None,
            idempotency_key=arguments.get("idempotency_key"),
            if_match=arguments.get("if_match"),
            expected_status=expected_status,
            mutation=mutation,
            raw_body=upload,
        )
        if outcome.failure is not None:
            return outcome
        if self._task_operation_response_matches(name, outcome.data or {}, arguments, upload):
            return outcome
        return GatewayResult(
            failure=SafeFailure(
                "workstream_execution_uncertain" if mutation else "invalid_api_response",
                status=502,
                correlation_id=outcome.correlation_id or correlation_id,
            )
        )

    async def _request_import_source_content(
        self,
        path: str,
        bearer: str,
        correlation_id: str | None,
    ) -> GatewayResult:
        request_id = correlation_id or str(uuid4())
        try:
            async with asyncio.timeout(self._settings.total_timeout_seconds):
                async with self._slots:
                    async with self._client.stream(
                        "GET",
                        path,
                        headers={
                            "Authorization": bearer,
                            "Accept": "application/json",
                            "Accept-Encoding": "identity",
                            "X-Request-ID": request_id,
                        },
                    ) as response:
                        body = await self._bounded_body(
                            response,
                            max_bytes=TASK_IMPORT_SOURCE_MAX_BYTES,
                        )
                        response_id = self._correlation_id(response, request_id)
                        if response.status_code != 200:
                            return GatewayResult(
                                failure=self._api_failure(
                                    response.status_code,
                                    body,
                                    response_id,
                                )
                            )
                        media_type = (
                            response.headers.get("content-type", "")
                            .split(";", 1)[0]
                            .strip()
                            .lower()
                        )
                        if media_type != "application/json" or not body:
                            return self._invalid_read_response(response_id)
                        data = {
                            "media_type": media_type,
                            "content_base64": base64.b64encode(body).decode("ascii"),
                            "byte_count": len(body),
                            "sha256": f"sha256:{hashlib.sha256(body).hexdigest()}",
                        }
                        task_operation_output_validator(
                            "task_import_source_content_get"
                        ).validate(data)
                        return GatewayResult(data=data, correlation_id=response_id)
        except asyncio.CancelledError:
            raise
        except TimeoutError:
            return GatewayResult(
                failure=SafeFailure("workstream_timeout", status=504, retryable=True)
            )
        except ResponseTooLarge:
            return GatewayResult(
                failure=SafeFailure("workstream_response_too_large", status=502)
            )
        except httpx.HTTPError:
            return GatewayResult(
                failure=SafeFailure("workstream_unavailable", status=502, retryable=True)
            )
        except ValidationError:  # pragma: no cover - static schema is checked at startup
            return GatewayResult(failure=SafeFailure("adapter_internal_error", status=500))
        except Exception:  # pragma: no cover - defensive transport boundary
            return GatewayResult(failure=SafeFailure("adapter_internal_error", status=500))

    @classmethod
    def _task_operation_response_matches(
        cls,
        name: str,
        data: dict[str, Any],
        arguments: dict[str, Any],
        upload: bytes | None,
    ) -> bool:
        project_id = cast(str, arguments.get("project_id"))
        task_id = cast(str, arguments.get("task_id"))
        batch_id = cast(str, arguments.get("batch_id"))
        source_id = cast(str | None, arguments.get("source_id"))
        if name == "projects_list":
            return cls._unique_uuid_field(data.get("items"), "project_id")
        if name == "service_actor_create":
            return cls._payload_contains(
                data.get("service_identity"),
                arguments["body"]["service_identity"],
            )
        if name == "task_import_batch_create":
            tasks = arguments.get("body", {}).get("tasks")
            return (
                isinstance(tasks, list)
                and cls._same_uuid(data.get("project_id"), project_id)
                and data.get("row_count") == len(tasks)
            )
        if name in {"management_tasks_list", "operational_tasks_list"}:
            return cls._same_uuid(data.get("project_id"), project_id) and cls._items_match(
                data, {"project_id": project_id}, unique="task_id"
            )
        if name == "management_task_create":
            body = arguments.get("body")
            if not isinstance(body, dict):
                return False
            size = body.get("task_size", "small")
            size_matches = data.get("task_size") == size
            return (
                size in ("small", "medium", "large") and size_matches
                and cls._same_uuid(data.get("project_id"), project_id)
            )
        if name == "task_import_batch_publish":
            return cls._fields_match(
                data, {"project_id": project_id, "batch_id": batch_id}
            )
        if name == "task_import_batch_get":
            creation = data.get("creation")
            return isinstance(creation, dict) and cls._fields_match(
                creation, {"project_id": project_id, "batch_id": batch_id}
            )
        if name == "management_task_get":
            return cls._fields_match(data, {"project_id": project_id, "task_id": task_id})
        if name in {"management_task_edit_draft", "management_task_publish"}:
            return cls._fields_match(data, {"project_id": project_id, "id": task_id})
        if name in {
            "management_task_locked_context_get",
            "operational_task_locked_context_get",
            "audit_task_locked_context_get",
        }:
            return cls._fields_match(data, {"project_id": project_id, "task_id": task_id})
        if name == "task_revision_context_repair":
            body = arguments["body"]
            predecessor_id = body.get("parent_preparation_id")
            return (
                predecessor_id is None
                or cls._same_uuid(data.get("predecessor_preparation_id"), predecessor_id)
            )
        if name == "audit_task_evidence_get":
            return cls._fields_match(data, {"project_id": project_id, "task_id": task_id})
        if name in {
            "project_model_profile_provision",
            "project_model_budget_configure",
        }:
            spec = data.get("spec")
            return isinstance(spec, dict) and cls._same_uuid(spec.get("project_id"), project_id)
        if name == "project_model_usage_effect_get":
            return cls._fields_match(
                data, {"project_id": project_id, "effect_id": arguments["effect_id"]}
            )
        if name == "project_model_recovery_child_create":
            body = arguments["body"]
            slot_matches = cls._payload_contains(data.get("slot_key"), body.get("slot"))
            digest_matches = data.get("request_sha256") == body.get("request_sha256")
            return bool(slot_matches and digest_matches)
        if name == "task_import_source_get":
            expected: dict[str, str] = {"project_id": project_id}
            if source_id is not None:
                expected["source_id"] = source_id
            return cls._fields_match(data, expected)
        return False

    async def checker_artifact_operation(
        self,
        name: str,
        bearer: str,
        arguments: dict[str, Any],
        correlation_id: str | None = None,
    ) -> GatewayResult:
        """Dispatch one reviewed checker or artifact operation."""
        method, path_template, expected_status = CHECKER_ARTIFACT_OPERATIONS[name]
        path = path_template
        consumed: set[str] = set()
        for key in (
            "project_id",
            "submission_id",
            "checker_run_id",
            "source_run_id",
            "event_id",
            "registry_entry_id",
            "content_id",
            "replica_id",
            "verification_job_id",
            "recovery_attempt_id",
        ):
            marker = "{" + key + "}"
            if marker in path:
                path = path.replace(marker, quote(arguments[key], safe=""))
                consumed.add(key)
        params = {
            key: str(value)
            for key, value in arguments.items()
            if value is not None
            and key not in consumed
            and key not in {"body", "idempotency_key"}
        }
        mutation = name in _CHECKER_ARTIFACT_MUTATIONS
        outcome = await self._request(
            method,
            path,
            bearer,
            checker_artifact_output_validator(name),
            correlation_id,
            json_body=arguments.get("body"),
            params=params or None,
            idempotency_key=arguments.get("idempotency_key"),
            expected_status=expected_status,
            mutation=mutation,
        )
        if outcome.failure is not None:
            return outcome
        if not self._checker_artifact_response_matches(name, outcome.data or {}, arguments):
            return GatewayResult(
                failure=SafeFailure(
                    "workstream_execution_uncertain" if mutation else "invalid_api_response",
                    status=502,
                    correlation_id=outcome.correlation_id or correlation_id,
                )
            )
        return outcome

    @classmethod
    def _checker_artifact_response_matches(
        cls, name: str, data: dict[str, Any], arguments: dict[str, Any]
    ) -> bool:
        if name in {"submission_checker_runs_list", "project_checker_runs_list"}:
            return cls._items_match(
                data, {"submission_id": arguments["submission_id"]}, unique="id"
            )
        if name in {"submission_checker_runs_get", "project_checker_runs_get"}:
            return cls._fields_match(
                data,
                {
                    "id": arguments["checker_run_id"],
                    "submission_id": arguments["submission_id"],
                },
            )
        if name == "checker_retry_sources_list":
            return cls._same_uuid(
                data.get("project_id"), arguments["project_id"]
            ) and cls._items_match(
                data,
                {"project_id": arguments["project_id"]},
                unique="source_run_id",
                nested="source",
            )
        if name == "checker_runs_retry":
            source = data.get("source")
            return isinstance(source, dict) and cls._fields_match(
                source,
                {
                    "project_id": arguments["project_id"],
                    "source_run_id": arguments["source_run_id"],
                },
            )
        if name == "post_submit_deliveries_list":
            return cls._same_uuid(
                data.get("project_id"), arguments["project_id"]
            ) and cls._items_match(
                data, {"project_id": arguments["project_id"]}, unique="event_id"
            )
        if name == "post_submit_deliveries_reconcile":
            source = data.get("source")
            successor = data.get("successor")
            abandoning = arguments["body"].get("action") == "abandon_unknown"
            if not isinstance(successor, dict):
                return False
            if (successor.get("classification") == "unresolved") != abandoning:
                return False
            return isinstance(source, dict) and cls._fields_match(
                source,
                {
                    "project_id": arguments["project_id"],
                    "event_id": arguments["event_id"],
                },
            )
        if name == "checker_registry_read":
            return cls._same_uuid(data.get("registry_entry_id"), arguments["registry_entry_id"])
        if name == "checker_registry_register":
            body = arguments["body"]
            return cls._same_uuid(
                data.get("registration_operation_id"), arguments["idempotency_key"]
            ) and cls._payload_contains(data, body)
        if name == "artifact_bindings_list":
            return cls._items_match(
                data,
                {
                    "resource_type": arguments["resource_type"],
                    "resource_id": arguments["resource_id"],
                },
                unique="id",
            )
        if name == "artifact_replicas_list":
            return cls._items_match(data, {"content_id": arguments["content_id"]}, unique="id")
        if name == "artifact_receipts_list":
            return cls._items_match(data, {"replica_id": arguments["replica_id"]}, unique="id")
        if name == "artifact_verification_job_get":
            return cls._same_uuid(data.get("id"), arguments["verification_job_id"])
        if name == "artifact_verification_job_retry":
            return cls._same_uuid(
                data.get("source_verification_job_id"), arguments["verification_job_id"]
            )
        if name == "artifact_recovery_attempt_get":
            return cls._same_uuid(data.get("id"), arguments["recovery_attempt_id"])
        if name == "artifact_admission_usage_get":
            return cls._admission_items_match(data, arguments)
        if name == "artifact_audit_events_list":
            return cls._items_match(
                data,
                {
                    "entity_type": arguments["resource_type"],
                    "entity_id": arguments["resource_id"],
                },
                unique="id",
            )
        return False

    @classmethod
    def _payload_contains(cls, actual: object, expected: object) -> bool:
        if isinstance(expected, dict):
            return isinstance(actual, dict) and all(
                key in actual and cls._payload_contains(actual[key], value)
                for key, value in expected.items()
            )
        return actual == expected

    @classmethod
    def _fields_match(cls, item: dict[str, Any], expected: dict[str, str]) -> bool:
        return all(
            item.get(key) == value
            if key in {"resource_type", "entity_type"}
            else cls._same_uuid(item.get(key), value)
            for key, value in expected.items()
        )

    @classmethod
    def _items_match(
        cls,
        data: dict[str, Any],
        expected: dict[str, str],
        *,
        unique: str,
        nested: str | None = None,
    ) -> bool:
        items = data.get("items")
        if not isinstance(items, list):
            return False
        selected: list[dict[str, Any]] = []
        for item in items:
            if not isinstance(item, dict):
                return False
            candidate = item.get(nested) if nested is not None else item
            if not isinstance(candidate, dict) or not cls._fields_match(candidate, expected):
                return False
            selected.append(candidate)
        return cls._unique_uuid_field(selected, unique)

    @classmethod
    def _admission_items_match(
        cls, data: dict[str, Any], arguments: dict[str, Any]
    ) -> bool:
        items = data.get("items")
        if not isinstance(items, list):
            return False
        expected = {
            "project": arguments["project_id"],
            **({"task": arguments["task_id"]} if "task_id" in arguments else {}),
        }
        seen: set[tuple[str, str]] = set()
        for item in items:
            if not isinstance(item, dict):
                return False
            scope_type = item.get("scope_type")
            scope_id = item.get("scope_id")
            if not isinstance(scope_type, str) or not isinstance(scope_id, str):
                return False
            if scope_type in expected and not cls._same_uuid(scope_id, expected[scope_type]):
                return False
            if scope_type not in {"deployment", *expected}:
                return False
            selector = (scope_type, scope_id)
            if selector in seen:
                return False
            seen.add(selector)
        return True

    @classmethod
    def _policy_lineage_matches(cls, data: dict[str, Any], selector: str) -> bool:
        """Bind a successful immutable policy response to its requested predecessor."""
        if selector == '"no-current-policy"':
            return data.get("policy_generation") == 1 and data.get(
                "supersedes_policy_id"
            ) is None
        match = re.fullmatch(
            r'"([0-9a-fA-F-]{36})\.([1-9][0-9]*)\.([0-9a-f]{64})"', selector
        )
        if match is None:
            return False
        predecessor_id, generation, _ = match.groups()
        return cls._same_uuid(data.get("supersedes_policy_id"), predecessor_id) and data.get(
            "policy_generation"
        ) == int(generation) + 1

    @staticmethod
    def _is_uuid(candidate: object) -> bool:
        try:
            UUID(str(candidate))
            return True
        except (TypeError, ValueError):
            return False

    @staticmethod
    def _same_uuid(candidate: object, expected: str) -> bool:
        try:
            return UUID(str(candidate)) == UUID(expected)
        except (TypeError, ValueError):
            return False

    @classmethod
    def _unique_uuid_field(cls, items: object, field: str) -> bool:
        if not isinstance(items, list):
            return False
        identifiers: set[UUID] = set()
        for item in items:
            if not isinstance(item, dict):
                return False
            try:
                identifier = UUID(str(item[field]))
            except (KeyError, TypeError, ValueError):
                return False
            if identifier in identifiers:
                return False
            identifiers.add(identifier)
        return True

    @staticmethod
    def _valid_grant_observation(grant: dict[str, Any]) -> bool:
        snapshot = grant.get("qualification_snapshot")
        if not isinstance(snapshot, dict) or snapshot.get("requested_role") != grant.get("role"):
            return False
        if any(
            "://" in reference
            for key in ("external_expertise_refs",)
            for reference in snapshot.get(key, [])
            if isinstance(reference, str)
        ):
            return False
        for key in ("skills_snapshot", "reputation_snapshot"):
            evidence = snapshot.get(key)
            if not isinstance(evidence, dict):
                return False
            availability = evidence.get("availability")
            references = evidence.get("reference_ids")
            reason = evidence.get("unavailable_reason")
            if not isinstance(references, list) or any(
                not isinstance(reference, str) or "://" in reference
                for reference in references
            ):
                return False
            if availability == "available":
                if not references or reason is not None:
                    return False
            elif availability == "unavailable":
                if references or reason not in {
                    "not_collected",
                    "source_unavailable",
                    "no_record",
                }:
                    return False
            else:
                return False
        return True

    @staticmethod
    def _invalid_read_response(correlation_id: str | None) -> GatewayResult:
        return GatewayResult(
            failure=SafeFailure(
                "invalid_api_response",
                status=502,
                correlation_id=correlation_id,
            )
        )

    async def _request(
        self,
        method: str,
        path: str,
        bearer: str,
        output_validator: Draft202012Validator,
        correlation_id: str | None,
        *,
        json_body: dict[str, Any] | None = None,
        params: dict[str, str] | None = None,
        idempotency_key: str | None = None,
        if_match: str | None = None,
        expected_status: int = 200,
        expected_payload: dict[str, Any] | None = None,
        expected_resource_id: str | None = None,
        mutation: bool = False,
        raw_body: bytes | None = None,
        content_type: str | None = None,
        array_envelope: bool = False,
        operation_timeout_seconds: float | None = None,
        extra_headers: dict[str, str] | None = None,
        submission_upload: bool = False,
    ) -> GatewayResult:
        request_id = correlation_id or str(uuid4())
        operation_timeout = operation_timeout_seconds or self._settings.total_timeout_seconds
        try:
            async with asyncio.timeout(operation_timeout):
                async with self._slots:
                    headers = {
                        "Authorization": bearer,
                        "Accept": "application/json",
                        "Accept-Encoding": "identity",
                        "X-Request-ID": request_id,
                    }
                    if idempotency_key is not None:
                        headers["Idempotency-Key"] = idempotency_key
                    if if_match is not None:
                        headers["If-Match"] = if_match
                    if content_type is not None:
                        headers["Content-Type"] = content_type
                    if extra_headers is not None:
                        headers.update(extra_headers)
                    async with self._client.stream(
                        method,
                        path,
                        headers=headers,
                        json=json_body if raw_body is None else None,
                        content=raw_body,
                        params=params,
                        timeout=(
                            operation_timeout_seconds
                            if operation_timeout_seconds is not None
                            else httpx.USE_CLIENT_DEFAULT
                        ),
                    ) as response:
                        body = await self._bounded_body(response)
                        correlation_id = self._correlation_id(response, request_id)
                        media_type = (
                            response.headers.get("content-type", "")
                            .split(";", 1)[0]
                            .strip()
                            .lower()
                        )
                        if response.status_code != expected_status:
                            failure = self._api_failure(response.status_code, body, correlation_id)
                            # Proxy errors and unexpected successes cannot prove rollback.
                            if mutation and (
                                response.status_code < 400 or response.status_code >= 500
                            ):
                                failure = SafeFailure(
                                    "workstream_execution_uncertain",
                                    status=response.status_code,
                                    code=failure.code,
                                    correlation_id=correlation_id,
                                )
                            if submission_upload and (
                                400 <= response.status_code < 500 or response.status_code == 503
                                or response.status_code == 504 and media_type == "application/json"
                            ):
                                failure = self._submission_failure(failure, body, output_validator)
                            return GatewayResult(failure=failure)
                        if media_type != "application/json":
                            return GatewayResult(
                                failure=SafeFailure(
                                    (
                                        "workstream_execution_uncertain"
                                        if mutation
                                        else "invalid_api_response"
                                    ),
                                    status=502,
                                    correlation_id=correlation_id,
                                )
                            )
                        try:
                            decoded = json.loads(body)
                            payload: dict[str, Any]
                            if array_envelope and isinstance(decoded, list):
                                payload = {"items": decoded}
                            elif isinstance(decoded, dict):
                                payload = decoded
                            else:
                                raise ValueError
                            output_validator.validate(payload)
                        except (ValueError, RecursionError, ValidationError):
                            return GatewayResult(
                                failure=SafeFailure(
                                    (
                                        "workstream_execution_uncertain"
                                        if mutation
                                        else "invalid_api_response"
                                    ),
                                    status=502,
                                    correlation_id=correlation_id,
                                )
                            )
                        if expected_payload is not None and any(
                            payload.get(key) != value for key, value in expected_payload.items()
                        ):
                            return GatewayResult(
                                failure=SafeFailure(
                                    "workstream_execution_uncertain",
                                    status=502,
                                    correlation_id=correlation_id,
                                )
                            )
                        if expected_resource_id is not None:
                            try:
                                resource_matches = UUID(payload["resource_id"]) == UUID(
                                    expected_resource_id
                                )
                            except (KeyError, TypeError, ValueError):
                                resource_matches = False
                            if not resource_matches:
                                return GatewayResult(
                                    failure=SafeFailure(
                                        "workstream_execution_uncertain",
                                        status=502,
                                        correlation_id=correlation_id,
                                    )
                                )
                        return GatewayResult(
                            data=payload,
                            correlation_id=correlation_id,
                            etag=self._etag(response),
                        )
        except asyncio.CancelledError:
            raise
        except TimeoutError:
            if mutation:
                return GatewayResult(
                    failure=SafeFailure(
                        "workstream_execution_uncertain",
                        status=504,
                        correlation_id=request_id,
                    )
                )
            return GatewayResult(
                failure=SafeFailure("workstream_timeout", status=504, retryable=True)
            )
        except httpx.TimeoutException:
            if mutation:
                return GatewayResult(
                    failure=SafeFailure(
                        "workstream_execution_uncertain",
                        status=504,
                        correlation_id=request_id,
                    )
                )
            return GatewayResult(
                failure=SafeFailure("workstream_timeout", status=504, retryable=True)
            )
        except ResponseTooLarge:
            if mutation:
                return GatewayResult(
                    failure=SafeFailure(
                        "workstream_execution_uncertain",
                        status=502,
                        correlation_id=request_id,
                    )
                )
            return GatewayResult(failure=SafeFailure("workstream_response_too_large", status=502))
        except httpx.HTTPError:
            if mutation:
                return GatewayResult(
                    failure=SafeFailure(
                        "workstream_execution_uncertain",
                        status=502,
                        correlation_id=request_id,
                    )
                )
            return GatewayResult(
                failure=SafeFailure("workstream_unavailable", status=502, retryable=True)
            )
        except Exception:  # pragma: no cover
            return GatewayResult(failure=SafeFailure("adapter_internal_error", status=500))

    async def _bounded_body(
        self, response: httpx.Response, *, max_bytes: int | None = None
    ) -> bytes:
        byte_limit = max_bytes or self._settings.max_response_bytes
        content_encoding = response.headers.get("content-encoding", "identity").lower()
        if content_encoding != "identity":
            raise ResponseTooLarge
        content_length = response.headers.get("content-length")
        if content_length is not None:
            try:
                if int(content_length) > byte_limit:
                    raise ResponseTooLarge
            except ValueError:
                pass
        if response.is_stream_consumed:
            if len(response.content) > byte_limit:
                raise ResponseTooLarge
            return response.content
        body = bytearray()
        async for chunk in response.aiter_raw():
            body.extend(chunk)
            if len(body) > byte_limit:
                raise ResponseTooLarge
        return bytes(body)

    @staticmethod
    def _etag(response: httpx.Response) -> str | None:
        raw = response.headers.get("etag")
        if isinstance(raw, str) and 0 < len(raw) <= 128 and raw.isprintable():
            return raw
        return None

    @staticmethod
    def _correlation_id(response: httpx.Response, fallback: str) -> str:
        for name in _CORRELATION_HEADERS:
            value = response.headers.get(name)
            if value and _SAFE_VALUE.fullmatch(value):
                return str(value)
        return fallback

    @staticmethod
    def _submission_failure(
        failure: SafeFailure, body: bytes, validator: Draft202012Validator,
    ) -> SafeFailure:
        """Expose only the contributor-safe error fields of the raw ZIP route."""
        def unique_fields(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
            """Refuse duplicate fields when validating a terminal response."""
            value = dict(pairs)
            if len(value) != len(pairs):
                raise ValueError("duplicate timeout response field")
            return value

        try:
            decoded = json.loads(
                body, object_pairs_hook=unique_fields if failure.status == 504 else None,
            )
            error = decoded["error"]
            if not isinstance(error, dict):
                return failure
            code = error.get("code")
            if not isinstance(code, str):
                return failure
            if failure.status == 504:
                timeout_details: dict[str, Any] = {"next_action": "retry_new_key_after_terminal"}
                fields = {"code", "message", "details", "correlation_id", "retryable"}
                if (
                    code != "submission_pre_timeout" or decoded.keys() != {"error"}
                    or error.keys() != fields or not isinstance(error["message"], str)
                    or not 0 < len(error["message"]) <= 512
                    or not isinstance(error["correlation_id"], str)
                    or str(UUID(error["correlation_id"])) != error["correlation_id"]
                    or error["retryable"] is not True or error["details"] != timeout_details
                ):
                    return failure
                return replace(
                    failure, error="workstream_request_failed", code=code, retryable=True,
                    details=timeout_details,
                    message=(
                        "The ZIP uploaded, but pre-submission checks timed out. "
                        "No Submission was created. Retry this assignment with a new "
                        "idempotency key."
                    ),
                )
            if failure.status == 503:
                # Proxy errors cannot authorize reflection of upstream diagnostic text.
                recovery = {
                    "submission_infrastructure_unavailable": (
                        "Submission processing is temporarily unavailable"
                    ),
                    "submission_outcome_unknown": (
                        "Check the original submission operation or retry "
                        "with the same idempotency key"
                    ),
                }.get(code)
                return replace(failure, code=code, message=recovery) if recovery else failure
            if code not in _SUBMISSION_ERROR_CODES:
                return failure
            if code == "submission_upload_timeout" and failure.status == 408:
                return replace(
                    failure, code=code,
                    message="The ZIP upload timed out before pre-submission checks started.",
                )
            details = error.get("details")
            message = error.get("message")
            if not isinstance(message, str) or len(message) > 512 or not message.isprintable():
                message = None
            if code == "pre_submission_checker_failed" and failure.status == 422:
                result_schema = validator.schema["properties"]["pre_submission_results"]
                if (not isinstance(details, dict)
                        or details.keys() != {"status", "eligible_to_submit", "results"}
                        or details["status"] != "failed"
                        or details["eligible_to_submit"] is not False):
                    return failure
                validator.evolve(schema=result_schema).validate(details["results"])
                return replace(failure, code=code, message=message, details=details)
            return replace(failure, code=code, message=message)
        except (KeyError, TypeError, ValueError, RecursionError, ValidationError):
            return failure

    @staticmethod
    def _safe_violations(raw: object) -> tuple[list[dict[str, Any]] | None, bool]:
        if not isinstance(raw, list) or not raw:
            return None, False
        truncated = len(raw) > 20
        cleaned: list[dict[str, Any]] = []
        for item in raw[:20]:
            if not isinstance(item, dict):
                continue
            raw_path = item.get("path")
            raw_code = item.get("code")
            raw_message = item.get("message")
            if (
                not isinstance(raw_path, list)
                or len(raw_path) > 8
                or not isinstance(raw_code, str)
                or not 0 < len(raw_code) <= 64
                or not raw_code.isprintable()
                or not isinstance(raw_message, str)
                or not 0 < len(raw_message) <= 256
                or not raw_message.isprintable()
            ):
                continue
            path: list[str | int] = []
            valid_path = True
            for part in raw_path:
                if (
                    isinstance(part, int)
                    and not isinstance(part, bool)
                    and 0 <= part <= 2_147_483_647
                ):
                    path.append(part)
                elif isinstance(part, str) and 0 < len(part) <= 64 and part.isprintable():
                    path.append(part)
                else:
                    valid_path = False
                    break
            if valid_path:
                cleaned.append({"path": path, "code": raw_code, "message": raw_message})
        return (cleaned or None), truncated

    @classmethod
    def _api_failure(cls, status: int, body: bytes, correlation_id: str) -> SafeFailure:
        code: str | None = None
        message: str | None = None
        details: dict[str, Any] | None = None
        violations: list[dict[str, Any]] | None = None
        violations_truncated: bool | None = None
        retryable: bool | None = None
        if len(body) <= 65_536:
            try:
                payload = json.loads(body)
                error = payload.get("error") if isinstance(payload, dict) else None
                if isinstance(error, dict):
                    candidate = error.get("code")
                    if isinstance(candidate, str) and candidate in _PUBLIC_ERROR_CODES:
                        code = candidate
                    raw_retryable = error.get("retryable")
                    if isinstance(raw_retryable, bool):
                        retryable = raw_retryable
                    # Proxy/5xx errors cannot authorize reflection of upstream diagnostic text.
                    if 400 <= status < 500:
                        raw_message = error.get("message")
                        if (
                            isinstance(raw_message, str)
                            and 0 < len(raw_message) <= 512
                            and raw_message.isprintable()
                            and "bearer " not in raw_message.lower()
                        ):
                            message = raw_message
                        cleaned_violations, list_truncated = cls._safe_violations(
                            error.get("violations")
                        )
                        if cleaned_violations is not None:
                            violations = cleaned_violations
                            raw_truncated = error.get("violations_truncated")
                            violations_truncated = (
                                bool(raw_truncated) or list_truncated
                                if isinstance(raw_truncated, bool)
                                else list_truncated
                            )
                        raw_details = error.get("details")
                        if isinstance(raw_details, dict):
                            allowed_details = {
                                key: value
                                for key, value in raw_details.items()
                                if key in _SAFE_ERROR_DETAIL_KEYS
                            }
                            if allowed_details:
                                details = allowed_details
            except (ValueError, RecursionError):
                pass
        if retryable is None:
            retryable = status in {429, 502, 503, 504} or code == "idempotency_pending"
        return SafeFailure(
            "workstream_request_failed",
            status=status,
            code=code,
            correlation_id=correlation_id,
            retryable=retryable,
            message=message,
            details=details,
            violations=violations,
            violations_truncated=violations_truncated,
        )

    async def review_operation(
        self,
        name: str,
        bearer: str,
        arguments: dict[str, Any],
        correlation_id: str | None = None,
    ) -> GatewayResult:
        """Forward one bounded human-review JSON operation to its exact public route."""
        method = "GET"
        path = ""
        params: dict[str, str] | None = None
        json_body: dict[str, Any] | None = None
        idempotency_key: str | None = None
        expected_statuses: tuple[int, ...] = (200,)
        if name == "review_current":
            path = "/api/v1/reviews/current"
            if "project_id" in arguments:
                params = {"project_id": arguments["project_id"]}
        elif name == "review_claim":
            method = "POST"
            path = "/api/v1/reviews/claim"
            idempotency_key = arguments["idempotency_key"]
            json_body = {
                k: arguments[k] for k in ("queue_entry_id", "project_id") if k in arguments
            }
            expected_statuses = (200, 201)
        elif name == "review_context":
            path = f"/api/v1/reviews/leases/{arguments['lease_id']}/context"
        elif name == "review_release":
            method = "POST"
            path = f"/api/v1/reviews/leases/{arguments['lease_id']}/release"
            idempotency_key = arguments["idempotency_key"]
            json_body = {"reason": arguments["reason"]}
        elif name == "review_decline_preference":
            method = "POST"
            path = f"/api/v1/reviews/queues/{arguments['queue_entry_id']}/decline-preference"
            idempotency_key = arguments["idempotency_key"]
            json_body = {}
        elif name == "review_decide":
            method = "POST"
            path = f"/api/v1/reviews/leases/{quote(arguments['lease_id'], safe='')}/decision"
            idempotency_key = arguments["idempotency_key"]
            json_body = {
                "decision": arguments["decision"],
                "summary": arguments["summary"],
                "findings": arguments.get("findings", []),
                "resolutions": arguments.get("resolutions", []),
            }
            expected_statuses = (200, 201)
        elif name == "review_chain":
            path = f"/api/v1/tasks/{arguments['task_id']}/review-chain"
            params = {}
            if "limit" in arguments:
                params["limit"] = str(arguments["limit"])
            if "cursor" in arguments:
                params["cursor"] = arguments["cursor"]
            if not params:
                params = None
        elif name == "operations_review_lifecycle_get":
            path = "/api/v1/operations/review-lifecycle"
        elif name == "operations_review_lifecycle_transition":
            method = "POST"
            path = "/api/v1/operations/review-lifecycle/transition"
            idempotency_key = arguments["idempotency_key"]
            json_body = {
                "expected_generation": arguments["expected_generation"],
                "current_phase": arguments["current_phase"],
                "target_phase": arguments["target_phase"],
                "reason": arguments["reason"],
            }
            expected_statuses = (200, 201)
        else:
            return GatewayResult(failure=SafeFailure("unknown_tool", status=404))

        request_id = correlation_id or str(uuid4())
        headers = {
            "Authorization": bearer,
            "Accept": "application/json",
            "Accept-Encoding": "identity",
            "X-Request-ID": request_id,
        }
        if idempotency_key is not None:
            headers["Idempotency-Key"] = idempotency_key
        if json_body is not None:
            headers["Content-Type"] = "application/json"
        try:
            async with asyncio.timeout(self._settings.total_timeout_seconds):
                async with self._slots:
                    async with self._client.stream(
                        method, path, headers=headers, params=params, json=json_body
                    ) as resp:
                        body = await self._bounded_body(resp)
                        if resp.status_code not in expected_statuses:
                            return GatewayResult(
                                failure=self._api_failure(resp.status_code, body, request_id)
                            )
                        payload = json.loads(body)
                        if not isinstance(payload, dict) or not _valid_review_lifecycle_payload(
                            name, payload, idempotency_key
                        ):
                            if method != "GET":
                                return GatewayResult(
                                    failure=SafeFailure(
                                        "workstream_execution_uncertain",
                                        status=502,
                                        retryable=False,
                                        correlation_id=request_id,
                                    )
                                )
                            return GatewayResult(
                                failure=SafeFailure(
                                    "invalid_api_response",
                                    status=502,
                                    correlation_id=request_id,
                                )
                            )
                        return GatewayResult(data=payload)
        except TimeoutError:
            if method != "GET":
                return GatewayResult(
                    failure=SafeFailure(
                        "workstream_execution_uncertain",
                        status=504,
                        retryable=False,
                        correlation_id=request_id,
                    )
                )
            return GatewayResult(
                failure=SafeFailure(
                    "workstream_timeout",
                    status=504,
                    retryable=True,
                    correlation_id=request_id,
                )
            )
        except ResponseTooLarge:
            if method != "GET":
                return GatewayResult(
                    failure=SafeFailure(
                        "workstream_execution_uncertain",
                        status=502,
                        retryable=False,
                        correlation_id=request_id,
                    )
                )
            return GatewayResult(
                failure=SafeFailure(
                    "workstream_response_too_large",
                    status=502,
                    correlation_id=request_id,
                )
            )
        except httpx.HTTPError:
            if method != "GET":
                return GatewayResult(
                    failure=SafeFailure(
                        "workstream_execution_uncertain",
                        status=503,
                        retryable=False,
                        correlation_id=request_id,
                    )
                )
            return GatewayResult(
                failure=SafeFailure(
                    "workstream_unavailable",
                    status=503,
                    retryable=True,
                    correlation_id=request_id,
                )
            )
        except ValueError:
            if method != "GET":
                return GatewayResult(
                    failure=SafeFailure(
                        "workstream_execution_uncertain",
                        status=502,
                        retryable=False,
                        correlation_id=request_id,
                    )
                )
            return GatewayResult(
                failure=SafeFailure(
                    "invalid_api_response",
                    status=502,
                    correlation_id=request_id,
                )
            )

    async def finance_operation(
        self,
        name: str,
        bearer: str,
        arguments: dict[str, Any],
        correlation_id: str | None = None,
    ) -> GatewayResult:
        """Forward one bounded public Finance JSON operation to its exact REST route."""
        method = "GET"
        path = ""
        params: dict[str, str] | None = None
        json_body: dict[str, Any] | None = None
        expected_statuses: tuple[int, ...] = (200,)
        wrap_list = False

        def _seg(key: str) -> str:
            return quote(arguments[key], safe="")

        def _payee_base() -> str:
            return (
                f"/api/v1/finance/admin/source-instances/{_seg('source_instance_id')}"
                f"/projects/{_seg('project_id')}/payees"
            )

        if name == "finance_me_earnings_get":
            path = "/api/v1/finance/me/earnings"
        elif name == "finance_me_banks_list":
            path = "/api/v1/finance/me/banks"
        elif name == "finance_me_bank_accounts_list":
            path = "/api/v1/finance/me/bank-accounts"
        elif name == "finance_me_bank_accounts_add":
            method = "POST"
            path = "/api/v1/finance/me/bank-accounts"
            json_body = {
                "bank_code": arguments["bank_code"],
                "account_number": arguments["account_number"],
                "set_as_default": arguments.get("set_as_default", True),
            }
            expected_statuses = (201,)
        elif name == "finance_me_bank_accounts_set_default":
            method = "POST"
            path = f"/api/v1/finance/me/bank-accounts/{_seg('bank_account_id')}/default"
        elif name == "finance_me_bank_accounts_revoke":
            method = "DELETE"
            path = f"/api/v1/finance/me/bank-accounts/{_seg('bank_account_id')}"
        elif name == "finance_source_instance_get":
            path = f"/api/v1/finance/admin/source-instances/{_seg('source_instance_id')}"
        elif name == "finance_source_instance_configure":
            method = "PUT"
            path = f"/api/v1/finance/admin/source-instances/{_seg('source_instance_id')}"
            json_body = {
                "enabled": arguments["enabled"],
                "expected_revision": arguments.get("expected_revision"),
            }
            expected_statuses = (200, 201)
        elif name == "finance_source_bindings_list":
            path = f"/api/v1/finance/admin/source-instances/{_seg('source_instance_id')}/bindings"
            params = {"project_id": arguments["project_id"]}
        elif name == "finance_source_binding_configure":
            method = "PUT"
            path = (
                f"/api/v1/finance/admin/source-instances/{_seg('source_instance_id')}"
                f"/bindings/{_seg('binding_id')}"
            )
            json_body = {
                "unit_code": arguments["unit_code"],
                "enabled": arguments["enabled"],
                "expected_revision": arguments.get("expected_revision"),
            }
            expected_statuses = (200, 201)
        elif name == "finance_project_execution_set":
            method = "POST"
            path = f"/api/v1/finance/admin/projects/{_seg('project_id')}/execution"
            json_body = {
                "source_instance_id": arguments["source_instance_id"],
                "enabled": arguments["enabled"],
                "expected_revision": arguments["expected_revision"],
            }
            for opt in (
                "payout_cadence",
                "payout_cutoff_weekday",
                "payout_cutoff_hour_utc",
                "payout_cutoff_minute_utc",
            ):
                if opt in arguments:
                    json_body[opt] = arguments[opt]
        elif name == "finance_payout_batch_preview":
            path = f"/api/v1/finance/admin/projects/{_seg('project_id')}/payout-batches/preview"
            if "cutoff_at" in arguments:
                params = {"cutoff_at": arguments["cutoff_at"]}
        elif name == "finance_payout_batch_release":
            method = "POST"
            path = f"/api/v1/finance/admin/projects/{_seg('project_id')}/payout-batches/release"
            json_body = {
                k: arguments[k]
                for k in (
                    "cutoff_at",
                    "max_total_kobo",
                    "verification_reference",
                    "prior_payment_checked",
                    "prior_payment_result",
                )
                if k in arguments
            }
            expected_statuses = (202,)
        elif name == "finance_payee_create":
            method = "POST"
            path = _payee_base()
            json_body = {
                "contributor_id": arguments["contributor_id"],
                "verification_reference": arguments["verification_reference"],
            }
            expected_statuses = (201,)
        elif name == "finance_payee_get":
            path = f"{_payee_base()}/{_seg('payee_id')}"
        elif name == "finance_payee_suspension_set":
            method = "POST"
            path = f"{_payee_base()}/{_seg('payee_id')}/suspension"
            json_body = {
                "suspended": arguments["suspended"],
                "reason": arguments["reason"],
            }
        elif name == "finance_destination_create":
            method = "POST"
            path = f"{_payee_base()}/{_seg('payee_id')}/destinations"
            json_body = {
                "recipient_code": arguments["recipient_code"],
                "currency": arguments.get("currency", "NGN"),
                "verification_reference": arguments["verification_reference"],
            }
            expected_statuses = (201,)
        elif name == "finance_destination_activate":
            method = "POST"
            path = (
                f"{_payee_base()}/{_seg('payee_id')}"
                f"/destinations/{_seg('destination_id')}/activation"
            )
            json_body = {
                "expected_destination_digest": arguments["expected_destination_digest"],
            }
        elif name == "finance_destination_revoke":
            method = "POST"
            path = (
                f"{_payee_base()}/{_seg('payee_id')}"
                f"/destinations/{_seg('destination_id')}/revocation"
            )
            json_body = {"reason": arguments["reason"]}
        elif name == "finance_arrangement_create":
            method = "POST"
            path = f"{_payee_base()}/{_seg('payee_id')}/arrangements"
            json_body = {
                "instrument_type": arguments["instrument_type"],
                "unit_code": arguments["unit_code"],
                "mode": arguments["mode"],
                "destination_id": arguments.get("destination_id"),
                "agreement_reference": arguments.get("agreement_reference"),
                "agreement_sha256": arguments.get("agreement_sha256"),
                "expected_active_arrangement_id": arguments.get("expected_active_arrangement_id"),
            }
            expected_statuses = (201,)
        elif name == "finance_rule_draft_create":
            method = "POST"
            path = "/api/v1/finance/admin/rules/drafts"
            json_body = {
                "source_instance_id": arguments["source_instance_id"],
                "project_id": arguments["project_id"],
                "instrument_type": arguments["instrument_type"],
                "unit_code": arguments["unit_code"],
                "points_credit_enabled": arguments["points_credit_enabled"],
                "ngn_per_point": arguments.get("ngn_per_point"),
            }
            expected_statuses = (201,)
        elif name == "finance_rule_get":
            path = f"/api/v1/finance/admin/rules/{_seg('rule_id')}"
        elif name == "finance_rule_draft_update":
            method = "PUT"
            path = f"/api/v1/finance/admin/rules/{_seg('rule_id')}"
            json_body = {
                "expected_revision": arguments["expected_revision"],
                "points_credit_enabled": arguments["points_credit_enabled"],
                "ngn_per_point": arguments.get("ngn_per_point"),
            }
        elif name == "finance_rule_publish":
            method = "POST"
            path = f"/api/v1/finance/admin/rules/{_seg('rule_id')}/publication"
            json_body = {
                "expected_revision": arguments["expected_revision"],
                "expected_active_rule_id": arguments.get("expected_active_rule_id"),
            }
        elif name == "finance_obligations_list":
            path = "/api/v1/finance/admin/obligations"
            params = {"project_id": arguments["project_id"]}
            if "status" in arguments:
                params["status"] = arguments["status"]
            if "limit" in arguments:
                params["limit"] = str(arguments["limit"])
            wrap_list = True
        elif name == "finance_obligation_get":
            path = f"/api/v1/finance/admin/obligations/{_seg('obligation_id')}"
        elif name == "finance_obligation_plan":
            method = "POST"
            path = f"/api/v1/finance/admin/obligations/{_seg('obligation_id')}/planning"
            json_body = {}
        elif name == "finance_obligation_plan_replace":
            method = "POST"
            path = f"/api/v1/finance/admin/obligations/{_seg('obligation_id')}/plan-replacements"
            json_body = {
                "expected_plan_hash": arguments["expected_plan_hash"],
                "reason": arguments["reason"],
            }
        elif name == "finance_obligation_authorize":
            method = "POST"
            path = (
                f"/api/v1/finance/admin/obligations/{_seg('obligation_id')}"
                "/fulfillment-authorizations"
            )
            json_body = {
                "expected_plan_hash": arguments["expected_plan_hash"],
                "expected_source_award_digest": arguments["expected_source_award_digest"],
                "agreement_reference": arguments.get("agreement_reference"),
                "agreement_sha256": arguments.get("agreement_sha256"),
                "prior_payment_checked": arguments["prior_payment_checked"],
                "prior_payment_result": arguments["prior_payment_result"],
                "verification_reference": arguments["verification_reference"],
                "expected_previous_attempt_id": arguments.get("expected_previous_attempt_id"),
            }
            expected_statuses = (202,)
        elif name == "finance_transfer_otp_submit":
            method = "POST"
            path = f"/api/v1/finance/admin/transfer-attempts/{_seg('attempt_id')}/otp"
            json_body = {
                "expected_attempt_revision": arguments["expected_attempt_revision"],
                "otp": arguments["otp"].strip(),
            }
        else:
            return GatewayResult(failure=SafeFailure("unknown_tool", status=404))

        request_id = correlation_id or str(uuid4())
        headers = {
            "Authorization": bearer,
            "Accept": "application/json",
            "Accept-Encoding": "identity",
            "X-Request-ID": request_id,
        }
        if json_body is not None:
            headers["Content-Type"] = "application/json"

        raw_bearer = bearer[7:].strip() if bearer.lower().startswith("bearer ") else bearer.strip()
        otp_secret = str(arguments["otp"]).strip() if "otp" in arguments else ""
        sensitive_values = [
            s
            for s in (
                raw_bearer,
                str(arguments["account_number"]).strip() if "account_number" in arguments else "",
                str(arguments["recipient_code"]).strip() if "recipient_code" in arguments else "",
            )
            if len(s) >= 4
        ]
        if otp_secret:
            sensitive_values.append(otp_secret)
        response_secrets = [s for s in (raw_bearer,) if len(s) >= 4]
        if otp_secret:
            response_secrets.append(otp_secret)

        def _text_contains_secret(text: str | None, secrets: list[str]) -> bool:
            if not text or not secrets:
                return False
            lower = text.lower()
            stripped = text.strip()
            for secret in secrets:
                if len(secret) >= 4:
                    if secret.lower() in lower:
                        return True
                else:
                    s_low = secret.lower()
                    if stripped.lower() == s_low or s_low in re.split(r"[^a-z0-9]+", lower):
                        return True
            return False

        def _json_contains_secret(obj: Any, secrets: list[str]) -> bool:
            if not secrets or obj is None:
                return False
            if isinstance(obj, str):
                return _text_contains_secret(obj, secrets)
            if isinstance(obj, bool):
                return False
            if isinstance(obj, (int, float)):
                return _text_contains_secret(str(obj), secrets)
            if isinstance(obj, dict):
                return any(
                    _text_contains_secret(str(k), secrets) or _json_contains_secret(v, secrets)
                    for k, v in obj.items()
                )
            if isinstance(obj, list):
                return any(_json_contains_secret(item, secrets) for item in obj)
            return _text_contains_secret(str(obj), secrets)

        def _scrub_details(details: dict[str, Any] | None) -> dict[str, Any] | None:
            if not details or not sensitive_values:
                return details
            cleaned = {
                k: v
                for k, v in details.items()
                if not _text_contains_secret(str(k), sensitive_values)
                and not _json_contains_secret(v, sensitive_values)
            }
            return cleaned or None

        def _scrub_failure(failure: SafeFailure) -> SafeFailure:
            message = (
                None
                if _text_contains_secret(failure.message, sensitive_values)
                else failure.message
            )
            violations = failure.violations
            if violations is not None:
                violations = [
                    v for v in violations if not _json_contains_secret(v, sensitive_values)
                ]
            return SafeFailure(
                failure.error,
                status=failure.status,
                code=failure.code,
                message=message,
                retryable=failure.retryable,
                correlation_id=failure.correlation_id,
                violations=violations,
                violations_truncated=failure.violations_truncated,
                details=_scrub_details(failure.details),
            )

        try:
            async with asyncio.timeout(self._settings.total_timeout_seconds):
                async with self._slots:
                    async with self._client.stream(
                        method, path, headers=headers, params=params, json=json_body
                    ) as resp:
                        body = await self._bounded_body(resp)
                        resp_correlation_id = self._correlation_id(resp, request_id)
                        if resp.status_code not in expected_statuses:
                            failure = _scrub_failure(
                                self._api_failure(resp.status_code, body, resp_correlation_id)
                            )
                            if method != "GET" and (
                                resp.status_code < 400 or resp.status_code >= 500
                            ):
                                return GatewayResult(
                                    failure=SafeFailure(
                                        "workstream_execution_uncertain",
                                        status=resp.status_code,
                                        code=failure.code,
                                        retryable=False,
                                        correlation_id=resp_correlation_id,
                                    )
                                )
                            return GatewayResult(failure=failure)
                        media_type = (
                            resp.headers.get("content-type", "").split(";", 1)[0].strip().lower()
                        )
                        if media_type != "application/json":
                            if method != "GET":
                                return GatewayResult(
                                    failure=SafeFailure(
                                        "workstream_execution_uncertain",
                                        status=502,
                                        retryable=False,
                                        correlation_id=resp_correlation_id,
                                    )
                                )
                            return GatewayResult(
                                failure=SafeFailure(
                                    "invalid_api_response",
                                    status=502,
                                    correlation_id=resp_correlation_id,
                                )
                            )
                        payload = json.loads(body.decode("utf-8"))
                        if _json_contains_secret(payload, response_secrets):
                            if method != "GET":
                                return GatewayResult(
                                    failure=SafeFailure(
                                        "workstream_execution_uncertain",
                                        status=502,
                                        retryable=False,
                                        correlation_id=resp_correlation_id,
                                    )
                                )
                            return GatewayResult(
                                failure=SafeFailure(
                                    "invalid_api_response",
                                    status=502,
                                    correlation_id=resp_correlation_id,
                                )
                            )
                        if wrap_list:
                            if not isinstance(payload, list):
                                return GatewayResult(
                                    failure=SafeFailure(
                                        "invalid_api_response",
                                        status=502,
                                        correlation_id=resp_correlation_id,
                                    )
                                )
                            return GatewayResult(data={"items": payload})
                        if not isinstance(payload, dict):
                            if method != "GET":
                                return GatewayResult(
                                    failure=SafeFailure(
                                        "workstream_execution_uncertain",
                                        status=502,
                                        retryable=False,
                                        correlation_id=resp_correlation_id,
                                    )
                                )
                            return GatewayResult(
                                failure=SafeFailure(
                                    "invalid_api_response",
                                    status=502,
                                    correlation_id=resp_correlation_id,
                                )
                            )
                        return GatewayResult(data=payload)
        except TimeoutError:
            if method != "GET":
                return GatewayResult(
                    failure=SafeFailure(
                        "workstream_execution_uncertain",
                        status=504,
                        retryable=False,
                        correlation_id=request_id,
                    )
                )
            return GatewayResult(
                failure=SafeFailure(
                    "workstream_timeout",
                    status=504,
                    retryable=True,
                    correlation_id=request_id,
                )
            )
        except ResponseTooLarge:
            if method != "GET":
                return GatewayResult(
                    failure=SafeFailure(
                        "workstream_execution_uncertain",
                        status=502,
                        retryable=False,
                        correlation_id=request_id,
                    )
                )
            return GatewayResult(
                failure=SafeFailure(
                    "workstream_response_too_large",
                    status=502,
                    correlation_id=request_id,
                )
            )
        except httpx.HTTPError:
            if method != "GET":
                return GatewayResult(
                    failure=SafeFailure(
                        "workstream_execution_uncertain",
                        status=503,
                        retryable=False,
                        correlation_id=request_id,
                    )
                )
            return GatewayResult(
                failure=SafeFailure(
                    "workstream_unavailable",
                    status=503,
                    retryable=True,
                    correlation_id=request_id,
                )
            )
        except (ValueError, RecursionError):
            if method != "GET":
                return GatewayResult(
                    failure=SafeFailure(
                        "workstream_execution_uncertain",
                        status=502,
                        retryable=False,
                        correlation_id=request_id,
                    )
                )
            return GatewayResult(
                failure=SafeFailure(
                    "invalid_api_response",
                    status=502,
                    correlation_id=request_id,
                )
            )

    async def review_packet_read(
        self,
        bearer: str,
        arguments: dict[str, Any],
        correlation_id: str | None = None,
    ) -> GatewayResult:
        """Read one bounded HTTP 206 byte range (<= 1 MiB) from a locked review packet."""
        import base64
        import re

        lease_id = arguments["lease_id"]
        offset = int(arguments["offset"])
        max_bytes = int(arguments["max_bytes"])
        end = offset + max_bytes - 1
        lease_seg = quote(lease_id, safe="")
        if arguments["member_kind"] == "submission":
            path = f"/api/v1/reviews/leases/{lease_seg}/packet/submission"
        else:
            ingest_seg = quote(arguments["ingest_id"], safe="")
            path = f"/api/v1/reviews/leases/{lease_seg}/packet/guide-items/{ingest_seg}"
        request_id = correlation_id or str(uuid4())
        headers = {
            "Authorization": bearer,
            "Accept-Encoding": "identity",
            "Range": f"bytes={offset}-{end}",
            "X-Request-ID": request_id,
        }
        try:
            async with asyncio.timeout(self._settings.total_timeout_seconds):
                async with self._slots:
                    async with self._client.stream("GET", path, headers=headers) as resp:
                        if resp.status_code != 206:
                            err_body = await self._bounded_body(resp)
                            return GatewayResult(
                                failure=self._api_failure(resp.status_code, err_body, request_id)
                            )
                        packet_id = resp.headers.get("X-Workstream-Review-Packet-Id", "")
                        content_range = resp.headers.get("Content-Range", "")
                        match = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", content_range.strip())
                        if not packet_id or match is None:
                            return GatewayResult(
                                failure=SafeFailure("invalid_api_response", status=502)
                            )
                        r_start, r_end, total = (int(match.group(i)) for i in (1, 2, 3))
                        chunks = bytearray()
                        async for piece in resp.aiter_bytes():
                            if len(chunks) + len(piece) > max_bytes:
                                return GatewayResult(
                                    failure=SafeFailure("invalid_api_response", status=502)
                                )
                            chunks.extend(piece)
                        raw = bytes(chunks)
                        if r_start != offset or len(raw) != (r_end - r_start + 1):
                            return GatewayResult(
                                failure=SafeFailure("invalid_api_response", status=502)
                            )
                        return GatewayResult(
                            data={
                                "packet_manifest_id": packet_id,
                                "content_type": resp.headers.get(
                                    "Content-Type", "application/octet-stream"
                                ),
                                "offset": r_start,
                                "bytes_returned": len(raw),
                                "total_bytes": total,
                                "eof": (r_end + 1) >= total,
                                "data_base64": base64.b64encode(raw).decode("ascii"),
                            }
                        )
        except TimeoutError:
            return GatewayResult(
                failure=SafeFailure("workstream_timeout", status=504, retryable=True)
            )
        except ResponseTooLarge:
            return GatewayResult(
                failure=SafeFailure(
                    "workstream_response_too_large",
                    status=502,
                    correlation_id=request_id,
                )
            )
        except httpx.HTTPError:
            return GatewayResult(
                failure=SafeFailure("workstream_unavailable", status=503, retryable=True)
            )


_REVIEW_LIFECYCLE_PHASES = frozenset({"disabled", "shadow", "live", "draining"})


def _is_uuid_str(value: object) -> bool:
    if not isinstance(value, str):
        return False
    try:
        UUID(value)
    except ValueError:
        return False
    return True


def _same_uuid(left: object, right: str | None) -> bool:
    if not isinstance(left, str) or not isinstance(right, str):
        return False
    try:
        return UUID(left) == UUID(right)
    except ValueError:
        return False


def _is_phase(value: object) -> bool:
    return isinstance(value, str) and value in _REVIEW_LIFECYCLE_PHASES


def _valid_review_lifecycle_payload(
    name: str, payload: dict[str, Any], idempotency_key: str | None
) -> bool:
    if name == "operations_review_lifecycle_get":
        allowed = payload.get("allowed_next_phases")
        gen = payload.get("generation")
        return (
            _is_uuid_str(payload.get("singleton_id"))
            and _is_phase(payload.get("phase"))
            and type(gen) is int
            and gen >= 0
            and isinstance(payload.get("new_effects_enabled"), bool)
            and isinstance(allowed, list)
            and all(_is_phase(item) for item in allowed)
            and isinstance(payload.get("created_at"), str)
        )
    if name == "operations_review_lifecycle_transition":
        gen = payload.get("generation")
        return (
            _same_uuid(payload.get("operation_id"), idempotency_key)
            and _is_uuid_str(payload.get("singleton_id"))
            and _is_phase(payload.get("previous_phase"))
            and _is_phase(payload.get("phase"))
            and type(gen) is int
            and gen > 0
            and isinstance(payload.get("new_effects_enabled"), bool)
            and _is_uuid_str(payload.get("authorization_decision_event_id"))
            and isinstance(payload.get("created_at"), str)
            and isinstance(payload.get("replayed"), bool)
        )
    return True


def create_http_client(settings: Settings) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        base_url=settings.api_url,
        follow_redirects=False,
        trust_env=False,
        timeout=httpx.Timeout(
            connect=settings.connect_timeout_seconds,
            read=settings.read_timeout_seconds,
            write=settings.connect_timeout_seconds,
            pool=settings.connect_timeout_seconds,
        ),
        limits=httpx.Limits(
            max_connections=settings.max_in_flight,
            max_keepalive_connections=settings.max_in_flight,
        ),
    )
