#!/usr/bin/env python3
"""Generate and validate repository behavior-ownership catalogue data."""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
from typing import Any, Iterable

from coverage import CoverageData
from jsonschema import Draft202012Validator

from scripts import run_test_lanes as test_lanes
from scripts.behavior_source import CALLABLE_RE
from scripts.behavior_source import SourceAnalysisError
from scripts.behavior_source import OBSERVABLE_OUTCOMES
from scripts.behavior_source import REAL_BOUNDARIES
from scripts.behavior_source import _callable_spans
from scripts.behavior_source import _eligible_target
from scripts.behavior_source import _safe_path
from scripts.behavior_source import _regular_repository_file
from scripts.behavior_source import changed_callables


ROOT = Path(__file__).resolve().parents[2]
SCHEMA_PATH = "scripts/behavior-ownership.schema.json"
PARTITION_PATH = ".ci/behavior-ownership/partition.v1.json"
PARTITION_SCHEMA = "workstream.behavior-ownership-partition.v1"
CATALOGUE_SCHEMA = "workstream.behavior-ownership.v1"
CONTEXT_EVIDENCE_SCHEMA = "workstream.behavior-ownership-context-evidence.v1"
GROUPS = ("auth", "artifacts", "lifecycle", "shared")
CONTEXT_RUNTIME_LIMIT_SECONDS = 120.0
CONTEXT_ARTIFACT_LIMIT_BYTES = 10 * 1024 * 1024
CONTEXT_EVIDENCE_KEYS = {
    "schema",
    "authoritative",
    "head_sha",
    "lane",
    "target",
    "test_module",
    "collection_complete",
    "execution_complete",
    "collected_nodes",
    "completed_nodes",
    "skipped_nodes",
    "deselected_nodes",
    "callables",
    "elapsed_seconds",
    "artifact_digest",
}
OWNERSHIP_TEST_NODE_RE = re.compile(
    r"^backend/tests/(?:[A-Za-z0-9_]+/)*test_[A-Za-z0-9_]+\.py::[^\s]+$"
)
TASK_CHECKER_CLEANUP_TARGETS = frozenset({
    "backend/app/api/deps/history.py",
    "backend/app/modules/tasks/api/submission_history.py",
    "backend/app/modules/tasks/submission_history.py",
    "backend/app/modules/checkers/api/history.py",
    "backend/app/modules/checkers/history.py",
    "backend/app/modules/authorization/domain/submission_history.py",
    "backend/app/modules/authorization/history_authorization.py",
})
REWARD_RECOVERY_REMOVED_TARGETS = frozenset({
    "backend/app/modules/tasks/api/revision_exhaustion.py",
    "backend/app/modules/tasks/revision/exhausted_notice.py",
    "backend/app/modules/tasks/revision/exhaustion_event.py",
    "backend/app/modules/tasks/revision/exhaustion_recovery.py",
})
FINANCE_REWARD_TARGETS = frozenset({
    "backend/app/core/financial_wire.py",
    "backend/app/modules/compensation/api/fulfillment_contracts.py",
    "backend/app/modules/contributions/api/quantities.py",
    "backend/app/modules/contributions/api/reward_selection.py",
    "backend/app/modules/finance/api/contract_schema.py",
    "backend/app/modules/finance/api/fulfillment_contracts.py",
})
FULFILLMENT_ROOT_TARGETS = frozenset({
    "backend/app/modules/compensation/api/fulfillment.py",
    "backend/app/modules/compensation/fulfillment/models.py",
    "backend/app/modules/compensation/fulfillment/service.py",
})
FULFILLMENT_EVIDENCE_TARGETS = frozenset({
    "backend/app/api/deps/compensation_fulfillment.py",
    "backend/app/api/routes/compensation_fulfillment.py",
    "backend/app/modules/authorization/domain/fulfillment_evidence.py",
    "backend/app/modules/authorization/fulfillment_evidence_authorization.py",
    "backend/app/modules/authorization/prepared_fulfillment_replay.py",
    "backend/app/modules/compensation/api/fulfillment_evidence.py",
    "backend/app/modules/compensation/fulfillment/evidence_service.py",
    "backend/app/modules/compensation/fulfillment/projection.py",
})
FINANCE_STORAGE_TARGETS = frozenset({
    "backend/app/db/schema.py",
    "backend/app/modules/finance/models.py",
})
FINANCE_WORKER_TARGETS = frozenset({
    "backend/app/workers/finance.py",
    "backend/app/workers/finance_topology.py",
})
FINANCE_CORE_AND_PAYSTACK_TARGETS = frozenset({
    "backend/app/adapters/finance/paystack.py",
    "backend/app/adapters/finance/workstream_http.py",
    "backend/app/api/deps/finance.py",
    "backend/app/interfaces/finance_payout.py",
    "backend/app/interfaces/fulfillment_currentness.py",
    "backend/app/modules/compensation/api/currentness.py",
    "backend/app/modules/compensation/fulfillment/currentness.py",
    "backend/app/modules/finance/admin_router.py",
    "backend/app/modules/finance/config_service.py",
    "backend/app/modules/finance/contributor_bank_service.py",
    "backend/app/modules/finance/conversion.py",
    "backend/app/modules/finance/crypto.py",
    "backend/app/modules/finance/errors.py",
    "backend/app/modules/finance/execution_service.py",
    "backend/app/modules/finance/me_router.py",
    "backend/app/modules/finance/payout_batch_service.py",
    "backend/app/modules/finance/operations.py",
    "backend/app/modules/finance/outbox_handlers.py",
    "backend/app/modules/finance/quote_service.py",
    "backend/app/modules/finance/router.py",
    "backend/app/modules/finance/schemas.py",
    "backend/app/modules/finance/webhook_router.py",
    "backend/app/modules/finance/workstream_router.py",
})
PILOT_08_REVISION_TARGETS = frozenset({
    "backend/app/modules/tasks/api/assignment_outcome.py",
    "backend/app/modules/tasks/post_submit_routing/terminal_replay.py",
    "backend/app/modules/tasks/revision/blocked_notice.py",
    "backend/app/modules/tasks/revision/exhaustion.py",
    "backend/app/modules/tasks/revision/terminal_read.py",
    "backend/app/modules/authorization/domain/revision_expiry.py",
    "backend/app/modules/authorization/domain/revision_recovery.py",
    "backend/app/modules/authorization/fixed_service_revalidation.py",
    "backend/app/modules/authorization/revision_expiry_authorization.py",
    "backend/app/modules/authorization/revision_recovery_authorization.py",
    "backend/app/modules/tasks/api/revision.py",
    "backend/app/modules/tasks/api/revision_expiry.py",
    "backend/app/modules/tasks/api/revision_recovery.py",
    "backend/app/modules/tasks/revision/expired_notice.py",
    "backend/app/modules/tasks/revision/expiry.py",
    "backend/app/modules/tasks/revision/expiry_event.py",
    "backend/app/modules/tasks/revision/models.py",
    "backend/app/modules/tasks/revision/recovery.py",
    "backend/app/modules/tasks/revision/recovery_scan.py",
    "backend/app/modules/tasks/revision/service.py",
    "backend/app/workers/revision_recovery.py",
})
TRUSTED_INTAKE_TARGETS = frozenset({
    "backend/app/adapters/artifacts/trusted_intake.py",
    "backend/app/interfaces/trusted_submission_intake.py",
    "backend/app/modules/artifacts/api/submission_archive.py",
    "backend/app/modules/artifacts/trusted_intake.py",
})
CHECKER_IMAGE_PUBLISH_TARGETS = frozenset({
    "backend/scripts/checker_image.py",
    "backend/scripts/checker_image_process.py",
    "backend/scripts/checker_image_manifest.py",
    "backend/scripts/checker_smol_cache.py",
    "backend/scripts/checker_trusted_root.py",
    "backend/scripts/checker_root_layers.py",
    "backend/scripts/checker_image_samples.py",
})
AWS_ARTIFACT_PROOF_REMOVED_TARGETS = frozenset({
    "backend/app/adapters/artifacts/aws_live_proof.py",
    "backend/app/adapters/artifacts/aws_roles_anywhere.py",
    "backend/app/adapters/artifacts/aws_roles_anywhere_proof.py",
    "backend/app/core/aws_roles_anywhere.py",
    "backend/app/modules/artifacts/provider_activation.py",
    "backend/scripts/aws_artifact_provider_proof.py",
    "backend/scripts/aws_roles_anywhere_config.py",
})
AWS_DIRECT_USER_TARGETS = frozenset({
    "backend/app/adapters/artifacts/aws_direct_user.py",
    "backend/scripts/aws_direct_user_config.py",
})
AUTH_ART_OPERATOR_TARGETS = frozenset({
    "backend/app/modules/artifacts/api/operator_authority.py",
    "backend/app/modules/authorization/artifact_operator_authorization.py",
    "backend/app/modules/authorization/domain/artifact_operator.py",
})
CHECKER_MODEL_RUNTIME_TARGETS = frozenset({
    "backend/app/adapters/checkers/model_execution.py",
    "backend/app/adapters/checkers/model_provider.py",
    "backend/app/adapters/checkers/model_proxy.py",
    "backend/app/adapters/checkers/model_proxy_transport.py",
    "backend/app/adapters/checkers/model_runtime.py",
    "backend/app/adapters/checkers/openrouter_model_provider.py",
    "backend/app/adapters/model_usage/openrouter.py",
    "backend/app/adapters/project_agents/setup_model_handler.py",
    "backend/app/adapters/project_agents/setup_model_proxy.py",
    "backend/app/api/deps/checker_models.py",
    "backend/app/interfaces/checker_model_provider.py",
    "backend/app/interfaces/checker_model_proxy.py",
    "backend/app/interfaces/setup_model_proxy.py",
    "backend/app/modules/artifacts/api/checker_output_authority.py",
    "backend/app/modules/artifacts/checker_model_evidence.py",
    "backend/app/modules/authorization/action_definitions.py",
    "backend/app/modules/authorization/checker_output_authorization.py",
    "backend/app/modules/authorization/domain/checker_outputs.py",
    "backend/app/modules/authorization/domain/model_usage.py",
    "backend/app/modules/authorization/domain/prepared_checker_runtime.py",
    "backend/app/modules/authorization/model_usage_authorization.py",
    "backend/app/modules/checkers/api/model_profiles.py",
    "backend/app/modules/checkers/model_usage_custody.py",
    "backend/app/modules/model_usage/api.py",
    "backend/app/modules/model_usage/grants.py",
    "backend/app/modules/model_usage/inspection.py",
    "backend/app/modules/model_usage/models.py",
    "backend/app/modules/model_usage/output_custody.py",
    "backend/app/modules/model_usage/owner_ports.py",
    "backend/app/modules/model_usage/profiles.py",
    "backend/app/modules/model_usage/repository.py",
    "backend/app/modules/model_usage/service.py",
    "backend/app/modules/model_usage/setup.py",
    "backend/app/modules/projects/guide_compilation/model_usage.py",
    "backend/app/workers/checker_model_proxy.py",
})
CHECKER_TRIAL_RUNTIME_TARGETS = frozenset({
    "backend/app/adapters/checkers/trial_proxy.py",
    "backend/app/interfaces/checker_trial_proxy.py",
    "backend/app/interfaces/trial_execution.py",
    "backend/app/modules/checkers/api/evaluation_context.py",
    "backend/app/modules/checkers/api/revision_feedback.py",
    "backend/app/modules/checkers/api/trial_evidence.py",
    "backend/app/modules/checkers/api/trial_profiles.py",
    "backend/app/modules/checkers/revision_feedback.py",
    "backend/app/modules/checkers/trial_evidence.py",
    "backend/app/modules/tasks/api/evaluation_revision.py",
    "backend/app/modules/tasks/evaluation_revision.py",
})
PILOT_READ_1_TARGETS = frozenset({
    "backend/app/modules/tasks/submission_attempts.py",
})
PILOT_READ_2_TARGETS = frozenset({
    "backend/app/api/deps/contributor_reads.py",
    "backend/app/api/routes/contributor_reads.py",
    "backend/app/modules/authorization/api/contributor_reads.py",
    "backend/app/modules/authorization/contributor_read.py",
    "backend/app/modules/authorization/domain/contributor_reads.py",
    "backend/app/modules/checkers/selected_pre_submit_reads.py",
    "backend/app/modules/projects/api/project_summaries.py",
    "backend/app/modules/projects/project_summaries.py",
    "backend/app/modules/tasks/api/contributor_reads.py",
    "backend/app/modules/tasks/contributor_reads.py",
})
PILOT_READ_3_TARGETS = frozenset({
    "backend/app/api/deps/contribution_policy_list.py",
    "backend/app/api/deps/project_guide_reads.py",
    "backend/app/api/deps/project_management_reads.py",
    "backend/app/api/deps/project_work_reads.py",
    "backend/app/api/deps/snapshot_reads.py",
    "backend/app/api/routes/project_guide_reads.py",
    "backend/app/api/routes/project_work_reads.py",
    "backend/app/modules/authorization/api/management_reads.py",
    "backend/app/modules/authorization/domain/management_reads.py",
    "backend/app/modules/authorization/management_read.py",
    "backend/app/modules/contributions/policy_views.py",
    "backend/app/modules/projects/api/guide_reads.py",
    "backend/app/modules/projects/guide_reads.py",
    "backend/app/modules/tasks/api/project_reads.py",
    "backend/app/modules/tasks/project_reads.py",
})
TASK_CHECKER_CLEANUP_REMOVED_TARGETS = frozenset({
    "backend/app/core/permissions.py",
    "backend/app/modules/tasks/authorization.py",
    "backend/app/modules/checkers/service.py",
    "backend/app/modules/checkers/schemas.py",
    "backend/app/modules/checkers/repository.py",
    "backend/app/modules/checkers/gate_queue.py",
    "backend/app/modules/checkers/pre_review_gate.py",
    "backend/app/workers/checkers.py",
})

