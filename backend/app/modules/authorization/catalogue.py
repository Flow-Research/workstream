"""Closed authorization identifiers and staged action metadata."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum, unique
from types import MappingProxyType

from app.modules.actors.api import SERVICE_IDENTITIES, ServiceIdentity


@unique
class PermissionId(StrEnum):
    """Closed product permission identifiers."""

    ACTOR_PROFILE_READ_SELF = "actor.profile.read_self"
    ACTOR_PROFILE_UPDATE_SELF = "actor.profile.update_self"
    ACTOR_PROFILE_READ_ANY = "actor.profile.read_any"
    ACTOR_PROFILE_SUSPEND = "actor.profile.suspend"
    ACTOR_PROFILE_REACTIVATE = "actor.profile.reactivate"
    ACTOR_PROFILE_DEACTIVATE = "actor.profile.deactivate"
    ACTOR_IDENTITY_LINK_READ = "actor.identity_link.read"
    ACTOR_IDENTITY_LINK_REVOKE = "actor.identity_link.revoke"
    ACTOR_IDENTITY_LINK_REACTIVATE = "actor.identity_link.reactivate"
    TASK_ASSIGNMENT_AUTHORITY_RECONCILE = "task.assignment.authority_reconcile"
    TASK_REVISION_EXPIRE = "task.revision.expire"
    TASK_REVISION_RECOVER = "task.revision.recover"
    TASK_POST_SUBMIT_ROUTE = "task.post_submit.route"
    CHECKER_PRE_SUBMIT_EXECUTE = "checker.pre_submit.execute"
    CHECKER_PRE_SUBMIT_FINALIZE = "checker.pre_submit.finalize"
    CHECKER_POST_SUBMIT_EXECUTE = "checker.post_submit.execute"
    CHECKER_POST_SUBMIT_FINALIZE = "checker.post_submit.finalize"
    CHECKER_MODEL_CALL_PREPARE = "checker.model_call.prepare"
    CHECKER_MODEL_CALL_DISPATCH = "checker.model_call.dispatch"
    CHECKER_MODEL_CALL_RECOVER = "checker.model_call.recover"
    CHECKER_MODEL_CALL_OBSERVE = "checker.model_call.observe"
    CHECKER_MODEL_CALL_COMPLETE = "checker.model_call.complete"
    CHECKER_MODEL_CALL_GRANT = "checker.model_call.grant"
    PROJECT_GUIDE_COMPILATION_MODEL_PREPARE = "project.guide_compilation.model.prepare"
    PROJECT_GUIDE_COMPILATION_MODEL_DISPATCH = "project.guide_compilation.model.dispatch"
    PROJECT_GUIDE_COMPILATION_MODEL_OBSERVE = "project.guide_compilation.model.observe"
    PROJECT_GUIDE_COMPILATION_MODEL_COMPLETE = "project.guide_compilation.model.complete"
    PROJECT_MODEL_PROFILE_MANAGE = "project.model_profile.manage"
    PROJECT_MODEL_BUDGET_MANAGE = "project.model_budget.manage"
    PROJECT_MODEL_CALL_RECOVERY_CHILD_AUTHORIZE = "project.model_call.recovery_child.authorize"
    OUTBOX_DISPATCH = "outbox.dispatch"
    ACTOR_SERVICE_PROVISION = "actor.service.provision"
    ADMIN_ROLE_READ = "admin_role.read"
    ADMIN_ROLE_GRANT = "admin_role.grant"
    ADMIN_ROLE_REVOKE = "admin_role.revoke"
    PROJECT_CREATE = "project.create"
    PROJECT_READ = "project.read"
    PROJECT_SETUP_DIAGNOSTIC_READ = "project.setup_diagnostic.read"
    PROJECT_EFFECTIVE_POLICY_READ = "project.effective_policy.read"
    PROJECT_UPDATE = "project.update"
    PROJECT_ARCHIVE = "project.archive"
    PROJECT_GUIDE_MANAGE = "project.guide.manage"
    PROJECT_EFFECTIVE_POLICY_MANAGE = "project.effective_policy.manage"
    PROJECT_TASK_MANAGE = "project.task.manage"
    PROJECT_REVIEW_POLICY_MANAGE = "project.review_policy.manage"
    PROJECT_ROLE_GRANT_READ = "project.role_grant.read"
    PROJECT_ROLE_GRANT_MANAGE = "project.role_grant.manage"
    PROJECT_GUIDE_COMPILATION_REQUEST = "project.guide_compilation.request"
    PROJECT_GUIDE_COMPILATION_EXECUTE = "project.guide_compilation.execute"
    TASK_QUEUE_READ = "task.queue.read"
    TASK_CLAIM = "task.claim"
    SUBMISSION_CREATE = "submission.create"
    SUBMISSION_READ_OWN = "submission.read_own"
    SUBMISSION_READ_FOR_REVIEW = "submission.read_for_review"
    REVIEW_QUEUE_READ = "review.queue.read"
    REVIEW_QUEUE_INSPECT = "review.queue.inspect"
    REVIEW_CLAIM = "review.claim"
    REVIEW_RELEASE = "review.release"
    REVIEW_DECLINE_PREFERENCE = "review.decline_preference"
    REVIEW_DECISION = "review.decision"
    REVIEW_LEASE_FORCE_RELEASE = "review.lease.force_release"
    REVIEW_CHAIN_READ = "review.chain.read"
    REVIEW_QUEUE_OVERRIDE = "review.queue.override"
    CONTRIBUTION_READ_SELF = "contribution.read_self"
    CONTRIBUTION_READ_PROJECT = "contribution.read_project"
    COMPENSATION_POLICY_MANAGE = "compensation.policy.manage"
    COMPENSATION_ADAPTER_BINDING_MANAGE = "compensation.adapter_binding.manage"
    COMPENSATION_AWARD_READ = "compensation.award.read"
    COMPENSATION_DELIVERY_RECONCILE = "compensation.delivery.reconcile"
    COMPENSATION_FULFILLMENT_REPORT = "compensation.fulfillment.report"
    COMPENSATION_FULFILLMENT_EXCEPTION_REPORT = "compensation.fulfillment.exception.report"
    COMPENSATION_FULFILLMENT_SOURCE_READ = "compensation.fulfillment.source.read"
    COMPENSATION_FULFILLMENT_READ = "compensation.fulfillment.read"
    COMPENSATION_FULFILLMENT_RECONCILE = "compensation.fulfillment.reconcile"
    COMPENSATION_FULFILLMENT_DISPATCH = "compensation.fulfillment.dispatch"
    COMPENSATION_FULFILLMENT_RECONCILE_EXECUTE = "compensation.fulfillment.reconcile.execute"
    FINANCE_SOURCE_READ = "finance.source.read"
    FINANCE_SOURCE_CONFIGURE = "finance.source.configure"
    FINANCE_BINDING_MANAGE = "finance.binding.manage"
    FINANCE_PAYEE_MANAGE = "finance.payee.manage"
    FINANCE_DESTINATION_MANAGE = "finance.destination.manage"
    FINANCE_RULE_MANAGE = "finance.rule.manage"
    FINANCE_ARRANGEMENT_MANAGE = "finance.arrangement.manage"
    FINANCE_OBLIGATION_READ = "finance.obligation.read"
    FINANCE_OBLIGATION_PLAN = "finance.obligation.plan"
    FINANCE_FULFILLMENT_AUTHORIZE = "finance.fulfillment.authorize"
    FINANCE_TRANSFER_OTP_SUBMIT = "finance.transfer.otp.submit"
    FINANCE_RECONCILIATION_REQUEST = "finance.reconciliation.request"
    FINANCE_OBLIGATION_ADMIT = "finance.obligation.admit"
    FINANCE_CAPABILITY_READ = "finance.capability.read"
    FINANCE_EQUIVALENT_READ = "finance.equivalent.read"
    FINANCE_OBLIGATION_PLAN_EXECUTE = "finance.obligation.plan.execute"
    FINANCE_DESTINATION_VERIFY = "finance.destination.verify"
    FINANCE_POINTS_CREDIT_EXECUTE = "finance.points.credit.execute"
    FINANCE_TRANSFER_DISPATCH = "finance.transfer.dispatch"
    FINANCE_TRANSFER_OBSERVE = "finance.transfer.observe"
    FINANCE_TRANSFER_RECONCILE_EXECUTE = "finance.transfer.reconcile.execute"
    FINANCE_CALLBACK_DISPATCH = "finance.callback.dispatch"
    FINANCE_PROVIDER_EVENT_ADMIT = "finance.provider_event.admit"
    OPERATIONS_STATUS_READ = "operations.status.read"
    OPERATIONS_TIMER_RUN = "operations.timer.run"
    OPERATIONS_RECONCILE_RUN = "operations.reconcile.run"
    OPERATIONS_OUTBOX_RETRY = "operations.outbox.retry"
    OPERATIONS_PROJECTION_REBUILD = "operations.projection.rebuild"
    OPERATIONS_SUBMISSION_GATE_REPAIR = "operations.submission_gate.repair"
    OPERATIONS_CHECKER_RETRY = "operations.checker.retry"
    ARTIFACT_BINDING_READ = "artifact.binding.read"
    ARTIFACT_REPLICA_READ = "artifact.replica.read"
    ARTIFACT_RECEIPT_READ = "artifact.receipt.read"
    ARTIFACT_VERIFICATION_JOB_READ = "artifact.verification_job.read"
    ARTIFACT_VERIFICATION_JOB_RETRY = "artifact.verification_job.retry"
    ARTIFACT_RECOVERY_ATTEMPT_READ = "artifact.recovery_attempt.read"
    ARTIFACT_AUDIT_READ = "artifact.audit.read"
    ARTIFACT_GUIDE_SOURCE_INGEST = "artifact.guide_source.ingest"
    ARTIFACT_BINDING_CREATE = "artifact.binding.create"
    ARTIFACT_VERIFICATION_EXECUTE = "artifact.verification.execute"
    ARTIFACT_PENDING_WORK_SCAN = "artifact.pending_work.scan"
    ARTIFACT_PUT_ATTEMPT_RESOLVE = "artifact.put_attempt.resolve"
    ARTIFACT_GUIDE_SOURCE_READ = "artifact.guide_source.read"
    ARTIFACT_CHECKER_INPUT_MATERIALIZE = "artifact.checker_input.materialize"
    ARTIFACT_CHECKER_OUTPUT_WRITE = "artifact.checker_output.write"
    ARTIFACT_REVIEW_PACKET_MATERIALIZE = "artifact.review_packet.materialize"
    AUDIT_READ = "audit.read"
    AUDIT_EXPORT = "audit.export"


@unique
class ActionId(StrEnum):
    """Closed action identifiers reserved by approved owner chunks."""

    TASK_SUBMISSION_LIST = "task.submission.list"
    SUBMISSION_READ = "submission.read"
    SUBMISSION_CHECKER_RUN_LIST = "submission.checker_run.list"
    CHECKER_RUN_READ = "checker_run.read"
    PROJECT_TASK_SUBMISSION_LIST = "project.task.submission.list"
    PROJECT_SUBMISSION_READ = "project.submission.read"
    PROJECT_SUBMISSION_CHECKER_RUN_LIST = "project.submission.checker_run.list"
    PROJECT_CHECKER_RUN_READ = "project.checker_run.read"
    TASK_QUEUE_READ = "task.queue.read"
    PROJECT_TASK_QUEUE_READ = "project.task.queue.read"
    OPERATIONS_TASK_QUEUE_READ = "operations.task.queue.read"
    PROJECT_TASK_CREATE = "project.task.create"
    PROJECT_TASK_IMPORT = "project.task.import"
    PROJECT_TASK_IMPORT_BATCH_READ = "project.task.import_batch.read"
    PROJECT_TASK_SCREEN = "project.task.screen"
    PROJECT_TASK_RELEASE = "project.task.release"
    PROJECT_TASK_REVISION_REPAIR = "project.task.revision.repair"
    TASK_CLAIM = "task.claim"
    TASK_READ = "task.read"
    TASK_SUBMISSION_REQUIREMENTS_READ = "task.submission_requirements.read"
    PROJECT_TASK_READ = "project.task.read"
    PROJECT_TASK_SUBMISSION_REQUIREMENTS_READ = "project.task.submission_requirements.read"
    PROJECT_TASK_LOCKED_CONTEXT_READ = "project.task.locked_context.read"
    OPERATIONS_TASK_LOCKED_CONTEXT_READ = "operations.task.locked_context.read"
    AUDIT_TASK_LOCKED_CONTEXT_READ = "audit.task.locked_context.read"
    AUDIT_TASK_EVIDENCE_READ = "audit.task.evidence.read"
    TASK_WORK_CONTEXT_READ = "task.work_context.read"
    TASK_GUIDE_READ = "task.guide.read"
    PROJECT_TASK_WORK_CONTEXT_READ = "project.task.work_context.read"

    ACTOR_PROFILE_READ_SELF = "actor.profile.read_self"
    ACTOR_PROFILE_UPDATE_SELF = "actor.profile.update_self"
    AUTHORIZATION_PERMISSION_CATALOGUE_READ = "authorization.permission_catalogue.read"
    AUTHORIZATION_ADMIN_ROLE_DEFINITIONS_READ = "authorization.admin_role_definitions.read"
    ADMIN_ROLE_GRANT_LIST = "admin_role_grant.list"
    ACTOR_ADMIN_ROLE_GRANT_HISTORY_READ = "actor.admin_role_grant_history.read"
    ADMIN_ROLE_GRANT_ISSUE = "admin_role_grant.issue"
    ADMIN_ROLE_GRANT_REVOKE = "admin_role_grant.revoke"
    ADMIN_ROLE_GRANT_BOOTSTRAP = "admin_role_grant.bootstrap"
    ACTOR_PROFILE_READ = "actor.profile.read"
    ACTOR_PROFILE_SUSPEND = "actor.profile.suspend"
    ACTOR_PROFILE_REACTIVATE = "actor.profile.reactivate"
    ACTOR_PROFILE_DEACTIVATE = "actor.profile.deactivate"
    ACTOR_IDENTITY_LINK_READ = "actor.identity_link.read"
    ACTOR_IDENTITY_LINK_REVOKE = "actor.identity_link.revoke"
    ACTOR_IDENTITY_LINK_REACTIVATE = "actor.identity_link.reactivate"
    TASK_ASSIGNMENT_AUTHORITY_RECONCILE = "task.assignment.authority_reconcile"
    TASK_REVISION_EXPIRE = "task.revision.expire"
    TASK_REVISION_RECOVER = "task.revision.recover"
    TASK_POST_SUBMIT_ROUTE = "task.post_submit.route"
    CHECKER_PRE_SUBMIT_EXECUTE = "checker.pre_submit.execute"
    CHECKER_PRE_SUBMIT_FINALIZE = "checker.pre_submit.finalize"
    CHECKER_POST_SUBMIT_EXECUTE = "checker.post_submit.execute"
    CHECKER_POST_SUBMIT_FINALIZE = "checker.post_submit.finalize"
    CHECKER_MODEL_CALL_PREPARE = "checker.model_call.prepare"
    CHECKER_MODEL_CALL_DISPATCH = "checker.model_call.dispatch"
    CHECKER_MODEL_CALL_RECOVER = "checker.model_call.recover"
    CHECKER_MODEL_CALL_OBSERVE = "checker.model_call.observe"
    CHECKER_MODEL_CALL_COMPLETE = "checker.model_call.complete"
    CHECKER_MODEL_CALL_GRANT = "checker.model_call.grant"
    PROJECT_GUIDE_COMPILATION_MODEL_PREPARE = "project.guide_compilation.model.prepare"
    PROJECT_GUIDE_COMPILATION_MODEL_DISPATCH = "project.guide_compilation.model.dispatch"
    PROJECT_GUIDE_COMPILATION_MODEL_OBSERVE = "project.guide_compilation.model.observe"
    PROJECT_GUIDE_COMPILATION_MODEL_COMPLETE = "project.guide_compilation.model.complete"
    PROJECT_MODEL_PROFILE_PROVISION = "project.model_profile.provision"
    PROJECT_MODEL_BUDGET_CONFIGURE = "project.model_budget.configure"
    PROJECT_MODEL_USAGE_READ = "project.model_usage.read"
    PROJECT_MODEL_CALL_RECOVERY_CHILD_AUTHORIZE = "project.model_call.recovery_child.authorize"
    OUTBOX_DISPATCH = "outbox.dispatch"
    ACTOR_SERVICE_PROVISION = "actor.service.provision"
    PROJECT_CONTRIBUTOR_CANDIDATE_LIST = "project.contributor_candidate.list"
    PROJECT_ROLE_GRANT_LIST = "project_role_grant.list"
    PROJECT_ROLE_GRANT_READ = "project_role_grant.read"
    PROJECT_ROLE_GRANT_ISSUE = "project_role_grant.issue"
    PROJECT_ROLE_GRANT_REVOKE = "project_role_grant.revoke"
    PROJECT_READ = "project.read"
    PROJECT_CATALOGUE_LIST = "project.catalogue.list"
    ACTOR_AUTHORIZATION_CONTEXT_READ = "actor.authorization_context.read"
    PROJECT_SETUP_RUN_READ = "project.setup_run.read"
    PROJECT_GUIDE_SUFFICIENCY_REPORT_LIST = "project.guide_sufficiency_report.list"
    PROJECT_GUIDE_SUFFICIENCY_REPORT_READ = "project.guide_sufficiency_report.read"
    PROJECT_SUBMISSION_ARTIFACT_POLICY_LIST = "project.submission_artifact_policy.list"
    PROJECT_SUBMISSION_ARTIFACT_POLICY_READ = "project.submission_artifact_policy.read"
    PROJECT_EFFECTIVE_SUBMISSION_ARTIFACT_POLICY_READ = (
        "project.effective_submission_artifact_policy.read"
    )
    PROJECT_PRE_SUBMIT_CHECKER_POLICY_READ = "project.pre_submit_checker_policy.read"
    PROJECT_ACTIVE_GUIDE_READ = "project.active_guide.read"
    PROJECT_CREATE = "project.create"
    PROJECT_GUIDE_CREATE = "project.guide.create"
    PROJECT_GUIDE_UPDATE = "project.guide.update"
    PROJECT_GUIDE_SOURCE_SNAPSHOT_CREATE = "project.guide_source_snapshot.create"
    PROJECT_GUIDE_COMPILATION_REQUEST = "project.guide_compilation.request"
    PROJECT_GUIDE_COMPILATION_REVIEW_PACKAGE_READ = "project.guide_compilation.review_package.read"
    PROJECT_GUIDE_COMPILATION_CORRECTION_REQUEST = "project.guide_compilation.correction.request"
    PROJECT_GUIDE_COMPILATION_REQUEST_AUTOMATIC = "project.guide_compilation.request_automatic"
    PROJECT_GUIDE_COMPILATION_EXECUTE = "project.guide_compilation.execute"
    PROJECT_REVIEW_POLICY_UPDATE = "project.review_policy.update"
    PROJECT_REVISION_POLICY_UPDATE = "project.revision_policy.update"
    PROJECT_GUIDE_SUFFICIENCY_REPORT_CREATE = "project.guide_sufficiency_report.create"
    PROJECT_GUIDE_SUFFICIENCY_RUN = "project.guide_sufficiency.run"
    PROJECT_GUIDE_SUFFICIENCY_WARNINGS_ACKNOWLEDGE = (
        "project.guide_sufficiency.warnings.acknowledge"
    )
    PROJECT_SUBMISSION_ARTIFACT_POLICY_CREATE = "project.submission_artifact_policy.create"
    PROJECT_SUBMISSION_ARTIFACT_POLICY_DERIVE = "project.submission_artifact_policy.derive"
    PROJECT_SUBMISSION_ARTIFACT_POLICY_UPDATE = "project.submission_artifact_policy.update"
    PROJECT_SUBMISSION_ARTIFACT_POLICY_APPROVE = "project.submission_artifact_policy.approve"
    PROJECT_POST_SUBMIT_CHECKER_POLICY_APPROVE = "project.post_submit_checker_policy.approve"
    PROJECT_POST_SUBMIT_CHECKER_POLICY_CORRECTION_REQUEST = (
        "project.post_submit_checker_policy.correction.request"
    )
    PROJECT_POST_SUBMIT_CHECKER_POLICY_DERIVE = "project.post_submit_checker_policy.derive"
    PROJECT_SETUP_RUN_UPDATE = "project.setup_run.update"
    PROJECT_GUIDE_ACTIVATE = "project.guide.activate"
    OPERATIONS_SUBMISSION_GATE_REPAIR = "operations.submission_gate.repair"
    OPERATIONS_CHECKER_RETRY = "operations.checker.retry"
    OPERATIONS_CHECKER_RETRY_SOURCE_LIST = "operations.checker_retry_source.list"
    OPERATIONS_POST_SUBMIT_DELIVERY_LIST = "operations.post_submit_delivery.list"
    OPERATIONS_POST_SUBMIT_DELIVERY_RECONCILE = "operations.post_submit_delivery.reconcile"
    SUBMISSION_CREATE = "submission.create"
    REVIEW_QUEUE_READ = "review.queue.read"
    REVIEW_QUEUE_INSPECT = "review.queue.inspect"
    REVIEW_CLAIM = "review.claim"
    REVIEW_RELEASE = "review.release"
    REVIEW_DECLINE_PREFERENCE = "review.decline_preference"
    REVIEW_PREFERENCE_EXPIRY_RUN = "review.preference_expiry.run"
    REVIEW_LEASE_EXPIRY_RUN = "review.lease_expiry.run"
    REVIEW_CONTEXT_READ = "review.context.read"
    REVIEW_CHAIN_READ = "review.chain.read"
    REVIEW_FINDING_EVIDENCE_INGEST = "review.finding_evidence.ingest"
    REVIEW_DECISION = "review.decision"
    REVIEW_FINDING_RESPONSE_EVIDENCE_INGEST = "review.finding_response_evidence.ingest"
    REVIEW_LEASE_FORCE_RELEASE = "review.lease.force_release"
    REVIEW_QUEUE_ROUTING_OVERRIDE = "review.queue.routing.override"
    REVIEW_QUEUE_ROUTING_CORRECT = "review.queue.routing.correct"
    REVIEW_QUEUE_CLOSE = "review.queue.close"
    REVIEW_RECONCILE_RUN = "review.reconcile.run"
    REVIEW_ARTIFACT_REFERENCE_RECONCILE = "review.artifact_reference.reconcile"
    REVIEW_PROJECTION_REBUILD = "review.projection.rebuild"
    REVIEW_REVISION_CONTEXT_REPAIR = "review.revision_context.repair"
    REVIEW_REVISION_CONTEXT_LEGACY_CLOSE = "review.revision_context.legacy_close"
    REVIEW_LIFECYCLE_ACTIVATION_MANAGE = "review.lifecycle.activation.manage"
    ARTIFACT_BINDING_READ = "artifact.binding.read"
    ARTIFACT_REPLICA_READ = "artifact.replica.read"
    ARTIFACT_RECEIPT_READ = "artifact.receipt.read"
    ARTIFACT_VERIFICATION_JOB_READ = "artifact.verification_job.read"
    ARTIFACT_VERIFICATION_JOB_RETRY = "artifact.verification_job.retry"
    ARTIFACT_RECOVERY_ATTEMPT_READ = "artifact.recovery_attempt.read"
    ARTIFACT_AUDIT_READ = "artifact.audit.read"
    OPERATIONS_ARTIFACT_STORAGE_ADMISSION_READ = "operations.artifact_storage_admission.read"
    ARTIFACT_GUIDE_SOURCE_INGEST = "artifact.guide_source.ingest"
    ARTIFACT_TASK_IMPORT_SOURCE_DECLARE = "artifact.task_import_source.declare"
    ARTIFACT_TASK_IMPORT_SOURCE_UPLOAD = "artifact.task_import_source.upload"
    ARTIFACT_TASK_IMPORT_SOURCE_READ = "artifact.task_import_source.read"
    ARTIFACT_GUIDE_SOURCE_READ = "artifact.guide_source.read"
    ARTIFACT_SUBMISSION_BUNDLE_PREPARE = "artifact.submission_bundle.prepare"
    ARTIFACT_SUBMISSION_BINDING_CREATE = "artifact.submission.binding.create"
    ARTIFACT_CHECKER_OUTPUT_BINDING_CREATE = "artifact.checker_output.binding.create"
    ARTIFACT_VERIFICATION_EXECUTE = "artifact.verification.execute"
    ARTIFACT_PENDING_WORK_SCAN = "artifact.pending_work.scan"
    ARTIFACT_PUT_ATTEMPT_RESOLVE = "artifact.put_attempt.resolve"
    ARTIFACT_PRE_SUBMIT_CHECKER_INPUT_MATERIALIZE = "artifact.pre_submit.checker_input.materialize"
    ARTIFACT_POST_SUBMIT_CHECKER_INPUT_MATERIALIZE = (
        "artifact.post_submit.checker_input.materialize"
    )
    ARTIFACT_CHECKER_OUTPUT_WRITE = "artifact.checker_output.write"
    ARTIFACT_REVIEW_PACKET_MATERIALIZE = "artifact.review_packet.materialize"
    ARTIFACT_REVIEW_EVIDENCE_BINDING_CREATE = "artifact.review_evidence.binding.create"
    CHECKER_REGISTRY_READ = "checker.registry.read"
    CHECKER_REGISTRY_REGISTER = "checker.registry.register"
    COMPENSATION_ADAPTER_BINDING_READ = "compensation.adapter_binding.read"
    COMPENSATION_ADAPTER_BINDING_CREATE = "compensation.adapter_binding.create"
    COMPENSATION_ADAPTER_BINDING_SUSPEND = "compensation.adapter_binding.suspend"
    COMPENSATION_ADAPTER_BINDING_RESUME = "compensation.adapter_binding.resume"
    COMPENSATION_FULFILLMENT_REPORT = "compensation.fulfillment.report"
    COMPENSATION_FULFILLMENT_EXCEPTION_REPORT = "compensation.fulfillment.exception.report"
    COMPENSATION_FULFILLMENT_SOURCE_READ = "compensation.fulfillment.source.read"
    COMPENSATION_FULFILLMENT_READ = "compensation.fulfillment.read"
    COMPENSATION_FULFILLMENT_RECONCILE_REQUEST = "compensation.fulfillment.reconcile.request"
    COMPENSATION_FULFILLMENT_RECONCILE_READ = "compensation.fulfillment.reconcile.read"
    COMPENSATION_FULFILLMENT_DISPATCH = "compensation.fulfillment.dispatch"
    COMPENSATION_FULFILLMENT_RECONCILE_EXECUTE = "compensation.fulfillment.reconcile.execute"
    FINANCE_SOURCE_READ = "finance.source.read"
    FINANCE_SOURCE_CONFIGURE = "finance.source.configure"
    FINANCE_BINDING_READ = "finance.binding.read"
    FINANCE_BINDING_CONFIGURE = "finance.binding.configure"
    FINANCE_PROJECT_EXECUTION_CONFIGURE = "finance.project.execution.configure"
    FINANCE_PAYEE_CREATE = "finance.payee.create"
    FINANCE_PAYEE_READ = "finance.payee.read"
    FINANCE_PAYEE_SUSPENSION_CONFIGURE = "finance.payee.suspension.configure"
    FINANCE_DESTINATION_CREATE = "finance.destination.create"
    FINANCE_DESTINATION_ACTIVATE = "finance.destination.activate"
    FINANCE_DESTINATION_REVOKE = "finance.destination.revoke"
    FINANCE_RULE_CREATE_DRAFT = "finance.rule.create_draft"
    FINANCE_RULE_UPDATE_DRAFT = "finance.rule.update_draft"
    FINANCE_RULE_PUBLISH = "finance.rule.publish"
    FINANCE_RULE_READ = "finance.rule.read"
    FINANCE_RULE_LIST = "finance.rule.list"
    FINANCE_ARRANGEMENT_CREATE = "finance.arrangement.create"
    FINANCE_OBLIGATION_LIST = "finance.obligation.list"
    FINANCE_OBLIGATION_READ = "finance.obligation.read"
    FINANCE_OBLIGATION_PLAN_REQUEST = "finance.obligation.plan.request"
    FINANCE_PLAN_REPLACE = "finance.plan.replace"
    FINANCE_FULFILLMENT_AUTHORIZE = "finance.fulfillment.authorize"
    FINANCE_RECONCILIATION_REQUEST = "finance.reconciliation.request"
    FINANCE_TRANSFER_OTP_SUBMIT = "finance.transfer.otp.submit"
    FINANCE_OBLIGATION_ADMIT = "finance.obligation.admit"
    FINANCE_CAPABILITY_READ = "finance.capability.read"
    FINANCE_EQUIVALENT_READ = "finance.equivalent.read"
    FINANCE_OBLIGATION_PLAN_EXECUTE = "finance.obligation.plan.execute"
    FINANCE_DESTINATION_VERIFY = "finance.destination.verify"
    FINANCE_POINTS_CREDIT_EXECUTE = "finance.points.credit.execute"
    FINANCE_TRANSFER_DISPATCH = "finance.transfer.dispatch"
    FINANCE_TRANSFER_OBSERVE = "finance.transfer.observe"
    FINANCE_TRANSFER_RECONCILE_EXECUTE = "finance.transfer.reconcile.execute"
    FINANCE_CALLBACK_DISPATCH = "finance.callback.dispatch"
    FINANCE_PROVIDER_EVENT_ADMIT = "finance.provider_event.admit"
    CONTRIBUTION_POLICY_READ = "contribution.policy.read"
    CONTRIBUTION_POLICY_CREATE_DRAFT = "contribution.policy.create_draft"
    CONTRIBUTION_POLICY_UPDATE_DRAFT = "contribution.policy.update_draft"
    CONTRIBUTION_POLICY_PUBLISH = "contribution.policy.publish"
    CONTRIBUTION_POLICY_RETIRE = "contribution.policy.retire"
    CONTRIBUTION_COMPENSATION_UNIT_CREATE = "contribution.compensation_unit.create"
    CONTRIBUTION_READ_SELF = "contribution.read_self"
    CONTRIBUTION_READ_PROJECT = "contribution.read_project"
    ACTOR_PROJECT_LIST = "actor.project.list"
    ACTOR_ASSIGNMENT_LIST = "actor.assignment.list"
    ACTOR_SUBMISSION_LIST = "actor.submission.list"
    ACTOR_WORK_SUMMARY_READ = "actor.work_summary.read"
    TASK_SUBMISSION_BUNDLE_PREPARATION_LIST = "task.submission_bundle_preparation.list"
    TASK_SUBMISSION_BUNDLE_PREPARATION_READ = "task.submission_bundle_preparation.read"
    PROJECT_GUIDE_LIST = "project.guide.list"
    PROJECT_GUIDE_READ = "project.guide.read"
    PROJECT_GUIDE_ACTIVATION_READINESS_READ = "project.guide.activation_readiness.read"
    PROJECT_GUIDE_DOCUMENT_READ = "project.guide.document.read"
    PROJECT_SUBMISSION_LIST = "project.submission.list"
    PROJECT_ASSIGNMENT_LIST = "project.assignment.list"
    PROJECT_SUMMARY_READ = "project.summary.read"
    PROJECT_TASK_IMPORT_BATCH_LIST = "project.task.import_batch.list"
    PROJECT_SUBMISSION_BUNDLE_PREPARATION_LIST = "project.submission_bundle_preparation.list"
    CONTRIBUTION_POLICY_LIST = "contribution.policy.list"


CONTRIBUTION_READ_ACTIONS = frozenset(
    {ActionId.CONTRIBUTION_READ_SELF, ActionId.CONTRIBUTION_READ_PROJECT}
)
# Own-work reads under a current exact-project Submitter grant.
CONTRIBUTOR_WORK_READ_ACTIONS = frozenset(
    {
        ActionId.ACTOR_ASSIGNMENT_LIST,
        ActionId.ACTOR_SUBMISSION_LIST,
        ActionId.ACTOR_WORK_SUMMARY_READ,
        ActionId.TASK_SUBMISSION_BUNDLE_PREPARATION_LIST,
        ActionId.TASK_SUBMISSION_BUNDLE_PREPARATION_READ,
    }
)
CONTRIBUTOR_READ_ACTIONS = CONTRIBUTOR_WORK_READ_ACTIONS | {ActionId.ACTOR_PROJECT_LIST}
# Project-wide Project Manager reads; the Finance policy version list shares their evaluator.
PROJECT_GUIDE_READ_ACTIONS = frozenset(
    {
        ActionId.PROJECT_GUIDE_LIST,
        ActionId.PROJECT_GUIDE_READ,
        ActionId.PROJECT_GUIDE_ACTIVATION_READINESS_READ,
        ActionId.PROJECT_GUIDE_DOCUMENT_READ,
    }
)
PROJECT_WORK_READ_ACTIONS = frozenset(
    {
        ActionId.PROJECT_SUBMISSION_LIST,
        ActionId.PROJECT_ASSIGNMENT_LIST,
        ActionId.PROJECT_SUMMARY_READ,
        ActionId.PROJECT_TASK_IMPORT_BATCH_LIST,
        ActionId.PROJECT_SUBMISSION_BUNDLE_PREPARATION_LIST,
    }
)
PROJECT_MANAGEMENT_READ_ACTIONS = (
    PROJECT_GUIDE_READ_ACTIONS | PROJECT_WORK_READ_ACTIONS | {ActionId.CONTRIBUTION_POLICY_LIST}
)

HISTORY_READ_ACTIONS = frozenset(
    {
        ActionId.TASK_SUBMISSION_LIST,
        ActionId.SUBMISSION_READ,
        ActionId.SUBMISSION_CHECKER_RUN_LIST,
        ActionId.CHECKER_RUN_READ,
        ActionId.PROJECT_TASK_SUBMISSION_LIST,
        ActionId.PROJECT_SUBMISSION_READ,
        ActionId.PROJECT_SUBMISSION_CHECKER_RUN_LIST,
        ActionId.PROJECT_CHECKER_RUN_READ,
    }
)

TASK_LOCKED_CONTEXT_READ_ACTIONS = frozenset(
    {
        ActionId.PROJECT_TASK_LOCKED_CONTEXT_READ,
        ActionId.OPERATIONS_TASK_LOCKED_CONTEXT_READ,
        ActionId.AUDIT_TASK_LOCKED_CONTEXT_READ,
    }
)
TASK_CONCEALED_READ_ACTIONS = TASK_LOCKED_CONTEXT_READ_ACTIONS | frozenset(
    {
        ActionId.TASK_GUIDE_READ,
        ActionId.TASK_WORK_CONTEXT_READ,
        ActionId.AUDIT_TASK_EVIDENCE_READ,
        ActionId.TASK_READ,
        ActionId.TASK_SUBMISSION_REQUIREMENTS_READ,
        ActionId.PROJECT_TASK_READ,
        ActionId.PROJECT_TASK_SUBMISSION_REQUIREMENTS_READ,
    }
)


@unique
class ActionOwner(StrEnum):
    """Closed implementation chunks allowed to activate reserved actions."""

    TASK_CHECKER_CLEANUP = "task-checker-auth-cleanup"
    TASK_PROJECT_GRANT = "task-project-grant-authorization"
    PILOT_13 = "PILOT-13"
    PILOT_02A = "PILOT-02A"
    PILOT_02B = "PILOT-02B"
    PILOT_04 = "PILOT-04"
    PILOT_05 = "PILOT-05"
    PILOT_08 = "PILOT-08"
    PILOT_10 = "PILOT-10"
    PILOT_READ_2 = "PILOT-READ-2"
    CLI_46 = "WS-CLI-001-46"
    PILOT_READ_3 = "PILOT-READ-3"

    AUTH_07B = "WS-AUTH-001-07B"
    AUTH_08 = "WS-AUTH-001-08"
    AUTH_09B = "WS-AUTH-001-09B"
    AUTH_09C = "WS-AUTH-001-09C"
    AUTH_09D_A = "WS-AUTH-001-09D-A"
    AUTH_09D_B = "WS-AUTH-001-09D-B"
    AUTH_10B = "WS-AUTH-001-10B"
    AUTH_10C = "WS-AUTH-001-10C"
    AUTH_11B = "WS-AUTH-001-11B"
    AUTH_11C1 = "WS-AUTH-001-11C1"
    AUTH_11C2 = "WS-AUTH-001-11C2"
    AUTH_12B2 = "WS-AUTH-001-12B2"
    AUTH_12C = "WS-AUTH-001-12C"
    AUTH_12D = "WS-AUTH-001-12D"
    AUTH_12I = "WS-AUTH-001-12I"
    XINT_003_02B = "WS-XINT-003-02B"
    AUTH_12E = "WS-AUTH-001-12E"
    AUTH_12F4 = "WS-AUTH-001-12F4"
    AUTH_12F2 = "WS-AUTH-001-12F2"
    AUTH_12F3 = "WS-AUTH-001-12F3"
    XINT_002_06A = "WS-XINT-002-06A"
    AUTH_12G = "WS-AUTH-001-12G"
    AUTH_12H = "WS-AUTH-001-12H"
    ARCH_03C3 = "WS-ARCH-001-03C3"
    ARCH_03C4 = "WS-ARCH-001-03C4"
    ARCH_03C5 = "WS-ARCH-001-03C5"
    ARCH_03C6 = "WS-ARCH-001-03C6"
    ARCH_03C7 = "WS-ARCH-001-03C7"
    ARCH_04E2 = "WS-ARCH-001-04E2"
    ARCH_04D2 = "WS-ARCH-001-04D2"
    ARCH_03C1 = "WS-ARCH-001-03C1"
    AUTH_OUTBOX_01 = "WS-AUTH-001-OUTBOX-01"
    AUTH_14 = "WS-AUTH-001-14"
    AUTH_REV_05 = "WS-AUTH-001-REV-05"
    AUTH_REV_06 = "WS-AUTH-001-REV-06"
    AUTH_REV_07 = "WS-AUTH-001-REV-07"
    AUTH_REV_08 = "WS-AUTH-001-REV-08"
    AUTH_REV_09A = "WS-AUTH-001-REV-09A"
    AUTH_REV_11 = "WS-AUTH-001-REV-11"
    AUTH_REV_12 = "WS-AUTH-001-REV-12"
    AUTH_ART_02D_INTERNAL = "WS-AUTH-001-ART-02D-INTERNAL"
    AUTH_ART_02D_OPERATOR = "WS-AUTH-001-ART-02D-OPERATOR"
    AUTH_ART_05 = "WS-AUTH-001-ART-05"
    AUTH_ART_06A = "WS-AUTH-001-ART-06A"
    AUTH_ART_06B = "WS-AUTH-001-ART-06B"
    XINT_002_04A = "WS-XINT-002-04A"
    XINT_002_04B = "WS-XINT-002-04B"
    XINT_002_05A = "WS-XINT-002-05A"
    XINT_002_07 = "WS-XINT-002-07"
    XINT_003_08A = "WS-XINT-003-08A"
    XINT_003_08B = "WS-XINT-003-08B"
    ARCH_CP01A = "WS-ARCH-001-CP01A"
    ARCH_CP01B = "WS-ARCH-001-CP01B"
    PROJECT_POINTS_UNIT_CREATION = "project-points-unit-creation"
    COMPENSATION_FULFILLMENT = "compensation-fulfillment"
    FINANCE_FULFILLMENT = "finance-fulfillment"


@unique
class ActionAvailability(StrEnum):
    """Whether AUTH has activated an action after merged feature proof."""

    PLANNED = "planned"
    ACTIVE = "active"


@dataclass(frozen=True, slots=True)
class ActionDefinition:
    """Bounded action metadata; feature guards remain owner-defined."""

    action_id: ActionId
    permission_id: PermissionId
    owner: ActionOwner
    availability: ActionAvailability


def _planned(
    action_id: ActionId,
    permission_id: PermissionId,
    owner: ActionOwner,
) -> ActionDefinition:
    return ActionDefinition(action_id, permission_id, owner, ActionAvailability.PLANNED)


def _active(
    action_id: ActionId,
    permission_id: PermissionId,
    owner: ActionOwner,
) -> ActionDefinition:
    return ActionDefinition(action_id, permission_id, owner, ActionAvailability.ACTIVE)


_CONTRIBUTION_POLICY_ACTION_IDS = (
    ActionId.CONTRIBUTION_POLICY_READ,
    ActionId.CONTRIBUTION_POLICY_CREATE_DRAFT,
    ActionId.CONTRIBUTION_POLICY_UPDATE_DRAFT,
    ActionId.CONTRIBUTION_POLICY_PUBLISH,
    ActionId.CONTRIBUTION_POLICY_RETIRE,
)


from app.modules.authorization.action_definitions import ACTION_DEFINITIONS  # noqa: E402

PERMISSION_IDS = frozenset(PermissionId)
ACTION_IDS = frozenset(ActionId)
FUTURE_INTENT_REQUIRED_ACTIONS = frozenset(
    {
        ActionId.REVIEW_FINDING_EVIDENCE_INGEST,
        ActionId.REVIEW_FINDING_RESPONSE_EVIDENCE_INGEST,
    }
)
NEW_PERMISSION_IDS = frozenset(
    {
        PermissionId.COMPENSATION_FULFILLMENT_REPORT,
        PermissionId.COMPENSATION_FULFILLMENT_EXCEPTION_REPORT,
        PermissionId.COMPENSATION_FULFILLMENT_SOURCE_READ,
        PermissionId.CHECKER_POST_SUBMIT_EXECUTE,
        PermissionId.CHECKER_POST_SUBMIT_FINALIZE,
        PermissionId.CHECKER_MODEL_CALL_PREPARE,
        PermissionId.CHECKER_MODEL_CALL_DISPATCH,
        PermissionId.CHECKER_MODEL_CALL_RECOVER,
        PermissionId.CHECKER_MODEL_CALL_OBSERVE,
        PermissionId.CHECKER_MODEL_CALL_COMPLETE,
        PermissionId.CHECKER_MODEL_CALL_GRANT,
        PermissionId.PROJECT_GUIDE_COMPILATION_MODEL_PREPARE,
        PermissionId.PROJECT_GUIDE_COMPILATION_MODEL_DISPATCH,
        PermissionId.PROJECT_GUIDE_COMPILATION_MODEL_OBSERVE,
        PermissionId.PROJECT_GUIDE_COMPILATION_MODEL_COMPLETE,
        PermissionId.PROJECT_MODEL_PROFILE_MANAGE,
        PermissionId.PROJECT_MODEL_BUDGET_MANAGE,
        PermissionId.PROJECT_MODEL_CALL_RECOVERY_CHILD_AUTHORIZE,
        PermissionId.CHECKER_PRE_SUBMIT_EXECUTE,
        PermissionId.CHECKER_PRE_SUBMIT_FINALIZE,
        PermissionId.TASK_ASSIGNMENT_AUTHORITY_RECONCILE,
        PermissionId.TASK_REVISION_EXPIRE,
        PermissionId.TASK_REVISION_RECOVER,
        PermissionId.OUTBOX_DISPATCH,
        PermissionId.PROJECT_SETUP_DIAGNOSTIC_READ,
        PermissionId.PROJECT_EFFECTIVE_POLICY_READ,
        PermissionId.PROJECT_GUIDE_COMPILATION_REQUEST,
        PermissionId.PROJECT_GUIDE_COMPILATION_EXECUTE,
        PermissionId.OPERATIONS_SUBMISSION_GATE_REPAIR,
        PermissionId.OPERATIONS_CHECKER_RETRY,
        PermissionId.REVIEW_QUEUE_OVERRIDE,
        PermissionId.ARTIFACT_BINDING_READ,
        PermissionId.ARTIFACT_REPLICA_READ,
        PermissionId.ARTIFACT_RECEIPT_READ,
        PermissionId.ARTIFACT_VERIFICATION_JOB_READ,
        PermissionId.ARTIFACT_VERIFICATION_JOB_RETRY,
        PermissionId.ARTIFACT_RECOVERY_ATTEMPT_READ,
        PermissionId.ARTIFACT_AUDIT_READ,
        PermissionId.TASK_POST_SUBMIT_ROUTE,
        PermissionId.ARTIFACT_GUIDE_SOURCE_INGEST,
        PermissionId.ARTIFACT_BINDING_CREATE,
        PermissionId.ARTIFACT_VERIFICATION_EXECUTE,
        PermissionId.ARTIFACT_PENDING_WORK_SCAN,
        PermissionId.ARTIFACT_PUT_ATTEMPT_RESOLVE,
        PermissionId.ARTIFACT_GUIDE_SOURCE_READ,
        PermissionId.ARTIFACT_CHECKER_INPUT_MATERIALIZE,
        PermissionId.ARTIFACT_CHECKER_OUTPUT_WRITE,
        PermissionId.ARTIFACT_REVIEW_PACKET_MATERIALIZE,
        PermissionId.COMPENSATION_FULFILLMENT_READ,
        PermissionId.COMPENSATION_FULFILLMENT_RECONCILE,
        PermissionId.COMPENSATION_FULFILLMENT_DISPATCH,
        PermissionId.COMPENSATION_FULFILLMENT_RECONCILE_EXECUTE,
        PermissionId.FINANCE_SOURCE_READ,
        PermissionId.FINANCE_SOURCE_CONFIGURE,
        PermissionId.FINANCE_BINDING_MANAGE,
        PermissionId.FINANCE_PAYEE_MANAGE,
        PermissionId.FINANCE_DESTINATION_MANAGE,
        PermissionId.FINANCE_RULE_MANAGE,
        PermissionId.FINANCE_ARRANGEMENT_MANAGE,
        PermissionId.FINANCE_OBLIGATION_READ,
        PermissionId.FINANCE_OBLIGATION_PLAN,
        PermissionId.FINANCE_FULFILLMENT_AUTHORIZE,
        PermissionId.FINANCE_TRANSFER_OTP_SUBMIT,
        PermissionId.FINANCE_RECONCILIATION_REQUEST,
        PermissionId.FINANCE_OBLIGATION_ADMIT,
        PermissionId.FINANCE_CAPABILITY_READ,
        PermissionId.FINANCE_EQUIVALENT_READ,
        PermissionId.FINANCE_OBLIGATION_PLAN_EXECUTE,
        PermissionId.FINANCE_DESTINATION_VERIFY,
        PermissionId.FINANCE_POINTS_CREDIT_EXECUTE,
        PermissionId.FINANCE_TRANSFER_DISPATCH,
        PermissionId.FINANCE_TRANSFER_OBSERVE,
        PermissionId.FINANCE_TRANSFER_RECONCILE_EXECUTE,
        PermissionId.FINANCE_CALLBACK_DISPATCH,
        PermissionId.FINANCE_PROVIDER_EVENT_ADMIT,
    }
)
HISTORICAL_PERMISSION_IDS = PERMISSION_IDS - NEW_PERMISSION_IDS


def _require_catalogue_counts() -> None:
    """Keep the closed action inventory and permission boundary exact."""
    if len(PERMISSION_IDS) != 124 or len(ACTION_IDS) != 233:
        raise RuntimeError("authorization catalogue count mismatch")
    if len(HISTORICAL_PERMISSION_IDS) != 49 or len(NEW_PERMISSION_IDS) != 75:
        raise RuntimeError("authorization permission boundary mismatch")


POST_POLICY_MUTATION_ACTION_IDS = frozenset(
    {
        ActionId.PROJECT_POST_SUBMIT_CHECKER_POLICY_APPROVE,
        ActionId.PROJECT_POST_SUBMIT_CHECKER_POLICY_CORRECTION_REQUEST,
        ActionId.PROJECT_POST_SUBMIT_CHECKER_POLICY_DERIVE,
    }
)
POST_POLICY_ACTION_IDS = POST_POLICY_MUTATION_ACTION_IDS | {
    ActionId.PROJECT_GUIDE_COMPILATION_REVIEW_PACKAGE_READ
}
POST_POLICY_HUMAN_ACTION_IDS = POST_POLICY_ACTION_IDS - {
    ActionId.PROJECT_POST_SUBMIT_CHECKER_POLICY_DERIVE
}


GUIDE_PROPOSAL_ACTION_IDS = frozenset(
    {
        ActionId.PROJECT_GUIDE_COMPILATION_REVIEW_PACKAGE_READ,
        ActionId.PROJECT_GUIDE_COMPILATION_CORRECTION_REQUEST,
        ActionId.PROJECT_SUBMISSION_ARTIFACT_POLICY_APPROVE,
    }
)


def _validate_action_definition_rows(definitions: tuple[ActionDefinition, ...]) -> None:
    """Validate closed row types before indexing executable action availability."""
    if any(
        not isinstance(definition, ActionDefinition)
        or not isinstance(definition.action_id, ActionId)
        or not isinstance(definition.permission_id, PermissionId)
        or not isinstance(definition.owner, ActionOwner)
        or not isinstance(definition.availability, ActionAvailability)
        for definition in definitions
    ):
        raise RuntimeError("authorization action catalogue contains an invalid row")


def _validate_action_definitions(definitions: tuple[ActionDefinition, ...]) -> None:
    """Validate closed metadata after action identity and availability checks."""
    if set(definitions) != set(ACTION_DEFINITIONS):
        raise RuntimeError("authorization action metadata mismatch")
    if any(
        definition.availability is not ActionAvailability.PLANNED
        for definition in definitions
        if definition.action_id in FUTURE_INTENT_REQUIRED_ACTIONS
    ):
        raise RuntimeError("future-intent action availability mismatch")
    if {definition.owner for definition in definitions} != set(ActionOwner):
        raise RuntimeError("authorization action owner catalogue is incomplete")


_ACTIVE_ACTION_BOUNDARY = frozenset(
    {
        ActionId.COMPENSATION_FULFILLMENT_REPORT,
        ActionId.COMPENSATION_FULFILLMENT_EXCEPTION_REPORT,
        ActionId.COMPENSATION_FULFILLMENT_SOURCE_READ,
        ActionId.TASK_POST_SUBMIT_ROUTE,
        ActionId.TASK_ASSIGNMENT_AUTHORITY_RECONCILE,
        ActionId.TASK_REVISION_EXPIRE,
        ActionId.TASK_REVISION_RECOVER,
        ActionId.OUTBOX_DISPATCH,
        ActionId.PROJECT_GUIDE_ACTIVATE,
        *_CONTRIBUTION_POLICY_ACTION_IDS,
        ActionId.CONTRIBUTION_COMPENSATION_UNIT_CREATE,
        ActionId.REVIEW_LIFECYCLE_ACTIVATION_MANAGE,
        *GUIDE_PROPOSAL_ACTION_IDS,
        *POST_POLICY_MUTATION_ACTION_IDS,
        ActionId.ACTOR_PROFILE_READ_SELF,
        ActionId.ACTOR_PROFILE_UPDATE_SELF,
        ActionId.AUTHORIZATION_PERMISSION_CATALOGUE_READ,
        ActionId.AUTHORIZATION_ADMIN_ROLE_DEFINITIONS_READ,
        ActionId.ADMIN_ROLE_GRANT_LIST,
        ActionId.ACTOR_ADMIN_ROLE_GRANT_HISTORY_READ,
        ActionId.ADMIN_ROLE_GRANT_ISSUE,
        ActionId.ADMIN_ROLE_GRANT_REVOKE,
        ActionId.ADMIN_ROLE_GRANT_BOOTSTRAP,
        ActionId.ACTOR_PROFILE_READ,
        ActionId.ACTOR_IDENTITY_LINK_READ,
        ActionId.ACTOR_SERVICE_PROVISION,
        ActionId.ACTOR_PROFILE_SUSPEND,
        ActionId.ACTOR_PROFILE_REACTIVATE,
        ActionId.ACTOR_PROFILE_DEACTIVATE,
        ActionId.ACTOR_IDENTITY_LINK_REVOKE,
        ActionId.ACTOR_IDENTITY_LINK_REACTIVATE,
        ActionId.CHECKER_REGISTRY_READ,
        ActionId.CHECKER_REGISTRY_REGISTER,
        ActionId.PROJECT_CONTRIBUTOR_CANDIDATE_LIST,
        ActionId.PROJECT_ROLE_GRANT_LIST,
        ActionId.PROJECT_ROLE_GRANT_READ,
        ActionId.PROJECT_ROLE_GRANT_ISSUE,
        ActionId.PROJECT_ROLE_GRANT_REVOKE,
        ActionId.PROJECT_CREATE,
        ActionId.PROJECT_GUIDE_CREATE,
        ActionId.PROJECT_GUIDE_UPDATE,
        ActionId.PROJECT_GUIDE_SOURCE_SNAPSHOT_CREATE,
        ActionId.PROJECT_GUIDE_COMPILATION_REQUEST,
        ActionId.PROJECT_GUIDE_COMPILATION_EXECUTE,
        ActionId.PROJECT_SETUP_RUN_UPDATE,
        ActionId.PROJECT_REVIEW_POLICY_UPDATE,
        ActionId.PROJECT_REVISION_POLICY_UPDATE,
        ActionId.PROJECT_GUIDE_SUFFICIENCY_REPORT_CREATE,
        ActionId.PROJECT_GUIDE_SUFFICIENCY_RUN,
        ActionId.PROJECT_GUIDE_SUFFICIENCY_WARNINGS_ACKNOWLEDGE,
        ActionId.PROJECT_SUBMISSION_ARTIFACT_POLICY_CREATE,
        ActionId.PROJECT_SUBMISSION_ARTIFACT_POLICY_DERIVE,
        ActionId.PROJECT_SUBMISSION_ARTIFACT_POLICY_UPDATE,
        ActionId.PROJECT_READ,
        ActionId.PROJECT_CATALOGUE_LIST,
        ActionId.ACTOR_AUTHORIZATION_CONTEXT_READ,
        ActionId.PROJECT_SETUP_RUN_READ,
        ActionId.PROJECT_GUIDE_SUFFICIENCY_REPORT_LIST,
        ActionId.PROJECT_GUIDE_SUFFICIENCY_REPORT_READ,
        ActionId.PROJECT_SUBMISSION_ARTIFACT_POLICY_LIST,
        ActionId.PROJECT_SUBMISSION_ARTIFACT_POLICY_READ,
        ActionId.PROJECT_EFFECTIVE_SUBMISSION_ARTIFACT_POLICY_READ,
        ActionId.PROJECT_PRE_SUBMIT_CHECKER_POLICY_READ,
        ActionId.PROJECT_ACTIVE_GUIDE_READ,
        ActionId.ARTIFACT_BINDING_READ,
        ActionId.ARTIFACT_REPLICA_READ,
        ActionId.ARTIFACT_RECEIPT_READ,
        ActionId.ARTIFACT_VERIFICATION_JOB_READ,
        ActionId.ARTIFACT_VERIFICATION_JOB_RETRY,
        ActionId.ARTIFACT_RECOVERY_ATTEMPT_READ,
        ActionId.ARTIFACT_AUDIT_READ,
        ActionId.OPERATIONS_ARTIFACT_STORAGE_ADMISSION_READ,
        ActionId.ARTIFACT_GUIDE_SOURCE_INGEST,
        ActionId.ARTIFACT_GUIDE_SOURCE_READ,
        ActionId.ARTIFACT_SUBMISSION_BUNDLE_PREPARE,
        ActionId.SUBMISSION_CREATE,
        ActionId.ARTIFACT_SUBMISSION_BINDING_CREATE,
        ActionId.ARTIFACT_CHECKER_OUTPUT_BINDING_CREATE,
        ActionId.ARTIFACT_VERIFICATION_EXECUTE,
        ActionId.ARTIFACT_PENDING_WORK_SCAN,
        ActionId.ARTIFACT_PUT_ATTEMPT_RESOLVE,
        ActionId.ARTIFACT_PRE_SUBMIT_CHECKER_INPUT_MATERIALIZE,
        ActionId.ARTIFACT_POST_SUBMIT_CHECKER_INPUT_MATERIALIZE,
        ActionId.ARTIFACT_CHECKER_OUTPUT_WRITE,
        ActionId.CHECKER_POST_SUBMIT_EXECUTE,
        ActionId.CHECKER_POST_SUBMIT_FINALIZE,
        ActionId.CHECKER_MODEL_CALL_PREPARE,
        ActionId.CHECKER_MODEL_CALL_DISPATCH,
        ActionId.CHECKER_MODEL_CALL_RECOVER,
        ActionId.CHECKER_MODEL_CALL_OBSERVE,
        ActionId.CHECKER_MODEL_CALL_COMPLETE,
        ActionId.CHECKER_MODEL_CALL_GRANT,
        ActionId.PROJECT_GUIDE_COMPILATION_MODEL_PREPARE,
        ActionId.PROJECT_GUIDE_COMPILATION_MODEL_DISPATCH,
        ActionId.PROJECT_GUIDE_COMPILATION_MODEL_OBSERVE,
        ActionId.PROJECT_GUIDE_COMPILATION_MODEL_COMPLETE,
        ActionId.PROJECT_MODEL_PROFILE_PROVISION,
        ActionId.PROJECT_MODEL_BUDGET_CONFIGURE,
        ActionId.PROJECT_MODEL_USAGE_READ,
        ActionId.PROJECT_MODEL_CALL_RECOVERY_CHILD_AUTHORIZE,
        ActionId.CHECKER_PRE_SUBMIT_EXECUTE,
        ActionId.CHECKER_PRE_SUBMIT_FINALIZE,
        ActionId.COMPENSATION_ADAPTER_BINDING_READ,
        ActionId.COMPENSATION_ADAPTER_BINDING_CREATE,
        ActionId.COMPENSATION_ADAPTER_BINDING_SUSPEND,
        ActionId.COMPENSATION_ADAPTER_BINDING_RESUME,
    }
)


def _index_actions(
    definitions: tuple[ActionDefinition, ...],
) -> MappingProxyType[ActionId, ActionDefinition]:
    _validate_action_definition_rows(definitions)
    indexed = {definition.action_id: definition for definition in definitions}
    _require_catalogue_counts()
    if len(indexed) != len(definitions) or set(indexed) != ACTION_IDS:
        raise RuntimeError("authorization action catalogue is incomplete")
    if {
        definition.action_id
        for definition in definitions
        if definition.availability is ActionAvailability.ACTIVE
    } != _ACTIVE_ACTION_BOUNDARY | CONTRIBUTION_READ_ACTIONS | CONTRIBUTOR_READ_ACTIONS | {
        ActionId.TASK_CLAIM,
        ActionId.TASK_WORK_CONTEXT_READ,
        ActionId.TASK_GUIDE_READ,
        ActionId.PROJECT_TASK_WORK_CONTEXT_READ,
        ActionId.PROJECT_TASK_CREATE,
        ActionId.PROJECT_TASK_SCREEN,
        ActionId.PROJECT_TASK_RELEASE,
        ActionId.PROJECT_TASK_REVISION_REPAIR,
        ActionId.PROJECT_TASK_IMPORT,
        ActionId.PROJECT_TASK_IMPORT_BATCH_READ,
        ActionId.ARTIFACT_TASK_IMPORT_SOURCE_DECLARE,
        ActionId.ARTIFACT_TASK_IMPORT_SOURCE_UPLOAD,
        ActionId.ARTIFACT_TASK_IMPORT_SOURCE_READ,
        ActionId.TASK_QUEUE_READ,
        ActionId.PROJECT_TASK_QUEUE_READ,
        ActionId.OPERATIONS_TASK_QUEUE_READ,
        ActionId.TASK_READ,
        ActionId.TASK_SUBMISSION_REQUIREMENTS_READ,
        ActionId.PROJECT_TASK_READ,
        ActionId.PROJECT_TASK_SUBMISSION_REQUIREMENTS_READ,
        ActionId.AUDIT_TASK_EVIDENCE_READ,
        ActionId.OPERATIONS_CHECKER_RETRY,
        ActionId.OPERATIONS_CHECKER_RETRY_SOURCE_LIST,
        ActionId.OPERATIONS_POST_SUBMIT_DELIVERY_LIST,
        ActionId.OPERATIONS_POST_SUBMIT_DELIVERY_RECONCILE,
    } | TASK_LOCKED_CONTEXT_READ_ACTIONS | HISTORY_READ_ACTIONS | PROJECT_MANAGEMENT_READ_ACTIONS:
        raise RuntimeError("authorization active action boundary mismatch")
    _validate_action_definitions(definitions)
    return MappingProxyType(indexed)


ACTION_BY_ID = _index_actions(ACTION_DEFINITIONS)


_SERVICE_ACTIONS = {
    ServiceIdentity.COMPENSATION_ADAPTER: frozenset({
        ActionId.COMPENSATION_FULFILLMENT_REPORT,
        ActionId.COMPENSATION_FULFILLMENT_EXCEPTION_REPORT,
        ActionId.COMPENSATION_FULFILLMENT_SOURCE_READ,
    }),
    ServiceIdentity.COMPENSATION_FULFILLMENT_EXECUTOR: frozenset({
        ActionId.COMPENSATION_FULFILLMENT_DISPATCH,
        ActionId.COMPENSATION_FULFILLMENT_RECONCILE_EXECUTE,
        ActionId.FINANCE_OBLIGATION_ADMIT,
        ActionId.FINANCE_OBLIGATION_READ,
        ActionId.FINANCE_CAPABILITY_READ,
        ActionId.FINANCE_EQUIVALENT_READ,
    }),
    ServiceIdentity.FINANCE_FULFILLMENT_EXECUTOR: frozenset({
        ActionId.FINANCE_OBLIGATION_PLAN_EXECUTE,
        ActionId.FINANCE_DESTINATION_VERIFY,
        ActionId.FINANCE_POINTS_CREDIT_EXECUTE,
        ActionId.FINANCE_TRANSFER_DISPATCH,
        ActionId.FINANCE_TRANSFER_OBSERVE,
        ActionId.FINANCE_TRANSFER_RECONCILE_EXECUTE,
        ActionId.FINANCE_CALLBACK_DISPATCH,
        ActionId.FINANCE_PROVIDER_EVENT_ADMIT,
    }),
    ServiceIdentity.TASK_POST_SUBMIT_ROUTER: frozenset({ActionId.TASK_POST_SUBMIT_ROUTE}),
    ServiceIdentity.CHECKER_PRE_SUBMIT: frozenset(
        {ActionId.CHECKER_PRE_SUBMIT_EXECUTE, ActionId.CHECKER_PRE_SUBMIT_FINALIZE}
    ),
    ServiceIdentity.CHECKER_POST_SUBMIT: frozenset(
        {
            ActionId.CHECKER_POST_SUBMIT_EXECUTE,
            ActionId.CHECKER_POST_SUBMIT_FINALIZE,
            ActionId.CHECKER_MODEL_CALL_PREPARE,
            ActionId.CHECKER_MODEL_CALL_DISPATCH,
            ActionId.CHECKER_MODEL_CALL_RECOVER,
            ActionId.CHECKER_MODEL_CALL_OBSERVE,
            ActionId.CHECKER_MODEL_CALL_COMPLETE,
            ActionId.CHECKER_MODEL_CALL_GRANT,
        }
    ),
    ServiceIdentity.TASK_ASSIGNMENT_RECONCILER: frozenset(
        {ActionId.TASK_ASSIGNMENT_AUTHORITY_RECONCILE}
    ),
    ServiceIdentity.TASK_REVISION_EXPIRER: frozenset(
        {
            ActionId.TASK_REVISION_EXPIRE,
            ActionId.TASK_REVISION_RECOVER,
        }
    ),
    ServiceIdentity.OUTBOX_DISPATCHER: frozenset({ActionId.OUTBOX_DISPATCH}),
    ServiceIdentity.ARTIFACT_VERIFIER: frozenset({ActionId.ARTIFACT_VERIFICATION_EXECUTE}),
    ServiceIdentity.ARTIFACT_PUT_RESOLVER: frozenset({ActionId.ARTIFACT_PUT_ATTEMPT_RESOLVE}),
    ServiceIdentity.ARTIFACT_SCHEDULER: frozenset({ActionId.ARTIFACT_PENDING_WORK_SCAN}),
    ServiceIdentity.ARTIFACT_BINDING: frozenset(
        {
            ActionId.ARTIFACT_SUBMISSION_BINDING_CREATE,
            ActionId.ARTIFACT_CHECKER_OUTPUT_BINDING_CREATE,
            ActionId.ARTIFACT_REVIEW_EVIDENCE_BINDING_CREATE,
        }
    ),
    ServiceIdentity.ARTIFACT_GUIDE_READER: frozenset({ActionId.ARTIFACT_GUIDE_SOURCE_READ}),
    ServiceIdentity.ARTIFACT_MATERIALIZER: frozenset(
        {
            ActionId.ARTIFACT_PRE_SUBMIT_CHECKER_INPUT_MATERIALIZE,
            ActionId.ARTIFACT_POST_SUBMIT_CHECKER_INPUT_MATERIALIZE,
            ActionId.ARTIFACT_REVIEW_PACKET_MATERIALIZE,
        }
    ),
    ServiceIdentity.ARTIFACT_CHECKER_OUTPUT: frozenset({ActionId.ARTIFACT_CHECKER_OUTPUT_WRITE}),
    ServiceIdentity.PROJECT_SETUP: frozenset(
        {
            ActionId.PROJECT_GUIDE_COMPILATION_EXECUTE,
            ActionId.PROJECT_GUIDE_COMPILATION_REQUEST_AUTOMATIC,
            ActionId.PROJECT_GUIDE_SUFFICIENCY_RUN,
            ActionId.PROJECT_SUBMISSION_ARTIFACT_POLICY_DERIVE,
            ActionId.PROJECT_POST_SUBMIT_CHECKER_POLICY_DERIVE,
            ActionId.PROJECT_SETUP_RUN_UPDATE,
            ActionId.PROJECT_GUIDE_COMPILATION_MODEL_PREPARE,
            ActionId.PROJECT_GUIDE_COMPILATION_MODEL_DISPATCH,
            ActionId.PROJECT_GUIDE_COMPILATION_MODEL_OBSERVE,
            ActionId.PROJECT_GUIDE_COMPILATION_MODEL_COMPLETE,
        }
    ),
    ServiceIdentity.REVIEW_PREFERENCE_EXPIRY: frozenset({ActionId.REVIEW_PREFERENCE_EXPIRY_RUN}),
    ServiceIdentity.REVIEW_LEASE_EXPIRY: frozenset({ActionId.REVIEW_LEASE_EXPIRY_RUN}),
    ServiceIdentity.REVIEW_AUTHORITY_INVALIDATION_RECONCILIATION: frozenset(
        {ActionId.REVIEW_RECONCILE_RUN}
    ),
    ServiceIdentity.REVIEW_RECONCILIATION: frozenset({ActionId.REVIEW_RECONCILE_RUN}),
    ServiceIdentity.REVIEW_ARTIFACT_REFERENCE_RECONCILIATION: frozenset(
        {ActionId.REVIEW_ARTIFACT_REFERENCE_RECONCILE}
    ),
    ServiceIdentity.REVIEW_PROJECTION: frozenset({ActionId.REVIEW_PROJECTION_REBUILD}),
}

ACTION_BEARING_SERVICE_IDENTITIES = SERVICE_IDENTITIES

_EXPECTED_SERVICE_ACTION_MEMBERSHIPS = frozenset(
    (identity, action)
    for identity, action in (
        (ServiceIdentity.COMPENSATION_ADAPTER, ActionId.COMPENSATION_FULFILLMENT_REPORT),
        (ServiceIdentity.COMPENSATION_ADAPTER, ActionId.COMPENSATION_FULFILLMENT_EXCEPTION_REPORT),
        (ServiceIdentity.COMPENSATION_ADAPTER, ActionId.COMPENSATION_FULFILLMENT_SOURCE_READ),
        (ServiceIdentity.COMPENSATION_FULFILLMENT_EXECUTOR, ActionId.COMPENSATION_FULFILLMENT_DISPATCH),
        (ServiceIdentity.COMPENSATION_FULFILLMENT_EXECUTOR, ActionId.COMPENSATION_FULFILLMENT_RECONCILE_EXECUTE),
        (ServiceIdentity.COMPENSATION_FULFILLMENT_EXECUTOR, ActionId.FINANCE_OBLIGATION_ADMIT),
        (ServiceIdentity.COMPENSATION_FULFILLMENT_EXECUTOR, ActionId.FINANCE_OBLIGATION_READ),
        (ServiceIdentity.COMPENSATION_FULFILLMENT_EXECUTOR, ActionId.FINANCE_CAPABILITY_READ),
        (ServiceIdentity.COMPENSATION_FULFILLMENT_EXECUTOR, ActionId.FINANCE_EQUIVALENT_READ),
        (ServiceIdentity.FINANCE_FULFILLMENT_EXECUTOR, ActionId.FINANCE_OBLIGATION_PLAN_EXECUTE),
        (ServiceIdentity.FINANCE_FULFILLMENT_EXECUTOR, ActionId.FINANCE_DESTINATION_VERIFY),
        (ServiceIdentity.FINANCE_FULFILLMENT_EXECUTOR, ActionId.FINANCE_POINTS_CREDIT_EXECUTE),
        (ServiceIdentity.FINANCE_FULFILLMENT_EXECUTOR, ActionId.FINANCE_TRANSFER_DISPATCH),
        (ServiceIdentity.FINANCE_FULFILLMENT_EXECUTOR, ActionId.FINANCE_TRANSFER_OBSERVE),
        (ServiceIdentity.FINANCE_FULFILLMENT_EXECUTOR, ActionId.FINANCE_TRANSFER_RECONCILE_EXECUTE),
        (ServiceIdentity.FINANCE_FULFILLMENT_EXECUTOR, ActionId.FINANCE_CALLBACK_DISPATCH),
        (ServiceIdentity.FINANCE_FULFILLMENT_EXECUTOR, ActionId.FINANCE_PROVIDER_EVENT_ADMIT),
        (ServiceIdentity.TASK_POST_SUBMIT_ROUTER, ActionId.TASK_POST_SUBMIT_ROUTE),
        (ServiceIdentity.CHECKER_PRE_SUBMIT, ActionId.CHECKER_PRE_SUBMIT_EXECUTE),
        (ServiceIdentity.CHECKER_PRE_SUBMIT, ActionId.CHECKER_PRE_SUBMIT_FINALIZE),
        (ServiceIdentity.CHECKER_POST_SUBMIT, ActionId.CHECKER_POST_SUBMIT_EXECUTE),
        (ServiceIdentity.CHECKER_POST_SUBMIT, ActionId.CHECKER_POST_SUBMIT_FINALIZE),
        (ServiceIdentity.CHECKER_POST_SUBMIT, ActionId.CHECKER_MODEL_CALL_PREPARE),
        (ServiceIdentity.CHECKER_POST_SUBMIT, ActionId.CHECKER_MODEL_CALL_DISPATCH),
        (ServiceIdentity.CHECKER_POST_SUBMIT, ActionId.CHECKER_MODEL_CALL_RECOVER),
        (ServiceIdentity.CHECKER_POST_SUBMIT, ActionId.CHECKER_MODEL_CALL_OBSERVE),
        (ServiceIdentity.CHECKER_POST_SUBMIT, ActionId.CHECKER_MODEL_CALL_COMPLETE),
        (ServiceIdentity.CHECKER_POST_SUBMIT, ActionId.CHECKER_MODEL_CALL_GRANT),
        (ServiceIdentity.TASK_ASSIGNMENT_RECONCILER, ActionId.TASK_ASSIGNMENT_AUTHORITY_RECONCILE),
        (ServiceIdentity.TASK_REVISION_EXPIRER, ActionId.TASK_REVISION_EXPIRE),
        (ServiceIdentity.TASK_REVISION_EXPIRER, ActionId.TASK_REVISION_RECOVER),
        (ServiceIdentity.OUTBOX_DISPATCHER, ActionId.OUTBOX_DISPATCH),
        (ServiceIdentity.ARTIFACT_VERIFIER, ActionId.ARTIFACT_VERIFICATION_EXECUTE),
        (ServiceIdentity.ARTIFACT_PUT_RESOLVER, ActionId.ARTIFACT_PUT_ATTEMPT_RESOLVE),
        (ServiceIdentity.ARTIFACT_SCHEDULER, ActionId.ARTIFACT_PENDING_WORK_SCAN),
        (ServiceIdentity.ARTIFACT_BINDING, ActionId.ARTIFACT_SUBMISSION_BINDING_CREATE),
        (ServiceIdentity.ARTIFACT_BINDING, ActionId.ARTIFACT_CHECKER_OUTPUT_BINDING_CREATE),
        (ServiceIdentity.ARTIFACT_BINDING, ActionId.ARTIFACT_REVIEW_EVIDENCE_BINDING_CREATE),
        (ServiceIdentity.ARTIFACT_GUIDE_READER, ActionId.ARTIFACT_GUIDE_SOURCE_READ),
        (
            ServiceIdentity.ARTIFACT_MATERIALIZER,
            ActionId.ARTIFACT_PRE_SUBMIT_CHECKER_INPUT_MATERIALIZE,
        ),
        (
            ServiceIdentity.ARTIFACT_MATERIALIZER,
            ActionId.ARTIFACT_POST_SUBMIT_CHECKER_INPUT_MATERIALIZE,
        ),
        (ServiceIdentity.ARTIFACT_MATERIALIZER, ActionId.ARTIFACT_REVIEW_PACKET_MATERIALIZE),
        (ServiceIdentity.ARTIFACT_CHECKER_OUTPUT, ActionId.ARTIFACT_CHECKER_OUTPUT_WRITE),
        (ServiceIdentity.PROJECT_SETUP, ActionId.PROJECT_GUIDE_COMPILATION_EXECUTE),
        (ServiceIdentity.PROJECT_SETUP, ActionId.PROJECT_GUIDE_COMPILATION_REQUEST_AUTOMATIC),
        (ServiceIdentity.PROJECT_SETUP, ActionId.PROJECT_GUIDE_SUFFICIENCY_RUN),
        (ServiceIdentity.PROJECT_SETUP, ActionId.PROJECT_SUBMISSION_ARTIFACT_POLICY_DERIVE),
        (ServiceIdentity.PROJECT_SETUP, ActionId.PROJECT_POST_SUBMIT_CHECKER_POLICY_DERIVE),
        (ServiceIdentity.PROJECT_SETUP, ActionId.PROJECT_SETUP_RUN_UPDATE),
        (ServiceIdentity.PROJECT_SETUP, ActionId.PROJECT_GUIDE_COMPILATION_MODEL_PREPARE),
        (ServiceIdentity.PROJECT_SETUP, ActionId.PROJECT_GUIDE_COMPILATION_MODEL_DISPATCH),
        (ServiceIdentity.PROJECT_SETUP, ActionId.PROJECT_GUIDE_COMPILATION_MODEL_OBSERVE),
        (ServiceIdentity.PROJECT_SETUP, ActionId.PROJECT_GUIDE_COMPILATION_MODEL_COMPLETE),
        (ServiceIdentity.REVIEW_PREFERENCE_EXPIRY, ActionId.REVIEW_PREFERENCE_EXPIRY_RUN),
        (ServiceIdentity.REVIEW_LEASE_EXPIRY, ActionId.REVIEW_LEASE_EXPIRY_RUN),
        (
            ServiceIdentity.REVIEW_AUTHORITY_INVALIDATION_RECONCILIATION,
            ActionId.REVIEW_RECONCILE_RUN,
        ),
        (ServiceIdentity.REVIEW_RECONCILIATION, ActionId.REVIEW_RECONCILE_RUN),
        (
            ServiceIdentity.REVIEW_ARTIFACT_REFERENCE_RECONCILIATION,
            ActionId.REVIEW_ARTIFACT_REFERENCE_RECONCILE,
        ),
        (ServiceIdentity.REVIEW_PROJECTION, ActionId.REVIEW_PROJECTION_REBUILD),
    )
)


_ACTIVE_SERVICE_ACTIONS = {
    ActionId.COMPENSATION_FULFILLMENT_REPORT,
    ActionId.COMPENSATION_FULFILLMENT_EXCEPTION_REPORT,
    ActionId.COMPENSATION_FULFILLMENT_SOURCE_READ,
    ActionId.CHECKER_PRE_SUBMIT_EXECUTE,
    ActionId.CHECKER_PRE_SUBMIT_FINALIZE,
    ActionId.TASK_POST_SUBMIT_ROUTE,
    ActionId.CHECKER_POST_SUBMIT_EXECUTE,
    ActionId.CHECKER_POST_SUBMIT_FINALIZE,
    ActionId.CHECKER_MODEL_CALL_PREPARE,
    ActionId.CHECKER_MODEL_CALL_DISPATCH,
    ActionId.CHECKER_MODEL_CALL_RECOVER,
    ActionId.CHECKER_MODEL_CALL_OBSERVE,
    ActionId.CHECKER_MODEL_CALL_COMPLETE,
    ActionId.CHECKER_MODEL_CALL_GRANT,
    ActionId.PROJECT_GUIDE_COMPILATION_MODEL_PREPARE,
    ActionId.PROJECT_GUIDE_COMPILATION_MODEL_DISPATCH,
    ActionId.PROJECT_GUIDE_COMPILATION_MODEL_OBSERVE,
    ActionId.PROJECT_GUIDE_COMPILATION_MODEL_COMPLETE,
    ActionId.ARTIFACT_POST_SUBMIT_CHECKER_INPUT_MATERIALIZE,
    ActionId.TASK_ASSIGNMENT_AUTHORITY_RECONCILE,
    ActionId.TASK_REVISION_EXPIRE,
    ActionId.TASK_REVISION_RECOVER,
    ActionId.OUTBOX_DISPATCH,
    ActionId.PROJECT_POST_SUBMIT_CHECKER_POLICY_DERIVE,
    ActionId.PROJECT_SETUP_RUN_UPDATE,
    ActionId.ARTIFACT_VERIFICATION_EXECUTE,
    ActionId.ARTIFACT_PUT_ATTEMPT_RESOLVE,
    ActionId.ARTIFACT_PENDING_WORK_SCAN,
    ActionId.ARTIFACT_SUBMISSION_BINDING_CREATE,
    ActionId.ARTIFACT_CHECKER_OUTPUT_BINDING_CREATE,
    ActionId.ARTIFACT_GUIDE_SOURCE_READ,
    ActionId.ARTIFACT_PRE_SUBMIT_CHECKER_INPUT_MATERIALIZE,
    ActionId.ARTIFACT_CHECKER_OUTPUT_WRITE,
    ActionId.PROJECT_GUIDE_SUFFICIENCY_RUN,
    ActionId.PROJECT_GUIDE_COMPILATION_EXECUTE,
    ActionId.PROJECT_SUBMISSION_ARTIFACT_POLICY_DERIVE,
}


_SERVICE_ACTION_METADATA = {
    ActionId.COMPENSATION_FULFILLMENT_REPORT: (
        PermissionId.COMPENSATION_FULFILLMENT_REPORT, ActionOwner.COMPENSATION_FULFILLMENT,
    ),
    ActionId.COMPENSATION_FULFILLMENT_EXCEPTION_REPORT: (
        PermissionId.COMPENSATION_FULFILLMENT_EXCEPTION_REPORT, ActionOwner.COMPENSATION_FULFILLMENT,
    ),
    ActionId.COMPENSATION_FULFILLMENT_SOURCE_READ: (
        PermissionId.COMPENSATION_FULFILLMENT_SOURCE_READ, ActionOwner.COMPENSATION_FULFILLMENT,
    ),
    ActionId.TASK_POST_SUBMIT_ROUTE: (
        PermissionId.TASK_POST_SUBMIT_ROUTE,
        ActionOwner.ARCH_04E2,
    ),
    ActionId.CHECKER_PRE_SUBMIT_EXECUTE: (
        PermissionId.CHECKER_PRE_SUBMIT_EXECUTE,
        ActionOwner.PILOT_04,
    ),
    ActionId.CHECKER_PRE_SUBMIT_FINALIZE: (
        PermissionId.CHECKER_PRE_SUBMIT_FINALIZE,
        ActionOwner.PILOT_04,
    ),
    ActionId.CHECKER_POST_SUBMIT_EXECUTE: (
        PermissionId.CHECKER_POST_SUBMIT_EXECUTE,
        ActionOwner.ARCH_04D2,
    ),
    ActionId.CHECKER_POST_SUBMIT_FINALIZE: (
        PermissionId.CHECKER_POST_SUBMIT_FINALIZE,
        ActionOwner.ARCH_04D2,
    ),
    ActionId.CHECKER_MODEL_CALL_PREPARE: (
        PermissionId.CHECKER_MODEL_CALL_PREPARE,
        ActionOwner.PILOT_05,
    ),
    ActionId.CHECKER_MODEL_CALL_DISPATCH: (
        PermissionId.CHECKER_MODEL_CALL_DISPATCH,
        ActionOwner.PILOT_05,
    ),
    ActionId.CHECKER_MODEL_CALL_RECOVER: (
        PermissionId.CHECKER_MODEL_CALL_RECOVER,
        ActionOwner.PILOT_05,
    ),
    ActionId.CHECKER_MODEL_CALL_OBSERVE: (
        PermissionId.CHECKER_MODEL_CALL_OBSERVE,
        ActionOwner.PILOT_05,
    ),
    ActionId.CHECKER_MODEL_CALL_COMPLETE: (
        PermissionId.CHECKER_MODEL_CALL_COMPLETE,
        ActionOwner.PILOT_05,
    ),
    ActionId.CHECKER_MODEL_CALL_GRANT: (
        PermissionId.CHECKER_MODEL_CALL_GRANT,
        ActionOwner.PILOT_05,
    ),
    ActionId.PROJECT_GUIDE_COMPILATION_MODEL_PREPARE: (
        PermissionId.PROJECT_GUIDE_COMPILATION_MODEL_PREPARE,
        ActionOwner.PILOT_05,
    ),
    ActionId.PROJECT_GUIDE_COMPILATION_MODEL_DISPATCH: (
        PermissionId.PROJECT_GUIDE_COMPILATION_MODEL_DISPATCH,
        ActionOwner.PILOT_05,
    ),
    ActionId.PROJECT_GUIDE_COMPILATION_MODEL_OBSERVE: (
        PermissionId.PROJECT_GUIDE_COMPILATION_MODEL_OBSERVE,
        ActionOwner.PILOT_05,
    ),
    ActionId.PROJECT_GUIDE_COMPILATION_MODEL_COMPLETE: (
        PermissionId.PROJECT_GUIDE_COMPILATION_MODEL_COMPLETE,
        ActionOwner.PILOT_05,
    ),
    ActionId.TASK_ASSIGNMENT_AUTHORITY_RECONCILE: (
        PermissionId.TASK_ASSIGNMENT_AUTHORITY_RECONCILE,
        ActionOwner.ARCH_03C1,
    ),
    ActionId.TASK_REVISION_EXPIRE: (PermissionId.TASK_REVISION_EXPIRE, ActionOwner.PILOT_08),
    ActionId.TASK_REVISION_RECOVER: (PermissionId.TASK_REVISION_RECOVER, ActionOwner.PILOT_08),
    ActionId.OUTBOX_DISPATCH: (PermissionId.OUTBOX_DISPATCH, ActionOwner.AUTH_OUTBOX_01),
    ActionId.ARTIFACT_VERIFICATION_EXECUTE: (
        PermissionId.ARTIFACT_VERIFICATION_EXECUTE,
        ActionOwner.AUTH_ART_02D_INTERNAL,
    ),
    ActionId.ARTIFACT_PUT_ATTEMPT_RESOLVE: (
        PermissionId.ARTIFACT_PUT_ATTEMPT_RESOLVE,
        ActionOwner.AUTH_ART_02D_INTERNAL,
    ),
    ActionId.ARTIFACT_PENDING_WORK_SCAN: (
        PermissionId.ARTIFACT_PENDING_WORK_SCAN,
        ActionOwner.AUTH_ART_02D_INTERNAL,
    ),
    ActionId.ARTIFACT_SUBMISSION_BINDING_CREATE: (
        PermissionId.ARTIFACT_BINDING_CREATE,
        ActionOwner.AUTH_ART_05,
    ),
    ActionId.ARTIFACT_CHECKER_OUTPUT_BINDING_CREATE: (
        PermissionId.ARTIFACT_BINDING_CREATE,
        ActionOwner.AUTH_ART_06B,
    ),
    ActionId.ARTIFACT_GUIDE_SOURCE_READ: (
        PermissionId.ARTIFACT_GUIDE_SOURCE_READ,
        ActionOwner.XINT_002_04B,
    ),
    ActionId.ARTIFACT_PRE_SUBMIT_CHECKER_INPUT_MATERIALIZE: (
        PermissionId.ARTIFACT_CHECKER_INPUT_MATERIALIZE,
        ActionOwner.XINT_002_06A,
    ),
    ActionId.ARTIFACT_POST_SUBMIT_CHECKER_INPUT_MATERIALIZE: (
        PermissionId.ARTIFACT_CHECKER_INPUT_MATERIALIZE,
        ActionOwner.AUTH_ART_06A,
    ),
    ActionId.ARTIFACT_CHECKER_OUTPUT_WRITE: (
        PermissionId.ARTIFACT_CHECKER_OUTPUT_WRITE,
        ActionOwner.AUTH_ART_06B,
    ),
    ActionId.ARTIFACT_REVIEW_PACKET_MATERIALIZE: (
        PermissionId.ARTIFACT_REVIEW_PACKET_MATERIALIZE,
        ActionOwner.XINT_002_07,
    ),
    ActionId.ARTIFACT_REVIEW_EVIDENCE_BINDING_CREATE: (
        PermissionId.ARTIFACT_BINDING_CREATE,
        ActionOwner.XINT_002_07,
    ),
    ActionId.PROJECT_GUIDE_SUFFICIENCY_RUN: (
        PermissionId.PROJECT_GUIDE_MANAGE,
        ActionOwner.AUTH_12E,
    ),
    ActionId.PROJECT_GUIDE_COMPILATION_REQUEST_AUTOMATIC: (
        PermissionId.PROJECT_GUIDE_COMPILATION_EXECUTE,
        ActionOwner.AUTH_12I,
    ),
    ActionId.PROJECT_GUIDE_COMPILATION_EXECUTE: (
        PermissionId.PROJECT_GUIDE_COMPILATION_EXECUTE,
        ActionOwner.AUTH_12I,
    ),
    ActionId.PROJECT_SUBMISSION_ARTIFACT_POLICY_DERIVE: (
        PermissionId.PROJECT_EFFECTIVE_POLICY_MANAGE,
        ActionOwner.AUTH_12F3,
    ),
    ActionId.PROJECT_POST_SUBMIT_CHECKER_POLICY_DERIVE: (
        PermissionId.PROJECT_EFFECTIVE_POLICY_MANAGE,
        ActionOwner.AUTH_12G,
    ),
    ActionId.PROJECT_SETUP_RUN_UPDATE: (
        PermissionId.PROJECT_GUIDE_MANAGE,
        ActionOwner.AUTH_12B2,
    ),
    ActionId.REVIEW_PREFERENCE_EXPIRY_RUN: (
        PermissionId.OPERATIONS_TIMER_RUN,
        ActionOwner.AUTH_REV_06,
    ),
    ActionId.REVIEW_LEASE_EXPIRY_RUN: (
        PermissionId.OPERATIONS_TIMER_RUN,
        ActionOwner.AUTH_REV_06,
    ),
    ActionId.REVIEW_RECONCILE_RUN: (
        PermissionId.OPERATIONS_RECONCILE_RUN,
        ActionOwner.AUTH_REV_11,
    ),
    ActionId.REVIEW_ARTIFACT_REFERENCE_RECONCILE: (
        PermissionId.OPERATIONS_RECONCILE_RUN,
        ActionOwner.AUTH_REV_12,
    ),
    ActionId.REVIEW_PROJECTION_REBUILD: (
        PermissionId.OPERATIONS_PROJECTION_REBUILD,
        ActionOwner.AUTH_REV_12,
    ),
    ActionId.COMPENSATION_FULFILLMENT_DISPATCH: (
        PermissionId.COMPENSATION_FULFILLMENT_DISPATCH,
        ActionOwner.FINANCE_FULFILLMENT,
    ),
    ActionId.COMPENSATION_FULFILLMENT_RECONCILE_EXECUTE: (
        PermissionId.COMPENSATION_FULFILLMENT_RECONCILE_EXECUTE,
        ActionOwner.FINANCE_FULFILLMENT,
    ),
    ActionId.FINANCE_OBLIGATION_ADMIT: (
        PermissionId.FINANCE_OBLIGATION_ADMIT,
        ActionOwner.FINANCE_FULFILLMENT,
    ),
    ActionId.FINANCE_OBLIGATION_READ: (
        PermissionId.FINANCE_OBLIGATION_READ,
        ActionOwner.FINANCE_FULFILLMENT,
    ),
    ActionId.FINANCE_CAPABILITY_READ: (
        PermissionId.FINANCE_CAPABILITY_READ,
        ActionOwner.FINANCE_FULFILLMENT,
    ),
    ActionId.FINANCE_EQUIVALENT_READ: (
        PermissionId.FINANCE_EQUIVALENT_READ,
        ActionOwner.FINANCE_FULFILLMENT,
    ),
    ActionId.FINANCE_OBLIGATION_PLAN_EXECUTE: (
        PermissionId.FINANCE_OBLIGATION_PLAN_EXECUTE,
        ActionOwner.FINANCE_FULFILLMENT,
    ),
    ActionId.FINANCE_DESTINATION_VERIFY: (
        PermissionId.FINANCE_DESTINATION_VERIFY,
        ActionOwner.FINANCE_FULFILLMENT,
    ),
    ActionId.FINANCE_POINTS_CREDIT_EXECUTE: (
        PermissionId.FINANCE_POINTS_CREDIT_EXECUTE,
        ActionOwner.FINANCE_FULFILLMENT,
    ),
    ActionId.FINANCE_TRANSFER_DISPATCH: (
        PermissionId.FINANCE_TRANSFER_DISPATCH,
        ActionOwner.FINANCE_FULFILLMENT,
    ),
    ActionId.FINANCE_TRANSFER_OBSERVE: (
        PermissionId.FINANCE_TRANSFER_OBSERVE,
        ActionOwner.FINANCE_FULFILLMENT,
    ),
    ActionId.FINANCE_TRANSFER_RECONCILE_EXECUTE: (
        PermissionId.FINANCE_TRANSFER_RECONCILE_EXECUTE,
        ActionOwner.FINANCE_FULFILLMENT,
    ),
    ActionId.FINANCE_CALLBACK_DISPATCH: (
        PermissionId.FINANCE_CALLBACK_DISPATCH,
        ActionOwner.FINANCE_FULFILLMENT,
    ),
    ActionId.FINANCE_PROVIDER_EVENT_ADMIT: (
        PermissionId.FINANCE_PROVIDER_EVENT_ADMIT,
        ActionOwner.FINANCE_FULFILLMENT,
    ),
}


def _index_service_actions(
    rows: dict[ServiceIdentity, frozenset[ActionId]],
) -> MappingProxyType[ServiceIdentity, frozenset[ActionId]]:
    if set(rows) != ACTION_BEARING_SERVICE_IDENTITIES:
        raise RuntimeError("service action matrix identity mismatch")
    if any(not actions for actions in rows.values()):
        raise RuntimeError("service action matrix row mismatch")
    if (
        frozenset((i, a) for i, actions in rows.items() for a in actions)
        != _EXPECTED_SERVICE_ACTION_MEMBERSHIPS
    ):
        raise RuntimeError("service action matrix row mismatch")
    if not FUTURE_INTENT_REQUIRED_ACTIONS.isdisjoint(
        action for actions in rows.values() for action in actions
    ):
        raise RuntimeError("future-intent action cannot enter the service matrix")
    if set(_SERVICE_ACTION_METADATA) != {a for actions in rows.values() for a in actions}:
        raise RuntimeError("service action metadata coverage mismatch")
    for action, (permission, owner) in _SERVICE_ACTION_METADATA.items():
        definition = ACTION_BY_ID[action]
        expected_availability = (
            ActionAvailability.ACTIVE
            if action in _ACTIVE_SERVICE_ACTIONS
            else ActionAvailability.PLANNED
        )
        if (
            definition.permission_id is not permission
            or definition.owner is not owner
            or definition.availability is not expected_availability
        ):
            raise RuntimeError("service action matrix metadata mismatch")
    return MappingProxyType(dict(rows))


SERVICE_ACTIONS_BY_IDENTITY = _index_service_actions(_SERVICE_ACTIONS)


def resolve_executable_action(action_id: ActionId) -> ActionDefinition:
    """Return active metadata and fail closed for planned actions."""
    definition = ACTION_BY_ID[action_id]
    if definition.availability is not ActionAvailability.ACTIVE:
        raise ValueError("authorization action is not active")
    return definition