AUTH_BOUNDARY_FOUNDATION_TARGETS = frozenset(
    {
        "backend/app/modules/authorization/api/adapter_bindings.py",
        "backend/app/modules/authorization/api/contribution_policies.py",
        "backend/app/modules/authorization/api/action_ids.py",
        "backend/app/modules/authorization/api/decisions.py",
        "backend/app/modules/authorization/api/errors.py",
        "backend/app/modules/authorization/api/facts.py",
        "backend/app/modules/authorization/api/ports.py",
        "backend/scripts/authorization_boundary.py",
        "backend/scripts/test_structure_boundary.py",
    }
)
MODULE_BOUNDARY_FOUNDATION_TARGETS = frozenset(
    {"backend/scripts/module_boundaries.py"}
)
ARCH_03C2_TARGETS = frozenset({
    "backend/app/adapters/auth/assignment_invalidation_publication.py",
    "backend/app/modules/authorization/api/assignment_invalidation.py",
    "backend/app/workers/outbox_topology.py",
})
ARCH_03D_REMOVED_TARGETS = frozenset({"backend/app/modules/tasks/pre_submit_context.py"})
ARCH_03C2_REMOVED_TARGETS = frozenset({"backend/app/modules/outbox/schemas.py"})

ARCH_03C4_TARGETS = frozenset({
    "backend/app/modules/authorization/api/task_queues.py",
    "backend/app/modules/authorization/domain/project_reads.py",
    "backend/app/modules/authorization/domain/task_queues.py",
    "backend/app/modules/authorization/task_queue_read.py",
    "backend/app/modules/tasks/queue_router.py",
})

ARCH_03C1_TARGETS = frozenset({
    "backend/app/modules/authorization/domain/assignment_invalidation.py",
    "backend/app/modules/authorization/assignment_invalidation_authorization.py",
})
ARCH_03B9_TARGETS = frozenset({
    "backend/app/modules/audit/api.py",
    "backend/app/modules/audit/invalidation.py",
    "backend/app/modules/tasks/api/assignment_invalidation.py",
    "backend/app/modules/tasks/assignment_invalidation.py",
})
AUTH_OUTBOX_02_TARGETS = frozenset({
    "backend/app/modules/authorization/domain/outbox_dispatch.py",
    "backend/app/modules/authorization/outbox_dispatch_authorization.py",
    "backend/app/workers/outbox.py",
})
CON_02B_DELIVERY_TARGETS = frozenset({'backend/app/modules/outbox/delivery_repository.py', 'backend/app/modules/outbox/api.py', 'backend/app/modules/outbox/delivery.py', 'backend/app/modules/outbox/registry.py'})
CI_LANE_CATALOGUE_TARGETS = frozenset(
    {
        "backend/scripts/select_ci_scope.py",
        "backend/scripts/test_lane_catalogue.py",
    }
)
PILOT_10_EXPORT_TARGETS = frozenset({
    "backend/app/adapters/reviews/contribution_reads.py",
    "backend/app/adapters/tasks/contribution_reads.py",
    "backend/app/api/deps/contribution_exports.py",
    "backend/app/api/routes/contributions.py",
    "backend/app/modules/actors/api/contribution_labels.py",
    "backend/app/modules/actors/contribution_labels.py",
    "backend/app/modules/authorization/contribution_read.py",
    "backend/app/modules/authorization/domain/contribution_reads.py",
    "backend/app/modules/authorization/domain/read_dispatch.py",
    "backend/app/modules/compensation/api/award_reads.py",
    "backend/app/modules/compensation/awards/read_repository.py",
    "backend/app/modules/contributions/api/records.py",
    "backend/app/modules/contributions/api/source_reads.py",
    "backend/app/modules/contributions/records/csv.py",
    "backend/app/modules/contributions/records/pagination.py",
    "backend/app/modules/contributions/records/read_facts.py",
    "backend/app/modules/contributions/records/read_repository.py",
    "backend/app/modules/contributions/records/read_service.py",
    "backend/app/modules/reviews/acceptance/read_repository.py",
    "backend/app/modules/reviews/api/acceptance_reads.py",
    "backend/app/modules/tasks/api/contribution_evidence.py",
    "backend/app/modules/tasks/contribution_evidence.py",
})
PILOT_04_REGISTRY_TARGETS = frozenset(
    {
        "backend/app/api/deps/checker_registry.py",
        "backend/app/modules/authorization/checker_registry_authorization.py",
        "backend/app/modules/authorization/domain/checker_registry.py",
        "backend/app/modules/checkers/api/external.py",
        "backend/app/modules/checkers/external_registry.py",
    }
)
PILOT_04_RUNTIME_TARGETS = frozenset(
    {
        "backend/app/adapters/checkers/external_service.py",
        "backend/app/interfaces/external_checker_execution.py",
        "backend/app/modules/artifacts/preparation.py",
    }
)
PILOT_04_DEFAULT_CHECKER_TARGETS = frozenset(
    {
        "backend/app/modules/checkers/api/default_checker.py",
        "backend/app/modules/checkers/default_checker.py",
    }
)
PILOT_04_RETIRED_CATALOGUE_TARGETS = frozenset(
    {
        "backend/app/modules/artifacts/pre_submit_attempts.py",
        "backend/app/modules/artifacts/pre_submit_evidence.py",
        "backend/app/modules/checkers/api/historical_post_submit.py",
        "backend/app/modules/checkers/api/policy_compilation.py",
        "backend/app/modules/checkers/api/post_submit.py",
        "backend/app/modules/checkers/api/pre_submit.py",
        "backend/app/modules/checkers/api/pre_submit_catalogue.py",
        "backend/app/modules/checkers/api/post_submit_catalogue.py",
        "backend/app/modules/checkers/catalogue.py",
        "backend/app/modules/checkers/compiler.py",
        "backend/app/modules/checkers/effective_plan.py",
        "backend/app/modules/checkers/post_submit_catalogue.py",
        "backend/app/modules/checkers/post_submit_implementations.py",
        "backend/app/modules/checkers/post_submit_contracts.py",
        "backend/app/modules/checkers/pre_submit_execution.py",
        "backend/app/modules/checkers/runner.py",
        "backend/app/modules/projects/post_submit_policy.py",
    }
)
PILOT_04_SELECTED_FLOW_TARGETS = frozenset(
    {
        "backend/app/modules/artifacts/selected_pre_submit_admission.py",
        "backend/app/modules/artifacts/selected_pre_submit_execution.py",
        "backend/app/modules/authorization/domain/pre_submit.py",
        "backend/app/modules/authorization/pre_submit_authorization.py",
        "backend/app/modules/checkers/api/canonical_values.py",
        "backend/app/modules/checkers/api/evaluation_contract.py",
        "backend/app/modules/checkers/api/external_policy.py",
        "backend/app/modules/checkers/api/material.py",
        "backend/app/modules/checkers/api/policy_custody.py",
        "backend/app/modules/checkers/api/pre_submit_material.py",
        "backend/app/modules/checkers/api/selected_post_submit.py",
        "backend/app/modules/checkers/api/selected_pre_submit.py",
        "backend/app/modules/checkers/api/historical_selected_pre_submit.py",
        "backend/app/modules/checkers/selected_post_submit_execution.py",
        "backend/app/modules/checkers/selected_pre_submit_coordination.py",
        "backend/app/modules/checkers/selected_pre_submit_execution.py",
    }
)
LOCAL_PILOT_HELPER_TARGETS = frozenset(
    {
        "backend/scripts/ensure_local_minio_bucket.py",
        "backend/scripts/issue_local_flow_token.py",
        "backend/scripts/local_flow_tokens.py",
    }
)
LOCAL_AGENT_LOOP_TARGETS = frozenset(
    {
        "backend/scripts/provision_local_service_actors.py",
        "backend/scripts/transition_review_lifecycle.py",
    }
)
COMPENSATION_UNIT_TARGETS = frozenset(
    {
        "backend/app/modules/contributions/api/compensation_units.py",
        "backend/app/modules/contributions/units/service.py",
        "backend/app/modules/contributions/units/models.py",
        "backend/scripts/provision_project_points.py",
    }
)
MODULE_PUBLIC_API_FOUNDATION_TARGETS = frozenset(
    {
        "backend/app/api/routes/artifact_submissions.py",
        "backend/app/modules/artifacts/api/review_packet.py",
        "backend/app/modules/artifacts/api/submission_admission.py",
        "backend/app/modules/artifacts/api/submission_feedback.py",
        "backend/app/modules/artifacts/submission_bindings.py",
        "backend/app/modules/checkers/api/pre_submit.py",
        "backend/app/modules/projects/api/locked_policy.py",
        "backend/app/modules/projects/locked_policy_repository.py",
        "backend/app/modules/tasks/api/submission_context.py",
        "backend/app/modules/tasks/api/ready_queue.py",
        "backend/app/modules/tasks/api/management_queue.py",
        "backend/app/modules/tasks/api/task_detail.py",
        "backend/app/modules/tasks/api/audit_evidence.py",
        "backend/app/modules/authorization/api/outbox_dispatch.py",
    }
)
CON_03C_STORAGE_TARGETS = frozenset({"backend/app/modules/contributions/records/models.py", "backend/app/modules/contributions/records/schemas.py", "backend/app/modules/compensation/awards/models.py"})
CON_07_PARTICIPATION_TARGETS = frozenset({
    "backend/app/modules/contributions/api/participation.py",
    "backend/app/modules/contributions/records/participant.py",
    "backend/app/modules/contributions/records/repository.py",
    "backend/app/modules/compensation/api/awards.py",
    "backend/app/modules/compensation/awards/participant.py",
})
ARCH_04E2A_ROUTING_AUTH_TARGETS = frozenset({
    "backend/app/modules/authorization/domain/post_submit_routing.py",
    "backend/app/modules/authorization/post_submit_routing_authorization.py",
})
AUTH_19A_SOURCE_CONTRACT_TARGETS = frozenset({
    "backend/app/modules/authorization/api/acceptance_source.py",
    "backend/app/modules/authorization/acceptance_source_contracts.py",
})
REV_12A4A_CONTROL_TARGETS = frozenset({
    "backend/app/modules/authorization/domain/lifecycle.py",
    "backend/app/modules/authorization/lifecycle_authorization.py",
    "backend/app/modules/authorization/prepared_lifecycle_replay.py",
    "backend/app/modules/authorization/prepared_admin_authority.py",
    "backend/app/modules/reviews/lifecycle/service.py",
})
REV_12A1_FENCE_TARGETS = frozenset({"backend/app/modules/reviews/api/lifecycle.py", "backend/app/modules/reviews/lifecycle/models.py", "backend/app/modules/reviews/lifecycle/fence.py"})
REV_04C_REMOVED_TARGETS = frozenset({"backend/app/modules/reviews/acceptance/schemas.py"})
REV_04C_PARTICIPATION_TARGETS = frozenset({
    "backend/app/modules/reviews/api/acceptance.py",
    "backend/app/modules/reviews/acceptance/repository.py",
    "backend/app/modules/reviews/acceptance/participant.py",
    "backend/app/modules/tasks/accepted_effects.py",
})
REV_04B_ACCEPTANCE_TARGETS = frozenset({"backend/app/modules/reviews/acceptance/models.py", "backend/app/modules/reviews/acceptance/schemas.py"})
REV_04A_SOURCE_TARGETS = frozenset({"backend/app/modules/reviews/decision/models.py", "backend/app/modules/reviews/decision/schemas.py"})
REV_03B_PACKET_TARGETS = frozenset({'backend/app/modules/reviews/packet/models.py', 'backend/app/modules/reviews/packet/repository.py', 'backend/app/modules/reviews/packet/schemas.py'})
SUBMISSION_INTAKE_REMOVED_TARGETS = frozenset({"backend/app/modules/tasks/submission_replay.py"})
SUBMISSION_INTAKE_FINALIZATION_TARGETS = frozenset({
    "backend/app/modules/tasks/submission_composition.py",
    "backend/app/modules/tasks/accepted_submission.py",
    "backend/app/modules/artifacts/intake/finalization.py",
})
ARCH_04E1BB6_DISPATCH_TARGETS = frozenset({
    "backend/app/modules/tasks/submission_dispatch.py",
    "backend/app/modules/tasks/submission_participants.py",
    "backend/app/modules/authorization/prepared_submission_replay.py",
})
ARCH_04E2B_OUTCOME_TARGETS = frozenset({
    "backend/app/adapters/tasks/routing_acceptance.py",
    "backend/app/modules/authorization/prepared_routing_replay.py",
    "backend/app/modules/tasks/api/routing_outcome.py",
    "backend/app/modules/tasks/post_submit_routing/outcome.py",
    "backend/app/modules/tasks/post_submit_routing/ports.py",
})
ARCH_04E1BB8_COMPLETION_TARGETS = frozenset({
    "backend/app/modules/tasks/evaluation_completion_delivery.py",
})
ARCH_04F3_REPLACEMENT_TARGETS = frozenset({
    "backend/app/modules/tasks/submission_context.py",
})
ARCH_04F4_RETRY_TARGETS = frozenset({
    "backend/app/api/deps/checker_recovery.py",
    "backend/app/modules/checkers/checker_retry.py",
    "backend/app/modules/authorization/checker_retry_authorization.py",
    "backend/app/modules/authorization/checker_retry_read.py",
    "backend/app/modules/authorization/domain/checker_retry.py",
    "backend/app/modules/authorization/domain/checker_retry_reads.py",
    "backend/app/modules/authorization/prepared_checker_retry_replay.py",
})
MANAGER_AUTHORED_GUIDE_RUNTIME_TARGETS = frozenset({
    "backend/app/adapters/project_agents/manager_authored.py",
})
OMNICORE_GUIDE_RUNTIME_TARGETS = frozenset({
    "backend/app/adapters/project_agents/omnicore_agent.py",
    "backend/app/adapters/project_agents/omnicore_profile.py",
    "backend/app/workers/project_setup_topology.py",
})
NEUTRAL_GUIDE_RUNTIME_REMOVED_TARGETS = frozenset({
    "backend/app/adapters/project_agents/openrouter_policy.py",
    "backend/app/modules/artifacts/zip_safety.py",
})

NEUTRAL_GUIDE_RUNTIME_TARGETS = frozenset({
    "backend/app/core/zip_safety.py",
    "backend/app/adapters/guide_document_tools/child.py",
    "backend/app/adapters/guide_document_tools/client.py",
    "backend/app/adapters/guide_document_tools/contracts.py",
    "backend/app/adapters/guide_document_tools/identity.py",
    "backend/app/adapters/guide_document_tools/parsing.py",
    "backend/app/adapters/guide_document_tools/service.py",
    "backend/app/adapters/project_agents/openai_profile.py",
    "backend/app/adapters/project_agents/result_validation.py",
    "backend/app/adapters/projects/guide_document_tools.py",
    "backend/app/interfaces/guide_document_tools.py",
})
GUIDE_COMPILATION_DRAFT_TARGETS = frozenset({
    "backend/app/modules/projects/api/retained_activation.py",
    "backend/app/adapters/project_agents/compilation_draft.py",
    "backend/app/modules/projects/guide_compilation/retained_evidence.py",
})
ARCH_04F5_DELIVERY_RECONCILIATION_TARGETS = frozenset({
    "backend/app/modules/authorization/domain/post_submit_deliveries.py",
    "backend/app/modules/authorization/post_submit_delivery_authorization.py",
    "backend/app/modules/authorization/post_submit_delivery_read.py",
    "backend/app/modules/checkers/api/delivery_reconciliation.py",
    "backend/app/modules/checkers/delivery_reconciliation.py",
    "backend/app/modules/checkers/delivery_reconciliation_handler.py",
})

ARCH_04E1BB7_DELIVERY_TARGETS = frozenset({
    "backend/app/modules/checkers/delivery_authority.py",
    "backend/app/modules/tasks/evaluation_delivery.py",
})
ARCH_04E1BB2_SOURCE_TARGETS = frozenset({"backend/app/modules/tasks/post_submit_routing/source.py"})
ARCH_04E1BB1_GUARD_TARGETS = frozenset({"backend/app/modules/tasks/post_submit_routing/evaluation_guard.py"})
ARCH_04E1BA_REQUEST_TARGETS = frozenset({"backend/app/modules/tasks/post_submit_routing/requests.py"})
OBSERVABILITY_FOUNDATION_TARGETS = frozenset(
    {
        "backend/app/adapters/observability.py",
        "backend/app/core/celery_observability.py",
        "backend/app/core/diagnostic_logging.py",
        "backend/app/core/observability.py",
        "backend/app/interfaces/observability.py",
    }
)
ARCH_04E1A_SOURCE_TARGETS = frozenset({
    "backend/app/modules/tasks/api/accepted_effects.py",
    "backend/app/modules/tasks/api/post_submit_routing.py",
    "backend/app/modules/tasks/post_submit_routing/models.py",
})

ARCH_04D2_AUTHORITY_TARGETS = frozenset({
    "backend/app/modules/authorization/domain/post_submit.py",
    "backend/app/modules/authorization/post_submit_authorization.py",
    "backend/app/modules/authorization/prepared_post_submit_replay.py",
})
ARCH_04D2_REMOVED_TARGETS = frozenset({
    "backend/app/modules/checkers/execution_authority.py",
})

ARCH_04C_EXECUTION_TARGETS = frozenset({
    "backend/app/modules/checkers/api/execution.py",
    "backend/app/modules/checkers/execution.py",
    "backend/app/modules/checkers/execution_authority.py",
    "backend/app/modules/checkers/execution_coordination.py",
    "backend/app/modules/checkers/execution_repository.py",
    "backend/app/modules/checkers/execution_results.py",
})
ARCH_04B2_OUTPUT_TARGETS = frozenset({
    "backend/app/modules/artifacts/checker_outputs.py",
    "backend/app/modules/artifacts/checker_output_custody.py",
    "backend/app/modules/artifacts/checker_output_bindings.py",
    "backend/app/modules/checkers/api/output_custody.py",
})
ARCH_04B_MATERIALIZATION_TARGETS = frozenset({
    "backend/app/modules/checkers/api/materialization.py",
    "backend/app/modules/artifacts/post_submit_materialization.py",
    "backend/app/modules/artifacts/post_submit_selection.py",
    "backend/app/modules/tasks/api/submitted_bundle.py",
    "backend/app/modules/tasks/submitted_bundle.py",
})
ARCH_04B_SEAM_REMOVED_TARGETS = frozenset({
    "backend/app/modules/artifacts/api/submission_materialization.py",
})
API_GUIDE_RETIRED_TARGETS = frozenset({
    "backend/app/modules/authorization/domain/prepared_submission_policy.py",
    "backend/app/modules/projects/submission_policy_mutation_service.py",
    "backend/app/modules/projects/sufficiency_mutation_repository.py",
    "backend/app/modules/projects/sufficiency_mutation_service.py",
})
SUBMISSION_PREPARATION_RETIRED_TARGETS = frozenset({
    "backend/app/api/routes/project_preparation_reads.py",
    "backend/app/api/deps/project_preparation_reads.py",
    "backend/app/modules/artifacts/preparation_reads.py",
    "backend/app/modules/artifacts/api/submission_preparation.py",
    "backend/app/modules/artifacts/submission_authorization.py",
    "backend/app/modules/artifacts/submission_custody.py",
    "backend/app/modules/artifacts/submission_materialization.py",
})
ARCH_04A_POST_SUBMIT_TARGETS = frozenset(
    {
        "backend/app/modules/checkers/api/post_submit.py",
        "backend/app/modules/checkers/api/post_submit_catalogue.py",
        "backend/app/modules/checkers/post_submit_contracts.py",
    }
)
ARCH_02F_SUBMISSION_COMPOSITION_TARGETS = frozenset(
    {
        "backend/app/modules/tasks/api/submission_command.py",
        "backend/app/modules/tasks/submission_composition.py",
    }
)
ARCH_02G_AUTH_PREPARATION_TARGETS = frozenset(
    {
        "backend/app/modules/authorization/artifact_project_authority.py",
        "backend/app/modules/authorization/pre_submit_materialization.py",
        "backend/app/modules/authorization/submission_preparation.py",
    }
)
ARCH_02H_AUTH_CONSUMPTION_TARGETS = frozenset(
    {
        "backend/app/modules/authorization/submission_consumption.py",
        "backend/app/modules/authorization/submission_creation_authorization.py",
    }
)
ARCH_CP02_ADAPTER_BINDING_TARGETS = frozenset(
    {
        "backend/app/modules/actors/api/compensation_adapter.py",
        "backend/app/modules/compensation/api/adapter_bindings.py",
        "backend/app/modules/compensation/repository.py",
        "backend/app/modules/compensation/service.py",
        "backend/app/modules/projects/api/compensation_binding.py",
    }
)
ARCH_CP02_CON_LIFECYCLE_TARGETS = frozenset(
    {
        "backend/app/modules/compensation/api/adapter_bindings.py",
        "backend/app/modules/compensation/repository.py",
        "backend/app/modules/compensation/service.py",
    }
)
ARCH_CP03A_OWNER_ELIGIBILITY_TARGETS = frozenset(
    {
        "backend/app/modules/actors/api/service_identities.py",
        "backend/app/modules/actors/compensation_adapter.py",
        "backend/app/modules/projects/compensation_binding.py",
    }
)
ARCH_CP03B_ADAPTER_BINDING_AUTH_TARGETS = frozenset(
    {
        "backend/app/adapters/auth/adapter_bindings.py",
        "backend/app/modules/authorization/adapter_binding_authorization.py",
        "backend/app/modules/authorization/domain/adapter_bindings.py",
        "backend/app/modules/authorization/domain/prepared_adapter_bindings.py",
    }
)
ARCH_CP04A_CONTRIBUTION_POLICY_TARGETS = frozenset(
    {
        "backend/app/modules/compensation/api/instruments.py",
        "backend/app/modules/compensation/api/policy_bindings.py",
        "backend/app/modules/compensation/policy_binding_service.py",
        "backend/app/modules/contributions/api/policies.py",
        "backend/app/modules/contributions/policy_validation.py",
        "backend/app/modules/contributions/repository.py",
        "backend/app/modules/contributions/service.py",
        "backend/app/modules/projects/api/contribution_policy.py",
        "backend/app/modules/projects/contribution_policy.py",
    }
)
ARCH_03A_GUIDE_CONTEXT_TARGETS = frozenset({
    "backend/app/modules/projects/locked_policy_projection.py",
    "backend/app/modules/projects/api/policy_lineage.py",
})
ARCH_03A_GUIDE_CONTEXT_REMOVED_TARGETS = frozenset({
    "backend/app/modules/projects/policy_lineage.py",
})

AUTH_18_PUBLIC_ACTIVATION_TARGETS = frozenset({
    "backend/app/api/deps/guide_activation.py",
    "backend/app/api/routes/guide_activation.py",
    "backend/app/modules/projects/api/guide_activation_context.py",
    "backend/app/modules/contributions/api/published_selection.py",
})

ARCH_CP07_GUIDE_ACTIVATION_TARGETS = frozenset({
    "backend/app/adapters/projects/contribution_validation.py",
    "backend/app/modules/projects/api/guide_activation.py",
    "backend/app/modules/projects/guide_activation/custody.py",
    "backend/app/modules/projects/guide_activation/service.py",
})

ARCH_CP06_SELECTED_POLICY_TARGETS = frozenset(
    {
        "backend/app/modules/contributions/api/validation.py",
        "backend/app/modules/contributions/policy_eligibility.py",
        "backend/app/modules/contributions/selected_policy_validation.py",
    }
)
ARCH_CP05A_PUBLIC_POLICY_TARGETS = frozenset({
    "backend/app/api/deps/contribution_policies.py",
    "backend/app/api/routes/contribution_policies.py",
    "backend/app/modules/contributions/api/policy_http.py",
})
ARCH_CP05_POLICY_AUTH_TARGETS = frozenset(
    {
        "backend/app/adapters/auth/contribution_policies.py",
        "backend/app/modules/authorization/contribution_policy_authorization.py",
        "backend/app/modules/authorization/domain/action_groups.py",
        "backend/app/modules/authorization/domain/contribution_policies.py",
        "backend/app/modules/authorization/domain/prepared_contribution_policies.py",
    }
)
ARCH_CP04B_CONTRIBUTION_POLICY_TARGETS = frozenset(
    {
        "backend/app/modules/contributions/policy_graph.py",
        "backend/app/modules/contributions/policy_mutation_support.py",
        "backend/app/modules/contributions/policy_publication.py",
    }
)
POL_03A_CALLABLE_TARGETS = frozenset(
    {
        "backend/app/modules/authorization/api/project_guide_compilation.py",
        "backend/app/modules/projects/guide_compilation/contracts.py",
        "backend/app/modules/projects/guide_compilation/repository.py",
        "backend/app/modules/projects/guide_compilation/service.py",
        "backend/app/modules/projects/guide_compilation/validation.py",
    }
)
POL_03B_REMOVED_TARGETS = frozenset(
    {"backend/app/modules/projects/guide_compilation/authorization.py"}
)
POL_03A_DECLARATIVE_MODEL_TARGET = (
    "backend/app/modules/projects/guide_compilation/models.py"
)
POL_04A_CALLABLE_TARGETS = frozenset(
    {
        "backend/app/modules/projects/guide_compilation/context.py",
        "backend/app/modules/projects/guide_compilation/orchestrator.py",
    }
)
POL_04A_PARTITION_TARGETS = frozenset(
    {
        "backend/app/modules/projects/api/guide_compilation.py",
        *POL_04A_CALLABLE_TARGETS,
    }
)
POL_04A2_CALLABLE_TARGETS = frozenset(
    {
        "backend/app/modules/authorization/api/project_setup_finalization.py",
        "backend/app/modules/projects/guide_compilation/custody_payloads.py",
        "backend/app/modules/projects/guide_compilation/finalization.py",
        "backend/app/modules/projects/guide_compilation/finalization_payloads.py",
        "backend/app/modules/projects/api/setup_identity.py",
    }
)
POL_04A3_CALLABLE_TARGETS = frozenset(
    {
        "backend/app/modules/authorization/api/project_guide_projections.py",
        "backend/app/modules/projects/guide_compilation/projection_payloads.py",
        "backend/app/modules/projects/guide_compilation/projections.py",
    }
)
POL_04A3_PARTITION_TARGETS = frozenset(
    {
        *POL_04A3_CALLABLE_TARGETS,
        "backend/app/modules/projects/api/guide_compilation_projections.py",
    }
)
AUTH_12H_PARTITION_TARGETS = frozenset({
    "backend/app/modules/authorization/domain/guide_activation.py",
    "backend/app/modules/authorization/guide_activation_authorization.py",
})

AUTH_12G_PARTITION_TARGETS = frozenset({
    'backend/app/modules/authorization/domain/post_policy.py',
    'backend/app/modules/authorization/post_policy_authorization.py',
})

AUTH_12F4_PARTITION_TARGETS = frozenset({
    'backend/app/modules/authorization/domain/guide_manager_resources.py',
    'backend/app/modules/authorization/domain/guide_proposals.py',
    'backend/app/modules/authorization/domain/prepared_submission_policy.py',
    'backend/app/modules/authorization/guide_proposal_authorization.py',
    'backend/app/modules/authorization/prepared_proposal_replay.py',
})

POL_07A_PARTITION_TARGETS = frozenset({
    "backend/app/modules/artifacts/pre_submit_attempts.py",
})

POL_06B_PARTITION_TARGETS = frozenset({
    'backend/app/api/deps/guide_proposal_http.py',
    'backend/app/api/deps/post_policy.py',
    'backend/app/api/routes/post_policy.py',
    'backend/app/modules/projects/post_policy/delivery.py',
    'backend/app/modules/projects/post_policy/queue.py',
    'backend/app/workers/post_policy.py',
})

POL_06A_PARTITION_TARGETS = frozenset({
    'backend/app/modules/authorization/api/post_policy.py',
    'backend/app/modules/projects/api/post_policy.py',
    'backend/app/modules/projects/post_policy/compiler.py',
    'backend/app/modules/projects/post_policy/correction.py',
    'backend/app/modules/projects/post_policy/custody.py',
    'backend/app/modules/projects/post_policy/models.py',
    'backend/app/modules/projects/post_policy/repository.py',
    'backend/app/modules/projects/post_policy/service.py',
})

POL_05B_PARTITION_TARGETS = frozenset({
    'backend/app/api/deps/guide_proposals.py',
    'backend/app/api/routes/guide_proposals.py',
    'backend/app/modules/projects/guide_compilation/correction_dispatch.py',
    'backend/app/modules/projects/guide_compilation/delivery_request.py',
})

POL_05A_PARTITION_TARGETS = frozenset({
    'backend/app/modules/authorization/api/guide_proposal_review.py',
    'backend/app/modules/checkers/api/artifact_paths.py',
    'backend/app/modules/checkers/api/policy_compilation.py',
    'backend/app/modules/projects/api/compilation_identity.py',
    'backend/app/modules/projects/api/guide_proposal_package.py',
    'backend/app/modules/projects/api/guide_proposals.py',
    'backend/app/modules/projects/guide_compilation/approval_custody.py',
    'backend/app/modules/projects/guide_compilation/correction_feedback.py',
    'backend/app/modules/projects/guide_compilation/correction_request.py',
    'backend/app/modules/projects/guide_compilation/proposal_approval.py',
    'backend/app/modules/projects/guide_compilation/proposal_authority.py',
    'backend/app/modules/projects/guide_compilation/proposal_correction.py',
    'backend/app/modules/projects/guide_compilation/proposal_repository.py',
    'backend/app/modules/projects/guide_compilation/proposal_service.py',
    'backend/app/modules/projects/guide_compilation/request_inputs.py',
})
POL_05A_REMOVED_TARGETS = frozenset({
    "backend/app/modules/projects/guide_compilation/automatic_request.py",
})

POL_04B1_PARTITION_TARGETS = frozenset(
    {"backend/app/modules/projects/guide_compilation/automatic_request.py"}
)
POL_04B_PARTITION_TARGETS = frozenset({
    'backend/app/adapters/project_agents/openai_workspace.py',
    'backend/app/adapters/project_agents/provider_resilience.py',
    'backend/app/core/project_guide_instructions.py',
    'backend/app/modules/projects/api/guide_documents.py',
        'backend/app/modules/projects/api/task_examples.py',
        'backend/app/modules/authorization/domain/guide_mutations.py',
        'backend/app/modules/authorization/domain/prepared_guide_mutations.py',
    'backend/app/modules/projects/guide_compilation/document_scope.py',
    'backend/app/interfaces/project_guide_runtime.py',
    'backend/app/modules/artifacts/guide_document_access.py',
    'backend/app/modules/artifacts/guide_documents.py',
    'backend/app/modules/checkers/api/pre_submit_catalogue.py',
    'backend/app/modules/projects/guide_compilation/diagnostics.py',
    'backend/app/modules/projects/guide_compilation/live.py',
    'backend/app/modules/projects/guide_compilation/runtime_resources.py',
    'backend/app/modules/projects/guide_compilation/source_state.py',
    'backend/scripts/guide_compilation_e2e.py',
})

POL_04B2_PARTITION_TARGETS = frozenset({
    "backend/app/modules/projects/document_upload.py",
})

POL_04B_REMOVED_TARGETS = frozenset({
    'backend/app/modules/artifacts/guide_bindings.py',
    'backend/app/modules/artifacts/guide_docx.py',
    'backend/app/modules/artifacts/guide_extraction.py',
    'backend/app/modules/artifacts/guide_extraction_service.py',
    'backend/app/modules/artifacts/guide_extraction_worker.py',
    'backend/app/modules/artifacts/guide_images.py',
    'backend/app/modules/artifacts/guide_materialization.py',
    'backend/app/modules/artifacts/guide_ooxml.py',
    'backend/app/modules/artifacts/guide_pdf.py',
    'backend/app/modules/artifacts/guide_pptx.py',
    'backend/app/modules/artifacts/guide_setup.py',
    'backend/app/modules/artifacts/guide_sufficiency_material.py',
    'backend/app/modules/artifacts/guide_xlsx.py',
    'backend/scripts/check_guide_extractor_dependencies.py',
    'backend/scripts/week2_api_e2e.py',
})


API_CONTRACT_CONSOLIDATION_TARGETS = frozenset({
    "backend/app/core/api_validation.py",
    "backend/app/api/task_import.py",
    "backend/app/modules/artifacts/api/submission_upload_authorization.py",
    "backend/app/modules/authorization/api/guide_document_upload_authorization.py",
    "backend/app/modules/authorization/api/submission_upload_authorization.py",
    "backend/app/modules/authorization/guide_document_upload_authorizations.py",
    "backend/app/modules/authorization/submission_upload_authorizations.py",
    "backend/app/modules/authorization/welcome_email.py",
    "backend/app/modules/tasks/api/task_input.py",
    "backend/app/modules/tasks/http_errors.py",
    "backend/scripts/incident_submission_api_drill.py",
})

API_DRILL_PARTITION_TARGETS = frozenset({
    "backend/scripts/guide_document_api_drill.py",
    "backend/scripts/external_api_drill.py",
    "backend/scripts/admin_api_drill.py",
    "backend/scripts/admin_guard_probe.py",
})
AUTH_12I_TARGETS = frozenset(
    {
        "backend/app/modules/authorization/domain/audit.py",
        "backend/app/modules/authorization/domain/guide_compilation.py",
        "backend/app/modules/authorization/domain/prepared_compilation.py",
        "backend/app/modules/authorization/domain/prepared_service.py",
        "backend/app/modules/authorization/domain/project_create.py",
        "backend/app/modules/authorization/guide_compilation.py",
    }
)
AUTH_12J_TARGETS = frozenset(
    {
        "backend/app/modules/authorization/domain/guide_compilation_projections.py",
        "backend/app/modules/authorization/guide_compilation_projections.py",
        "backend/app/modules/authorization/prepared_projection_replay.py",
    }
)
AUTH_12B2_TARGETS = frozenset(
    {
        "backend/app/modules/authorization/domain/audit_targets.py",
        "backend/app/modules/authorization/domain/project_setup_finalization.py",
        "backend/app/modules/authorization/domain/resource_digest.py",
        "backend/app/modules/authorization/project_setup_finalization.py",
    }
)
OUTBOX_IDENTITY_REMOVED_TARGETS = frozenset({
    "backend/app/modules/actors/service_identities.py",
})
V01_BASELINE_REMOVED_TARGETS = frozenset(
    {
        "backend/scripts/mutation_policy.py",
        "backend/app/modules/actors/legacy_classification.py",
        "backend/scripts/legacy_actor_classification.py",
        "backend/app/modules/actors/service_identity_migration.py",
        "backend/scripts/service_actor_identity_mapping.py",
    }
)
V01_BASELINE_ADDED_TARGETS = frozenset(
    {
        "backend/scripts/behavior_source.py",
        "backend/app/core/identifiers.py",
        "backend/scripts/identifier_inventory.py",
        "backend/scripts/record_id_collection.py",
        "backend/scripts/schema_baseline_manifest.py",
        "backend/scripts/schema_baseline_sql.py",
    }
)
TASK_PROJECT_AUTHORITY_TARGETS = frozenset(
    {
        "backend/app/modules/authorization/domain/task_authority.py",
        "backend/app/modules/authorization/task_authorization.py",
        "backend/app/modules/tasks/api/authorization.py",
        "backend/app/modules/tasks/api/transition_audit.py",
        "backend/app/modules/tasks/authorized_commands.py",
    }
)
TASK_COMMAND_REPLAY_TARGETS = frozenset({
    "backend/app/modules/tasks/command_replay.py",
})
PILOT_13_GUIDE_READ_TARGETS = frozenset({
    "backend/app/modules/artifacts/task_guide_documents.py",
    "backend/app/modules/tasks/api/guide_documents.py",
})
PILOT_02A_IMPORT_SOURCE_TARGETS = frozenset({
    "backend/app/modules/artifacts/api/task_import_source.py",
    "backend/app/api/routes/artifact_task_import_sources.py",
    "backend/app/modules/artifacts/task_import_sources.py",
    "backend/app/modules/authorization/domain/artifact_storage.py",
    "backend/app/modules/authorization/task_import_sources.py",
    "backend/app/modules/tasks/api/task_import.py",
})
PILOT_02B_ATOMIC_IMPORT_TARGETS = frozenset({
    "backend/app/modules/tasks/task_import_batches.py",
    "backend/app/modules/tasks/task_import_membership.py",
    "backend/app/modules/tasks/api/task_import_membership.py",
})
PILOT_02C_BULK_TRANSITION_TARGETS = frozenset({
    "backend/app/api/deps/task_batch_transitions.py",
    "backend/app/modules/tasks/api/task_batch_transition.py",
    "backend/app/modules/tasks/task_batch_transition/models.py",
    "backend/app/modules/tasks/task_batch_transition_router.py",
    "backend/app/modules/tasks/task_batch_transitions.py",
})
PROJECT_CATALOGUE_TARGETS = frozenset({
    "backend/app/api/deps/project_catalogue.py",
    "backend/app/api/routes/project_catalogue.py",
    "backend/app/modules/authorization/api/project_catalogue.py",
    "backend/app/modules/authorization/domain/project_catalogue.py",
    "backend/app/modules/authorization/project_catalogue.py",
})
SUBMISSION_INTAKE_TARGETS = frozenset({
    "backend/app/modules/artifacts/api/submission_command.py",
    "backend/app/modules/artifacts/intake/foreground_command.py",
    "backend/app/api/submission_intake.py",
    "backend/app/adapters/artifacts/source_cleanup.py",
    "backend/app/adapters/artifacts/source_cleanup_worker.py",
    "backend/app/workers/source_cleanup.py",
    "backend/app/workers/source_cleanup_topology.py",
    "backend/app/modules/artifacts/api/submission_cleanup.py",
    "backend/app/modules/artifacts/api/submission_finalization.py",
    "backend/app/modules/artifacts/api/submission_manifest.py",
    "backend/app/modules/artifacts/api/submission_recovery.py",
    "backend/app/modules/artifacts/intake/acceptance.py",
    "backend/app/modules/artifacts/intake/cleanup.py",
    "backend/app/modules/artifacts/intake/cleanup_execution.py",
    "backend/app/modules/artifacts/intake/finalization.py",
    "backend/app/modules/artifacts/intake/finalization_delivery.py",
    "backend/app/modules/artifacts/intake/progress.py",
    "backend/app/modules/artifacts/intake/recovery.py",
    "backend/app/modules/artifacts/intake/recovery_delivery.py",
    "backend/app/modules/artifacts/intake/registration.py",
    "backend/app/modules/artifacts/selected_pre_submit_source_contracts.py",
    "backend/app/modules/artifacts/selected_pre_submit_source_custody.py",
    "backend/app/modules/authorization/api/submission_cleanup.py",
    "backend/app/modules/authorization/api/submission_finalization.py",
    "backend/app/modules/authorization/domain/submission_recovery.py",
    "backend/app/modules/authorization/submission_recovery.py",
    "backend/app/modules/checkers/api/post_material_custody.py",
    "backend/app/modules/checkers/api/source_contracts.py",
    "backend/app/modules/checkers/selected_pre_submit_records.py",
    "backend/app/modules/tasks/accepted_submission.py",
    "backend/app/modules/artifacts/api/submission_intake.py",
    "backend/app/modules/artifacts/intake/models.py",
    "backend/app/modules/artifacts/intake/capacity.py",
    "backend/app/modules/artifacts/intake/streaming.py",
    "backend/app/modules/authorization/api/submission_intake.py",
    "backend/app/modules/authorization/domain/submission_intake.py",
    "backend/app/modules/authorization/prepared_preflight.py",
    "backend/app/modules/authorization/submission_intake.py",
    "backend/app/modules/artifacts/intake/foreground_admission.py",
    "backend/app/modules/artifacts/intake/foreground_lease.py",
    "backend/app/modules/artifacts/intake/foreground_upload.py",
    "backend/app/adapters/artifacts/local_submission_source.py",
    "backend/app/modules/artifacts/intake/repository.py",
    "backend/app/modules/tasks/api/intake_custody.py",
    "backend/app/modules/tasks/api/pending_submission.py",
    "backend/app/modules/tasks/intake_custody.py",
    "backend/app/adapters/submission_feedback_email.py",
    "backend/app/interfaces/submission_feedback_email.py",
    "backend/app/modules/tasks/post_submit_routing/feedback_email.py",
    "backend/app/adapters/runner.py",
    "backend/app/core/runner_endpoints.py",
})
FORGE_PROOF_FACTS_TARGETS = frozenset({
    "backend/app/adapters/github/app_facts.py",
    "backend/app/interfaces/forge_facts.py",
    "backend/app/modules/checkers/api/forge_locator.py",
})
# Keycloak MCP shares the same convention through the independent wheel; the
# backend-only partition no longer owns its former module location.
SHARED_ADAPTER_PACKAGE_REMOVED_TARGETS = frozenset({
    "backend/app/interfaces/external_services.py",
})
# WS-GHPROOF-001-04 replaced the GitHub-named port with the forge-neutral one.
FORGE_PROOF_FACTS_REMOVED_TARGETS = frozenset({"backend/app/interfaces/github_facts.py"})


class BehaviorOwnershipError(RuntimeError):
    """Catalogue input is unsafe, stale, incomplete, or ambiguous."""


def _json_bytes(value: Any) -> bytes:
    return (json.dumps(value, indent=2, sort_keys=True) + "\n").encode()


def _digest(value: Any) -> str:
    return hashlib.sha256(_json_bytes(value)).hexdigest()


def _git(root: Path, *arguments: str) -> str:
    result = subprocess.run(
        ["git", *arguments], cwd=root, text=True, capture_output=True, check=False
    )
    if result.returncode:
        raise BehaviorOwnershipError(f"git_command_failed:{arguments[0]}")
    return result.stdout.strip()


def _git_show_optional(root: Path, revision: str, path: str) -> str | None:
    result = subprocess.run(
        ["git", "show", f"{revision}:{path}"],
        cwd=root,
        text=True,
        capture_output=True,
        check=False,
    )
    return result.stdout if result.returncode == 0 else None


def eligible_targets(root: Path = ROOT) -> list[str]:
    """Return every tracked eligible module using mutation policy eligibility."""
    paths = _git(root, "ls-files", "backend/app", "backend/scripts").splitlines()
    return sorted(path for path in paths if _eligible_target(path))


def module_name(target: str) -> str:
    """Convert an eligible repository path to its import-qualified module."""
    _safe_path(target)
    if not _eligible_target(target):
        raise BehaviorOwnershipError("ineligible_target")
    return target.removeprefix("backend/").removesuffix(".py").replace("/", ".")


def callable_names(root: Path, target: str) -> list[str]:
    """Read exact callable names through mutation policy's AST implementation."""
    if not _regular_repository_file(root, target):
        raise BehaviorOwnershipError("unsafe_or_missing_target")
    try:
        source = (root / _safe_path(target)).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise BehaviorOwnershipError("unsafe_or_missing_target") from exc
    return sorted(item[2] for item in _callable_spans(source, module_name(target))[0])


def changed_callable_names(root: Path, base_sha: str, head_sha: str, target: str) -> list[str]:
    """Delegate exact changed-callable derivation to the mutation policy."""
    return changed_callables(root, base_sha, head_sha, target)


def group_for_target(target: str) -> str:
    """Assign one exact population group without wildcard authority."""
    if target == "backend/app/api/routes/artifact_task_import_sources.py":
        return "artifacts"
    if target in ARCH_CP02_CON_LIFECYCLE_TARGETS | CON_03C_STORAGE_TARGETS | CON_07_PARTICIPATION_TARGETS:
        return "lifecycle"
    if "/authorization/" in target or target.endswith("/auth.py"):
        return "auth"
    if "/artifacts/" in target or any(
        token in target for token in ("storage", "archive", "checker", "external_service")
    ):
        return "artifacts"
    if any(
        token in target
        for token in ("project", "task", "submission", "review", "contribution", "payment")
    ):
        return "lifecycle"
    return "shared"


def build_partition(root: Path = ROOT, *, base_commit: str | None = None) -> dict[str, Any]:
    """Build the canonical deterministic path partition."""
    resolved_base = base_commit or _git(root, "rev-parse", "HEAD")
    assignments = [
        {"group": group_for_target(target), "target": target}
        for target in eligible_targets(root)
    ]
    authority = {
        "schema": PARTITION_SCHEMA,
        "protected_base_commit": resolved_base,
        "assignments": assignments,
    }
    return {**authority, "authority_digest": _digest(authority)}


def _read_json(path: Path, error: str) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise BehaviorOwnershipError(error) from exc


def _validate_policy_lineage_relocation(trusted_targets: set[str], current_targets: set[str]) -> None:
    """Permit only the one-way relocation of the sole canonical policy hash owner."""
    old = "backend/app/modules/projects/policy_lineage.py"
    new = "backend/app/modules/projects/api/policy_lineage.py"
    before = (old in trusted_targets, new in trusted_targets)
    after = (old in current_targets, new in current_targets)
    if before == after == (False, False):
        return
    if (before, after) not in {
        ((True, False), (True, False)),
        ((True, False), (False, True)),
        ((False, True), (False, True)),
    }:
        raise BehaviorOwnershipError("untrusted_partition_change")


def _validate_additive_partition_transition(
    current: dict[str, Any],
    trusted: Any,
) -> None:
    """Allow only the exact approved module public-API foundation additions."""
    keys = {"schema", "protected_base_commit", "assignments", "authority_digest"}
    if not isinstance(trusted, dict) or set(trusted) != keys:
        raise BehaviorOwnershipError("invalid_trusted_partition")
    trusted_authority = {key: trusted[key] for key in trusted if key != "authority_digest"}
    if trusted.get("authority_digest") != _digest(trusted_authority):
        raise BehaviorOwnershipError("invalid_trusted_partition")
    if (
        trusted.get("schema") != current["schema"]
        or trusted.get("protected_base_commit") != current["protected_base_commit"]
        or not isinstance(trusted.get("assignments"), list)
    ):
        raise BehaviorOwnershipError("untrusted_partition_change")
    trusted_assignments = trusted["assignments"]
    trusted_targets: list[str] = []
    for item in trusted_assignments:
        if (
            not isinstance(item, dict)
            or set(item) != {"group", "target"}
            or item.get("group") not in GROUPS
            or not isinstance(item.get("target"), str)
        ):
            raise BehaviorOwnershipError("invalid_trusted_partition")
        trusted_targets.append(item["target"])
    if len(trusted_targets) != len(set(trusted_targets)):
        raise BehaviorOwnershipError("invalid_trusted_partition")
    current_assignments = current["assignments"]
    current_by_target = {item["target"]: item for item in current_assignments}
    _validate_policy_lineage_relocation(set(trusted_targets), set(current_by_target))
    removed = set(trusted_targets) - set(current_by_target)
    if (
        "backend/app/adapters/project_agents/openrouter_policy.py" in removed
        and not {
            "backend/app/adapters/checkers/openrouter_model_provider.py",
            "backend/app/adapters/model_usage/openrouter.py",
        }.issubset(current_by_target)
    ):
        raise BehaviorOwnershipError("untrusted_partition_change")
    if removed & REV_04C_REMOVED_TARGETS and (
        "backend/app/modules/reviews/api/acceptance.py" not in current_by_target
    ):
        raise BehaviorOwnershipError("untrusted_partition_change")
    if removed & AWS_ARTIFACT_PROOF_REMOVED_TARGETS and not AWS_DIRECT_USER_TARGETS.issubset(current_by_target):
        raise BehaviorOwnershipError("untrusted_partition_change")
    if removed & SUBMISSION_INTAKE_REMOVED_TARGETS and not SUBMISSION_INTAKE_FINALIZATION_TARGETS.issubset(current_by_target):
        raise BehaviorOwnershipError("untrusted_partition_change")
    if "backend/app/modules/artifacts/api/submission_preparation.py" in removed and (
        "backend/app/modules/artifacts/api/submission_feedback.py" not in current_by_target
    ):
        raise BehaviorOwnershipError("untrusted_partition_change")
    retained_trusted = [
        item for item in trusted_assignments if item["target"] not in removed
    ]
    if (
        trusted_targets != sorted(trusted_targets)
        or removed - (REWARD_RECOVERY_REMOVED_TARGETS | NEUTRAL_GUIDE_RUNTIME_REMOVED_TARGETS | REV_04C_REMOVED_TARGETS | ARCH_04D2_REMOVED_TARGETS | ARCH_03D_REMOVED_TARGETS | TASK_CHECKER_CLEANUP_REMOVED_TARGETS | ARCH_03C2_REMOVED_TARGETS | OUTBOX_IDENTITY_REMOVED_TARGETS | V01_BASELINE_REMOVED_TARGETS | POL_03B_REMOVED_TARGETS | POL_04B_REMOVED_TARGETS | POL_05A_REMOVED_TARGETS | ARCH_03A_GUIDE_CONTEXT_REMOVED_TARGETS | ARCH_04B_SEAM_REMOVED_TARGETS | SUBMISSION_PREPARATION_RETIRED_TARGETS | API_GUIDE_RETIRED_TARGETS | PILOT_04_RETIRED_CATALOGUE_TARGETS | FORGE_PROOF_FACTS_REMOVED_TARGETS | SHARED_ADAPTER_PACKAGE_REMOVED_TARGETS | AWS_ARTIFACT_PROOF_REMOVED_TARGETS | SUBMISSION_INTAKE_REMOVED_TARGETS)
        or [current_by_target[item["target"]] for item in retained_trusted]
        != retained_trusted
    ):
        raise BehaviorOwnershipError("untrusted_partition_change")
    additions = set(current_by_target) - set(trusted_targets)
    approved_additions = (
        AUTH_BOUNDARY_FOUNDATION_TARGETS | TASK_CHECKER_CLEANUP_TARGETS
        | PILOT_08_REVISION_TARGETS | FINANCE_REWARD_TARGETS | FULFILLMENT_ROOT_TARGETS
        | FULFILLMENT_EVIDENCE_TARGETS
        | FINANCE_STORAGE_TARGETS
        | FINANCE_WORKER_TARGETS
        | FINANCE_CORE_AND_PAYSTACK_TARGETS
        | PILOT_READ_1_TARGETS
        | AWS_DIRECT_USER_TARGETS
        | AUTH_ART_OPERATOR_TARGETS
        | CHECKER_MODEL_RUNTIME_TARGETS
        | CHECKER_TRIAL_RUNTIME_TARGETS
        | CHECKER_IMAGE_PUBLISH_TARGETS
        | TRUSTED_INTAKE_TARGETS
        | PILOT_READ_2_TARGETS
        | PILOT_READ_3_TARGETS
        | CON_02B_DELIVERY_TARGETS
        | AUTH_OUTBOX_02_TARGETS
        | ARCH_03C1_TARGETS
        | ARCH_03C2_TARGETS
        | ARCH_03C4_TARGETS
        | ARCH_03B9_TARGETS
        | CI_LANE_CATALOGUE_TARGETS
        | PILOT_04_REGISTRY_TARGETS
        | PILOT_10_EXPORT_TARGETS
        | PILOT_04_RUNTIME_TARGETS
        | PILOT_04_DEFAULT_CHECKER_TARGETS
        | PILOT_04_SELECTED_FLOW_TARGETS
        | LOCAL_PILOT_HELPER_TARGETS
        | LOCAL_AGENT_LOOP_TARGETS
        | COMPENSATION_UNIT_TARGETS
        | MODULE_BOUNDARY_FOUNDATION_TARGETS
        | MODULE_PUBLIC_API_FOUNDATION_TARGETS
        | POL_03A_CALLABLE_TARGETS
        | POL_04A_PARTITION_TARGETS
        | POL_04A2_CALLABLE_TARGETS
        | POL_04A3_PARTITION_TARGETS
        | POL_04B1_PARTITION_TARGETS
        | POL_04B_PARTITION_TARGETS
        | POL_04B2_PARTITION_TARGETS
        | AUTH_12F4_PARTITION_TARGETS
        | AUTH_12G_PARTITION_TARGETS
        | AUTH_12H_PARTITION_TARGETS
        | POL_05A_PARTITION_TARGETS
        | POL_05B_PARTITION_TARGETS
        | POL_06A_PARTITION_TARGETS
        | POL_06B_PARTITION_TARGETS
        | POL_07A_PARTITION_TARGETS

        | API_DRILL_PARTITION_TARGETS
        | API_CONTRACT_CONSOLIDATION_TARGETS
        | AUTH_12I_TARGETS
        | AUTH_12J_TARGETS
        | AUTH_12B2_TARGETS
        | ARCH_02F_SUBMISSION_COMPOSITION_TARGETS
        | ARCH_02G_AUTH_PREPARATION_TARGETS
        | ARCH_02H_AUTH_CONSUMPTION_TARGETS
        | ARCH_CP02_ADAPTER_BINDING_TARGETS
        | ARCH_CP03A_OWNER_ELIGIBILITY_TARGETS
        | ARCH_CP03B_ADAPTER_BINDING_AUTH_TARGETS
            | ARCH_CP04A_CONTRIBUTION_POLICY_TARGETS
            | ARCH_CP04B_CONTRIBUTION_POLICY_TARGETS
        | CON_03C_STORAGE_TARGETS
        | CON_07_PARTICIPATION_TARGETS
        | AUTH_19A_SOURCE_CONTRACT_TARGETS
        | ARCH_04E2A_ROUTING_AUTH_TARGETS
        | ARCH_04E2B_OUTCOME_TARGETS
        | REV_12A4A_CONTROL_TARGETS
        | REV_12A1_FENCE_TARGETS
        | REV_04C_PARTICIPATION_TARGETS
        | REV_04B_ACCEPTANCE_TARGETS
        | REV_04A_SOURCE_TARGETS
        | REV_03B_PACKET_TARGETS
            | ARCH_04E1BA_REQUEST_TARGETS
            | ARCH_04E1BB1_GUARD_TARGETS
            | ARCH_04E1BB2_SOURCE_TARGETS
            | ARCH_04E1BB6_DISPATCH_TARGETS
            | ARCH_04E1BB7_DELIVERY_TARGETS
            | ARCH_04E1BB8_COMPLETION_TARGETS
            | ARCH_04F3_REPLACEMENT_TARGETS
            | ARCH_04F4_RETRY_TARGETS
            | ARCH_04F5_DELIVERY_RECONCILIATION_TARGETS
            | MANAGER_AUTHORED_GUIDE_RUNTIME_TARGETS
            | OMNICORE_GUIDE_RUNTIME_TARGETS
            | GUIDE_COMPILATION_DRAFT_TARGETS
            | NEUTRAL_GUIDE_RUNTIME_TARGETS
            | OBSERVABILITY_FOUNDATION_TARGETS
        | ARCH_04E1A_SOURCE_TARGETS
        | ARCH_04D2_AUTHORITY_TARGETS
        | ARCH_04C_EXECUTION_TARGETS
        | ARCH_04B2_OUTPUT_TARGETS
        | ARCH_04B_MATERIALIZATION_TARGETS
        | ARCH_04A_POST_SUBMIT_TARGETS
        | ARCH_CP05_POLICY_AUTH_TARGETS
        | AUTH_18_PUBLIC_ACTIVATION_TARGETS
        | ARCH_CP05A_PUBLIC_POLICY_TARGETS
        | ARCH_CP06_SELECTED_POLICY_TARGETS
        | ARCH_CP07_GUIDE_ACTIVATION_TARGETS
        | ARCH_03A_GUIDE_CONTEXT_TARGETS
        | V01_BASELINE_ADDED_TARGETS
        | TASK_PROJECT_AUTHORITY_TARGETS
        | TASK_COMMAND_REPLAY_TARGETS
        | PILOT_13_GUIDE_READ_TARGETS
        | PILOT_02A_IMPORT_SOURCE_TARGETS
        | PILOT_02B_ATOMIC_IMPORT_TARGETS
        | PILOT_02C_BULK_TRANSITION_TARGETS
        | PROJECT_CATALOGUE_TARGETS
        | FORGE_PROOF_FACTS_TARGETS
        | SUBMISSION_INTAKE_TARGETS
        | frozenset(
            {
                "backend/app/api/routes/reviews.py",
                "backend/app/modules/artifacts/review_packet_service.py",
                "backend/app/modules/contributions/api/reviewer_participation.py",
                "backend/app/modules/contributions/records/reviewer_participant.py",
                "backend/app/modules/reviews/admission_delivery.py",
                "backend/app/modules/reviews/api/public.py",
                "backend/app/modules/reviews/decision/service.py",
                "backend/app/modules/reviews/service.py",
                "backend/app/modules/tasks/revision/human_revision.py",
                "backend/app/workers/reviews.py",
                "backend/app/workers/supervisor.py",
            }
        )
    )
    expected_additions = (approved_additions & additions) - set(trusted_targets)
    if POL_03A_DECLARATIVE_MODEL_TARGET in additions:
        expected_additions = expected_additions | {POL_03A_DECLARATIVE_MODEL_TARGET}
    if additions != expected_additions:
        raise BehaviorOwnershipError("untrusted_partition_change")
    if any(
        current_by_target[target]["group"] != group_for_target(target)
        for target in additions
    ):
        raise BehaviorOwnershipError("untrusted_partition_change")


def validate_partition(
    root: Path = ROOT,
    *,
    partition_path: Path | None = None,
    trusted_revision: str | None = "origin/main",
) -> dict[str, str]:
    """Validate exact partition completeness, digest, location, and custody."""
    expected_path = root / PARTITION_PATH
    path = partition_path or expected_path
    if not _regular_repository_file(root, PARTITION_PATH):
        raise BehaviorOwnershipError("unsafe_or_missing_partition")
    try:
        if path.resolve() != expected_path.resolve():
            raise BehaviorOwnershipError("relocated_partition")
    except OSError as exc:
        raise BehaviorOwnershipError("missing_partition") from exc
    value = _read_json(path, "invalid_partition_json")
    if not isinstance(value, dict) or set(value) != {
        "schema",
        "protected_base_commit",
        "assignments",
        "authority_digest",
    }:
        raise BehaviorOwnershipError("invalid_partition_shape")
    if value["schema"] != PARTITION_SCHEMA:
        raise BehaviorOwnershipError("unsupported_partition_schema")
    authority = {key: value[key] for key in value if key != "authority_digest"}
    if value["authority_digest"] != _digest(authority):
        raise BehaviorOwnershipError("partition_digest_mismatch")
    protected_base = value["protected_base_commit"]
    if not isinstance(protected_base, str) or len(protected_base) != 40 or any(
        character not in "0123456789abcdef" for character in protected_base
    ):
        raise BehaviorOwnershipError("invalid_partition_base_commit")
    if _git(root, "rev-parse", "--verify", f"{protected_base}^{{commit}}") != protected_base:
        raise BehaviorOwnershipError("missing_partition_base_commit")
    assignments = value["assignments"]
    if not isinstance(assignments, list):
        raise BehaviorOwnershipError("invalid_partition_assignments")
    targets: list[str] = []
    for item in assignments:
        if (
            not isinstance(item, dict)
            or set(item) != {"group", "target"}
            or item["group"] not in GROUPS
            or not isinstance(item["target"], str)
            or not _eligible_target(item["target"])
        ):
            raise BehaviorOwnershipError("invalid_partition_assignment")
        targets.append(item["target"])
    if len(targets) != len(set(targets)):
        raise BehaviorOwnershipError("duplicate_partition_target")
    expected = eligible_targets(root)
    if sorted(targets) != expected:
        raise BehaviorOwnershipError("partition_target_mismatch")
    expected_assignments = [
        {"group": group_for_target(target), "target": target} for target in expected
    ]
    if assignments != expected_assignments:
        raise BehaviorOwnershipError("partition_assignment_mismatch")
    if trusted_revision is not None:
        trusted = _git_show_optional(root, trusted_revision, PARTITION_PATH)
        if trusted is not None:
            try:
                trusted_value = json.loads(trusted)
            except json.JSONDecodeError as exc:
                raise BehaviorOwnershipError("invalid_trusted_partition") from exc
            if trusted_value != value:
                _validate_additive_partition_transition(value, trusted_value)
        else:
            raise BehaviorOwnershipError("trusted_partition_unavailable")
    return {item["target"]: item["group"] for item in assignments}


def load_schema(root: Path = ROOT) -> dict[str, Any]:
    """Load and verify the catalogue JSON Schema."""
    if not _regular_repository_file(root, SCHEMA_PATH):
        raise BehaviorOwnershipError("unsafe_or_missing_catalogue_schema")
    value = _read_json(root / SCHEMA_PATH, "invalid_catalogue_schema_json")
    try:
        Draft202012Validator.check_schema(value)
    except Exception as exc:  # jsonschema exposes version-specific subclasses
        raise BehaviorOwnershipError("invalid_catalogue_schema") from exc
    return value


def _catalogue_files(root: Path) -> list[Path]:
    base = root / ".ci/behavior-ownership"
    return sorted(
        path
        for path in base.glob("*/*.json")
        if path.is_file() and "examples" not in path.parts
    )


def _is_strictly_structural(root: Path, target: str) -> bool:
    if not _regular_repository_file(root, target):
        raise BehaviorOwnershipError("unsafe_or_missing_target")
    try:
        tree = ast.parse((root / target).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, SyntaxError) as exc:
        raise BehaviorOwnershipError("invalid_target_syntax") from exc
    forbidden = (
        ast.FunctionDef,
        ast.AsyncFunctionDef,
        ast.Call,
        ast.Await,
        ast.Yield,
        ast.YieldFrom,
        ast.If,
        ast.For,
        ast.AsyncFor,
        ast.While,
        ast.With,
        ast.AsyncWith,
        ast.Try,
        ast.Raise,
        ast.Match,
        ast.NamedExpr,
        ast.AugAssign,
        ast.Delete,
    )
    return not any(isinstance(node, forbidden) for node in ast.walk(tree))


def _validate_record_semantics(root: Path, record: dict[str, Any]) -> None:
    target = record["target"]
    actual_callables = set(callable_names(root, target))
    status = record["status"]
    if status != "reviewed" and "supersedes_behavior_id" in record:
        raise BehaviorOwnershipError("invalid_non_reviewed_supersession")
    if status == "structural_only":
        if actual_callables or not _is_strictly_structural(root, target):
            raise BehaviorOwnershipError("executable_structural_only")
        return
    for callable_name in record["callables"]:
        if CALLABLE_RE.fullmatch(callable_name) is None or callable_name not in actual_callables:
            raise BehaviorOwnershipError("missing_catalogue_callable")
    if len(record["callables"]) != len(set(record["callables"])):
        raise BehaviorOwnershipError("duplicate_catalogue_callable")
    if status == "reviewed":
        if not set(record["outcomes"]).issubset(OBSERVABLE_OUTCOMES):
            raise BehaviorOwnershipError("invalid_catalogue_outcome")
        if not set(record["boundaries"]).issubset(REAL_BOUNDARIES):
            raise BehaviorOwnershipError("invalid_catalogue_boundary")
        if any(OWNERSHIP_TEST_NODE_RE.fullmatch(node) is None for node in record["tests"]):
            raise BehaviorOwnershipError("invalid_catalogue_test")
        for node in record["tests"]:
            test_path = node.split("::", 1)[0]
            if not _regular_repository_file(root, test_path):
                raise BehaviorOwnershipError("missing_catalogue_test")


def _catalogue_at_revision(root: Path, revision: str) -> list[dict[str, Any]]:
    output = _git(root, "ls-tree", "-r", "--name-only", revision, "--", ".ci/behavior-ownership")
    records: list[dict[str, Any]] = []
    for path in output.splitlines():
        if not path.endswith(".json") or "/examples/" in path or path == PARTITION_PATH:
            continue
        source = _git_show_optional(root, revision, path)
        if source is None:
            raise BehaviorOwnershipError("missing_protected_record")
        try:
            value = json.loads(source)
        except json.JSONDecodeError as exc:
            raise BehaviorOwnershipError("invalid_protected_record") from exc
        if isinstance(value, dict):
            records.append(value)
    return records


def _validate_remaps(
    root: Path, records: list[dict[str, Any]], *, base_sha: str, head_sha: str
) -> None:
    protected = _catalogue_at_revision(root, base_sha)
    protected_by_id: dict[str, list[dict[str, Any]]] = {}
    for item in protected:
        protected_by_id.setdefault(item.get("behavior_id", ""), []).append(item)
    current_by_id = {item["behavior_id"]: item for item in records}
    for behavior_id, owners in protected_by_id.items():
        if len(owners) != 1:
            raise BehaviorOwnershipError("multiple_protected_owners")
        current = current_by_id.get(behavior_id)
        if current is not None and current != owners[0]:
            raise BehaviorOwnershipError("protected_owner_replacement")
    for record in records:
        superseded_id = record.get("supersedes_behavior_id")
        if superseded_id is None:
            continue
        owners = protected_by_id.get(superseded_id, [])
        if len(owners) != 1 or owners[0].get("status") != "reviewed":
            raise BehaviorOwnershipError("invalid_remap_ancestry")
        old = owners[0]
        if _git_show_optional(root, head_sha, old["target"]) is not None:
            raise BehaviorOwnershipError("protected_location_still_exists")
        if _git_show_optional(root, head_sha, record["target"]) is None:
            raise BehaviorOwnershipError("missing_remap_location")
        for field in ("tests", "outcomes", "boundaries"):
            if not set(old[field]).issubset(record[field]):
                raise BehaviorOwnershipError("narrowed_remap_evidence")
    for behavior_id, owners in protected_by_id.items():
        current = current_by_id.get(behavior_id)
        replacements = [
            item for item in records if item.get("supersedes_behavior_id") == behavior_id
        ]
        effective_count = int(current == owners[0]) + len(replacements)
        if effective_count == 0:
            raise BehaviorOwnershipError("missing_effective_owner")
        if effective_count > 1:
            raise BehaviorOwnershipError("multiple_effective_owners")


def validate_catalogue(
    root: Path = ROOT,
    *,
    group: str | None = None,
    trusted_revision: str = "origin/main",
    head_revision: str = "HEAD",
    run_tests: bool = False,
) -> dict[str, Any]:
    """Validate catalogue shape, exact bindings, identities, and completeness."""
    partition = validate_partition(root, trusted_revision=trusted_revision)
    if group is not None and group not in GROUPS:
        raise BehaviorOwnershipError("invalid_group")
    validator = Draft202012Validator(load_schema(root))
    all_records: list[dict[str, Any]] = []
    for path in _catalogue_files(root):
        relative = path.relative_to(root).as_posix()
        if not _regular_repository_file(root, relative):
            raise BehaviorOwnershipError("unsafe_catalogue_record")
        value = _read_json(path, "invalid_catalogue_json")
        errors = sorted(validator.iter_errors(value), key=lambda item: list(item.path))
        if errors:
            raise BehaviorOwnershipError(f"invalid_catalogue_record:{errors[0].json_path}")
        if partition.get(value["target"]) != value["group"]:
            raise BehaviorOwnershipError("wrong_catalogue_group")
        if path.parent.name != value["group"]:
            raise BehaviorOwnershipError("misplaced_catalogue_record")
        _validate_record_semantics(root, value)
        all_records.append(value)
    identities = [item["behavior_id"] for item in all_records]
    if len(identities) != len(set(identities)):
        raise BehaviorOwnershipError("duplicate_behavior_id")
    superseded = [
        item["supersedes_behavior_id"]
        for item in all_records
        if "supersedes_behavior_id" in item
    ]
    if len(superseded) != len(set(superseded)):
        raise BehaviorOwnershipError("duplicate_supersession")
    callable_owners = [
        (item["target"], callable_name)
        for item in all_records
        if item["status"] == "reviewed"
        for callable_name in item["callables"]
    ]
    if len(callable_owners) != len(set(callable_owners)):
        raise BehaviorOwnershipError("multiple_effective_callable_owners")
    partition_value = _read_json(root / PARTITION_PATH, "invalid_partition_json")
    _validate_remaps(
        root,
        all_records,
        base_sha=partition_value["protected_base_commit"],
        head_sha=head_revision,
    )
    records = [item for item in all_records if group in (None, item["group"])]
    reviewed_records = [item for item in records if item["status"] == "reviewed"]
    if reviewed_records:
        collection_code = _run_test_nodes(root, reviewed_records, collect_only=True)
        if collection_code:
            raise BehaviorOwnershipError("stale_catalogue_test")
        if run_tests and _run_test_nodes(root, reviewed_records, collect_only=False):
            raise BehaviorOwnershipError("owned_test_failure")
    covered = {item["target"] for item in records}
    expected = {target for target, assigned in partition.items() if group in (None, assigned)}
    unresolved = expected - covered
    if unresolved.intersection(
        AUTH_BOUNDARY_FOUNDATION_TARGETS
        | POL_03A_CALLABLE_TARGETS
        | POL_04A_CALLABLE_TARGETS
        | POL_04A2_CALLABLE_TARGETS
        | POL_04A3_CALLABLE_TARGETS
        | AUTH_12B2_TARGETS
    ):
        raise BehaviorOwnershipError("unresolved_auth_boundary_foundation")
    return {
        "schema": CATALOGUE_SCHEMA,
        "group": group,
        "reviewed": sum(item["status"] == "reviewed" for item in records),
        "candidates": sum(item["status"] == "candidate" for item in records),
        "structural_only": sum(item["status"] == "structural_only" for item in records),
        "unresolved": sorted(unresolved),
        "complete": expected == covered and all(item["status"] != "candidate" for item in records),
    }


def generate_candidates(root: Path = ROOT, *, group: str | None = None) -> dict[str, Any]:
    """Generate deterministic non-authoritative candidates and unresolved paths."""
    partition = validate_partition(root)
    if group is not None and group not in GROUPS:
        raise BehaviorOwnershipError("invalid_group")
    candidates = []
    unresolved = []
    for target, assigned in sorted(partition.items()):
        if group not in (None, assigned):
            continue
        names = callable_names(root, target)
        if not names:
            unresolved.append(
                {"group": assigned, "target": target, "reason": "structural review required"}
            )
            continue
        candidates.append(
            {
                "schema": CATALOGUE_SCHEMA,
                "behavior_id": "candidate:" + target.removeprefix("backend/").removesuffix(".py").replace("/", "."),
                "status": "candidate",
                "group": assigned,
                "target": target,
                "callables": names,
                "unresolved_reason": "reviewed tests, outcomes, and boundaries required",
            }
        )
    return {
        "schema": CATALOGUE_SCHEMA,
        "authoritative": False,
        "candidates": candidates,
        "unresolved": unresolved,
    }


def _write_exclusive(path: Path, data: bytes) -> None:
    """Write one private regular artifact without overwrite or symlink following."""
    if len(data) > CONTEXT_ARTIFACT_LIMIT_BYTES:
        raise BehaviorOwnershipError("context_evidence_too_large")
    if not path.parent.is_dir():
        raise BehaviorOwnershipError("invalid_context_output_parent")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    try:
        descriptor = os.open(path, flags, 0o600)
    except OSError as exc:
        raise BehaviorOwnershipError("context_output_exists_or_unsafe") from exc
    try:
        with os.fdopen(descriptor, "wb") as destination:
            destination.write(data)
    except OSError:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _tracked_at_revision(root: Path, revision: str, path: str) -> bool:
    """Return whether one safe repository path is tracked at the revision."""
    try:
        _safe_path(path)
    except SourceAnalysisError:
        return False
    result = subprocess.run(
        ["git", "cat-file", "-e", f"{revision}:{path}"],
        cwd=root,
        text=True,
        capture_output=True,
        check=False,
    )
    return result.returncode == 0


def _context_node_is_valid(node: object, test_module: str) -> bool:
    """Validate one backend-relative pytest node against the selected module."""
    if not isinstance(node, str) or any(character in node for character in "\x00\r\n"):
        return False
    try:
        return test_lanes._module_from_node(node) == test_module
    except test_lanes.LaneError:
        return False


def _context_target_is_valid(root: Path, target: object) -> bool:
    """Validate an eligible regular target without leaking policy exceptions."""
    if not isinstance(target, str):
        return False
    try:
        return _eligible_target(target) and _regular_repository_file(root, target)
    except SourceAnalysisError:
        return False


def _coverage_lines_by_context(
    coverage_path: Path, target_path: Path, completed_nodes: set[str]
) -> dict[str, set[int]]:
    """Read exact pytest contexts without exposing unrelated coverage metadata."""
    data = CoverageData(basename=str(coverage_path))
    try:
        data.read()
    except Exception as exc:
        raise BehaviorOwnershipError("invalid_context_coverage") from exc
    result: dict[str, set[int]] = {}
    for context in sorted(data.measured_contexts()):
        # Fixture setup/teardown contexts are deliberately excluded: they do
        # not prove that the test body executed the callable behavior.
        node = context.removesuffix("|run")
        if node not in completed_nodes:
            continue
        data.set_query_contexts([f"^{re.escape(context)}$"])
        lines = data.lines(str(target_path.resolve())) or []
        result.setdefault(node, set()).update(lines)
    data.set_query_contexts(None)
    if set(result) != completed_nodes:
        raise BehaviorOwnershipError("missing_test_context")
    return result


def _sanitize_context_environment(
    environment: dict[str, str], backend_root: Path
) -> dict[str, str]:
    """Retain only non-secret runtime and lane-custody environment values."""
    allowed = {
        "PATH",
        "VIRTUAL_ENV",
        "LANG",
        "LC_ALL",
        "TZ",
        "TMPDIR",
        test_lanes.COLLECTED_ENV,
        test_lanes.COMPLETED_ENV,
        test_lanes.SKIPPED_ENV,
        test_lanes.DESELECTED_ENV,
        test_lanes.HEAD_ENV,
        "PYTEST_DISABLE_PLUGIN_AUTOLOAD",
        "COVERAGE_FILE",
    }
    sanitized = {key: value for key, value in environment.items() if key in allowed}
    sanitized["PYTHONPATH"] = str(backend_root)
    return sanitized


def build_context_evidence(
    root: Path,
    *,
    target: str,
    test_module: str,
    output: Path,
    runtime_limit_seconds: float = CONTEXT_RUNTIME_LIMIT_SECONDS,
) -> dict[str, Any]:
    """Run one local context probe and emit non-authoritative evidence."""
    started = time.monotonic()
    if runtime_limit_seconds <= 0 or runtime_limit_seconds > CONTEXT_RUNTIME_LIMIT_SECONDS:
        raise BehaviorOwnershipError("invalid_context_runtime_limit")
    if not _regular_repository_file(root, target) or not _eligible_target(target):
        raise BehaviorOwnershipError("unsafe_or_missing_target")
    backend_root = root / "backend"
    if not test_lanes._safe_module_path(test_module):
        raise BehaviorOwnershipError("invalid_context_test_module")
    if test_module not in test_lanes.discover_test_modules(backend_root / "tests", backend_root):
        raise BehaviorOwnershipError("missing_context_test_module")
    head_sha = _git(root, "rev-parse", "HEAD")
    if not _tracked_at_revision(root, head_sha, target) or not _tracked_at_revision(
        root, head_sha, f"backend/{test_module}"
    ):
        raise BehaviorOwnershipError("untracked_context_input")
    if _git(root, "status", "--porcelain", "--untracked-files=all"):
        raise BehaviorOwnershipError("dirty_context_tree")
    if output.is_symlink() or any(
        parent.is_symlink() for parent in output.parents if parent.exists()
    ):
        raise BehaviorOwnershipError("context_output_exists_or_unsafe")
    try:
        output = output.resolve(strict=False)
    except OSError as exc:
        raise BehaviorOwnershipError("invalid_context_output") from exc
    if output.exists() or output.is_symlink():
        raise BehaviorOwnershipError("context_output_exists_or_unsafe")

    with tempfile.TemporaryDirectory(prefix="workstream-context-evidence-") as directory:
        metadata = Path(directory)
        remaining = runtime_limit_seconds - (time.monotonic() - started)
        if remaining <= 0:
            raise BehaviorOwnershipError("context_runtime_exceeded")
        try:
            collection_code, nodes, collection_deselected = test_lanes.collect_nodes(
                (test_module,),
                metadata,
                head_sha,
                base_environment=_sanitize_context_environment(os.environ, backend_root),
                timeout_seconds=remaining,
            )
        except subprocess.TimeoutExpired as exc:
            raise BehaviorOwnershipError("context_runtime_exceeded") from exc
        if collection_code != 0 or collection_deselected or not nodes:
            raise BehaviorOwnershipError("invalid_context_collection")
        coverage_path = metadata / ".coverage.context"
        lane = test_lanes.TestLane("context_evidence", (test_module,), requires_postgres=False)
        for suffix in ("collected", "completed", "skipped", "deselected"):
            test_lanes._exclusive_file(metadata / f"context.{suffix}.jsonl")
        environment = test_lanes.lane_environment(
            lane, metadata, coverage_path, "context", head_sha
        )
        environment = _sanitize_context_environment(environment, backend_root)
        command = [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            *test_lanes._plugin_args(),
            f"--cov={module_name(target)}",
            "--cov-report=",
            "--cov-context=test",
            *nodes,
        ]
        remaining = runtime_limit_seconds - (time.monotonic() - started)
        if remaining <= 0:
            raise BehaviorOwnershipError("context_runtime_exceeded")
        try:
            run = subprocess.run(
                command,
                cwd=backend_root,
                env=environment,
                check=False,
                timeout=remaining,
            )
        except subprocess.TimeoutExpired as exc:
            raise BehaviorOwnershipError("context_runtime_exceeded") from exc
        if run.returncode:
            raise BehaviorOwnershipError("context_test_failure")
        collected = test_lanes._read_nodes(metadata / "context.collected.jsonl")
        completed = test_lanes._read_nodes(metadata / "context.completed.jsonl")
        skipped = test_lanes._read_nodes(
            metadata / "context.skipped.jsonl", allow_empty=True
        )
        deselected = test_lanes._read_nodes(
            metadata / "context.deselected.jsonl", allow_empty=True
        )
        if collected != nodes or completed != nodes:
            raise BehaviorOwnershipError("incomplete_context_execution")
        if skipped or deselected:
            raise BehaviorOwnershipError("weakened_context_execution")
        if not coverage_path.is_file() or coverage_path.is_symlink():
            raise BehaviorOwnershipError("missing_context_coverage")
        lines_by_node = _coverage_lines_by_context(
            coverage_path, root / target, set(completed)
        )

    elapsed = time.monotonic() - started
    if elapsed > runtime_limit_seconds:
        raise BehaviorOwnershipError("context_runtime_exceeded")
    source = (root / target).read_text(encoding="utf-8")
    spans = _callable_spans(source, module_name(target))[0]
    callables = []
    for start_line, end_line, name in sorted(spans, key=lambda item: item[2]):
        node_lines = {
            node: sorted(line for line in lines if start_line <= line <= end_line)
            for node, lines in lines_by_node.items()
        }
        callables.append(
            {
                "callable": name,
                "start_line": start_line,
                "end_line": end_line,
                "contexts": [
                    {"nodeid": node, "lines": lines}
                    for node, lines in sorted(node_lines.items())
                    if lines
                ],
            }
        )
    authority = {
        "schema": CONTEXT_EVIDENCE_SCHEMA,
        "authoritative": False,
        "head_sha": head_sha,
        "lane": "context_evidence",
        "target": target,
        "test_module": test_module,
        "collection_complete": True,
        "execution_complete": True,
        "collected_nodes": nodes,
        "completed_nodes": completed,
        "skipped_nodes": skipped,
        "deselected_nodes": deselected,
        "callables": callables,
        "elapsed_seconds": round(elapsed, 3),
    }
    artifact = {**authority, "artifact_digest": _digest(authority)}
    _write_exclusive(output, _json_bytes(artifact))
    return artifact


def validate_context_evidence(
    root: Path, path: Path, *, head_revision: str = "HEAD"
) -> dict[str, Any]:
    """Validate one local context artifact as non-authoritative candidate input."""
    try:
        if not path.is_file() or path.is_symlink():
            raise BehaviorOwnershipError("unsafe_context_evidence")
        if path.stat().st_size > CONTEXT_ARTIFACT_LIMIT_BYTES:
            raise BehaviorOwnershipError("context_evidence_too_large")
    except OSError as exc:
        raise BehaviorOwnershipError("unsafe_context_evidence") from exc
    value = _read_json(path, "invalid_context_evidence_json")
    if not isinstance(value, dict) or set(value) != CONTEXT_EVIDENCE_KEYS:
        raise BehaviorOwnershipError("invalid_context_evidence_shape")
    if value["schema"] != CONTEXT_EVIDENCE_SCHEMA or value["authoritative"] is not False:
        raise BehaviorOwnershipError("invalid_context_evidence_schema")
    authority = {key: value[key] for key in value if key != "artifact_digest"}
    if value["artifact_digest"] != _digest(authority):
        raise BehaviorOwnershipError("context_evidence_digest_mismatch")
    if value["head_sha"] != _git(root, "rev-parse", head_revision):
        raise BehaviorOwnershipError("stale_context_evidence")
    head_sha = value["head_sha"]
    target = value["target"]
    test_module = value["test_module"]
    if (
        not isinstance(head_sha, str)
        or re.fullmatch(r"[0-9a-f]{40}", head_sha) is None
        or not _context_target_is_valid(root, target)
        or not _tracked_at_revision(root, head_revision, target)
        or not isinstance(test_module, str)
        or not test_lanes._safe_module_path(test_module)
        or test_module
        not in test_lanes.discover_test_modules(root / "backend/tests", root / "backend")
        or not _tracked_at_revision(root, head_revision, f"backend/{test_module}")
    ):
        raise BehaviorOwnershipError("invalid_context_identity")
    collected = value["collected_nodes"]
    completed = value["completed_nodes"]
    if (
        value["lane"] != "context_evidence"
        or value["collection_complete"] is not True
        or value["execution_complete"] is not True
        or not isinstance(collected, list)
        or not collected
        or any(not _context_node_is_valid(node, test_module) for node in collected)
        or not isinstance(completed, list)
        or any(not _context_node_is_valid(node, test_module) for node in completed)
        or collected != completed
        or len(collected) != len(set(collected))
    ):
        raise BehaviorOwnershipError("incomplete_context_evidence")
    skipped = value["skipped_nodes"]
    deselected = value["deselected_nodes"]
    if (
        not isinstance(skipped, list)
        or not isinstance(deselected, list)
        or any(not _context_node_is_valid(node, test_module) for node in skipped)
        or any(not _context_node_is_valid(node, test_module) for node in deselected)
        or skipped
        or deselected
    ):
        raise BehaviorOwnershipError("weakened_context_evidence")
    if (
        not isinstance(value["elapsed_seconds"], (int, float))
        or isinstance(value["elapsed_seconds"], bool)
        or value["elapsed_seconds"] < 0
        or value["elapsed_seconds"] > CONTEXT_RUNTIME_LIMIT_SECONDS
    ):
        raise BehaviorOwnershipError("invalid_context_elapsed")
    if not isinstance(value["callables"], list):
        raise BehaviorOwnershipError("invalid_context_callables")
    source = _git_show_optional(root, head_revision, target)
    if source is None:
        raise BehaviorOwnershipError("invalid_context_identity")
    actual_spans = {
        name: (start_line, end_line)
        for start_line, end_line, name in _callable_spans(
            source, module_name(target)
        )[0]
    }
    actual_callables = set(actual_spans)
    seen_callables: set[str] = set()
    for item in value["callables"]:
        if (
            not isinstance(item, dict)
            or set(item) != {"callable", "start_line", "end_line", "contexts"}
            or not isinstance(item["callable"], str)
            or CALLABLE_RE.fullmatch(item["callable"]) is None
            or item["callable"] not in actual_callables
            or item["callable"] in seen_callables
            or not isinstance(item["start_line"], int)
            or isinstance(item["start_line"], bool)
            or not isinstance(item["end_line"], int)
            or isinstance(item["end_line"], bool)
            or item["start_line"] > item["end_line"]
            or (item["start_line"], item["end_line"])
            != actual_spans[item["callable"]]
            or not isinstance(item["contexts"], list)
        ):
            raise BehaviorOwnershipError("invalid_context_callables")
        seen_callables.add(item["callable"])
        for context in item["contexts"]:
            if (
                not isinstance(context, dict)
                or set(context) != {"nodeid", "lines"}
                or context["nodeid"] not in completed
                or not isinstance(context["lines"], list)
                or not context["lines"]
                or any(
                    not isinstance(line, int)
                    or isinstance(line, bool)
                    or line < item["start_line"]
                    or line > item["end_line"]
                    for line in context["lines"]
                )
            ):
                raise BehaviorOwnershipError("invalid_context_callables")
    if seen_callables != actual_callables:
        raise BehaviorOwnershipError("incomplete_context_evidence")
    return {
        "schema": CONTEXT_EVIDENCE_SCHEMA,
        "authoritative": False,
        "head_sha": value["head_sha"],
        "target": value["target"],
        "test_module": value["test_module"],
        "callable_count": len(value["callables"]),
        "node_count": len(collected),
        "artifact_digest": value["artifact_digest"],
    }


def _run_test_nodes(
    root: Path, records: Iterable[dict[str, Any]], *, collect_only: bool
) -> int:
    nodes = sorted(
        {node for item in records if item.get("status") == "reviewed" for node in item["tests"]}
    )
    if not nodes:
        return 0
    arguments = [sys.executable, "-m", "pytest", "-q"]
    if collect_only:
        arguments.append("--collect-only")
    result = subprocess.run(
        [*arguments, *[node.removeprefix("backend/") for node in nodes]],
        cwd=root / "backend",
        check=False,
    )
    return result.returncode


def run_owned_tests(root: Path, records: Iterable[dict[str, Any]]) -> int:
    """Run exact reviewed test nodes; candidates and structural records are excluded."""
    return _run_test_nodes(root, records, collect_only=False)


def _main() -> int:
    parser = argparse.ArgumentParser()
    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser("inventory")
    candidate_parser = subparsers.add_parser("generate")
    candidate_parser.add_argument("--group", choices=GROUPS)
    validate_parser = subparsers.add_parser("validate")
    validate_parser.add_argument("--group", choices=GROUPS)
    validate_parser.add_argument("--trusted-revision")
    validate_parser.add_argument("--head-revision", default="HEAD")
    validate_parser.add_argument("--run-owned-tests", action="store_true")
    partition_parser = subparsers.add_parser("partition")
    partition_parser.add_argument("--base-commit")
    context_parser = subparsers.add_parser("context-evidence")
    context_parser.add_argument("--target", required=True)
    context_parser.add_argument("--test-module", required=True)
    context_parser.add_argument("--output", required=True, type=Path)
    context_validate_parser = subparsers.add_parser("validate-context-evidence")
    context_validate_parser.add_argument("--input", required=True, type=Path)
    context_validate_parser.add_argument("--head-revision", default="HEAD")
    args = parser.parse_args()
    try:
        if args.command == "inventory":
            result: Any = eligible_targets()
        elif args.command == "generate":
            result = generate_candidates(group=args.group)
        elif args.command == "partition":
            result = build_partition(base_commit=args.base_commit)
        elif args.command == "context-evidence":
            result = build_context_evidence(
                ROOT,
                target=args.target,
                test_module=args.test_module,
                output=args.output,
            )
        elif args.command == "validate-context-evidence":
            result = validate_context_evidence(
                ROOT, args.input, head_revision=args.head_revision
            )
        else:
            result = validate_catalogue(
                group=args.group,
                trusted_revision=args.trusted_revision or "origin/main",
                head_revision=args.head_revision,
                run_tests=args.run_owned_tests,
            )
    except BehaviorOwnershipError as exc:
        print(f"behavior_ownership_error:{exc}", file=sys.stderr)
        return 2
    print(_json_bytes(result).decode(), end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
