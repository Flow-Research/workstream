"""Pure resource guards for fixed-service prepared authorization."""

from __future__ import annotations

from uuid import UUID

from app.core.hashing import canonical_json_hash
from app.modules.authorization.catalogue import ActionId, ActionAvailability, SERVICE_ACTIONS_BY_IDENTITY
from app.modules.authorization.domain.fulfillment_evidence import (
    FULFILLMENT_EVIDENCE_ACTIONS, FulfillmentEvidenceResourceContext, fulfillment_evidence_action_matches,
    parse_fulfillment_evidence_binding,
)
from app.modules.authorization.domain.prepared_checker_runtime import checker_runtime_project_id
from app.modules.authorization.domain.model_usage import (
    CHECKER_MODEL_CALL_ACTIONS,
    SETUP_MODEL_USAGE_ACTIONS,
    CheckerModelCallResourceContext,
    SetupModelUsageResourceContext,
)
from app.modules.authorization.domain.checker_outputs import (
    CHECKER_OUTPUT_ACTIONS,
    CheckerOutputResourceContext,
)
from app.modules.authorization.domain.post_submit_routing import (
    ROUTE,
    PostSubmitRoutingResourceContext,
    parse_post_submit_routing_prepare,
)
from app.modules.authorization.domain.post_submit import (
    POST_SUBMIT_ACTIONS,
    PostSubmitResourceContext,
    parse_post_submit_prepare,
)
from app.modules.authorization.domain.pre_submit import (
    PRE_SUBMIT_ACTIONS,
    PreSubmitResourceContext,
    parse_pre_submit_prepare,
)
from app.modules.authorization.domain.assignment_invalidation import (
    AssignmentInvalidationResourceContext,
    parse_assignment_invalidation_binding,
)
from app.modules.authorization.domain.revision_expiry import (
    RevisionExpiryResourceContext,
    parse_revision_expiry_binding,
)
from app.modules.authorization.domain.revision_recovery import (
    RevisionRecoveryResourceContext,
    parse_revision_recovery_binding,
)
from app.modules.authorization.domain.outbox_dispatch import (
    OutboxDispatchResourceContext,
    prepared_outbox_digest,
)
from app.modules.authorization.domain.post_policy import PostPolicyResourceContext, DERIVE
from app.modules.authorization.domain.guide_compilation import (
    ProjectGuideCompilationExecuteResourceContext,
    ProjectGuideCompilationRequestResourceContext,
)
from app.modules.authorization.domain.guide_compilation_projections import (
    ProjectGuideProjectionResourceContext,
)
from app.modules.authorization.domain.project_setup_finalization import (
    ProjectSetupFinalizationResourceContext,
)
from app.modules.authorization.api.submission_finalization import SubmissionFinalizationResourceContext
from app.modules.authorization.api.submission_cleanup import SubmissionSourceCleanupResourceContext
from app.modules.authorization.runtime import (
    AuthorizationDenialCode,
    ArtifactPendingWorkResourceContext,
    ArtifactPutAttemptResourceContext,
    ArtifactVerificationJobResourceContext,
    GuideSourceReadResourceContext,
    SubmissionBindingResourceContext,
    PreSubmitCheckerInputResourceContext,
    AuthorizationResourceContext,
    PreparedAuthorityScope,
    PreparedAuthorityScopeKind,
)

ARTIFACT_INTERNAL_RESOURCES = {
    ActionId.ARTIFACT_GUIDE_SOURCE_READ: ("guide_source_read", GuideSourceReadResourceContext),
    ActionId.ARTIFACT_PRE_SUBMIT_CHECKER_INPUT_MATERIALIZE: (
        "pre_submit_checker_input",
        PreSubmitCheckerInputResourceContext,
    ),
    ActionId.ARTIFACT_SOURCE_CLEANUP: (
        "submission_source_cleanup", SubmissionSourceCleanupResourceContext,
    ),
    ActionId.ARTIFACT_SUBMISSION_FINALIZE: (
        "submission_finalization", SubmissionFinalizationResourceContext,
    ),
    ActionId.ARTIFACT_SUBMISSION_BINDING_CREATE: (
        "submission_binding",
        SubmissionBindingResourceContext,
    ),
    ActionId.ARTIFACT_PUT_ATTEMPT_RESOLVE: (
        "artifact_put_attempt",
        ArtifactPutAttemptResourceContext,
    ),
    ActionId.ARTIFACT_VERIFICATION_EXECUTE: (
        "artifact_verification_job",
        ArtifactVerificationJobResourceContext,
    ),
    ActionId.ARTIFACT_PENDING_WORK_SCAN: (
        "artifact_pending_work",
        ArtifactPendingWorkResourceContext,
    ),
}

EXACT_ARTIFACT_RESOURCE_BY_ACTION = {
    action: ARTIFACT_INTERNAL_RESOURCES[action]
    for action in (
        ActionId.ARTIFACT_GUIDE_SOURCE_READ,
        ActionId.ARTIFACT_PRE_SUBMIT_CHECKER_INPUT_MATERIALIZE,
        ActionId.ARTIFACT_SOURCE_CLEANUP,
        ActionId.ARTIFACT_SUBMISSION_FINALIZE,
        ActionId.ARTIFACT_SUBMISSION_BINDING_CREATE,
    )
}

_PROJECT_SETUP_ACTIONS = frozenset(
    {
        ActionId.PROJECT_GUIDE_SUFFICIENCY_RUN,
        ActionId.PROJECT_SUBMISSION_ARTIFACT_POLICY_DERIVE,
        ActionId.PROJECT_GUIDE_COMPILATION_EXECUTE,
        ActionId.PROJECT_GUIDE_COMPILATION_REQUEST_AUTOMATIC,
        ActionId.PROJECT_SETUP_RUN_UPDATE,
        DERIVE,
        *SETUP_MODEL_USAGE_ACTIONS,
    }
)


def is_project_setup_scope(action_id: ActionId, scope: PreparedAuthorityScope) -> bool:
    """Return whether a fixed setup action has one exact project scope."""
    return (
        action_id in _PROJECT_SETUP_ACTIONS
        and scope.kind is PreparedAuthorityScopeKind.PROJECT
        and scope.project_id is not None
    )


def project_setup_resource_matches(
    action_id: ActionId,
    resource: AuthorizationResourceContext,
    project_id: UUID | None,
) -> bool | None:
    """Validate setup-service facts, or return None for non-setup actions."""
    if action_id == DERIVE:
        return (
            type(resource) is PostPolicyResourceContext
            and resource.facts.locator.action_id == DERIVE
            and resource.scope_project_id == project_id
        )
    if action_id is ActionId.PROJECT_SETUP_RUN_UPDATE:
        return (
            isinstance(resource, ProjectSetupFinalizationResourceContext)
            and resource.scope_project_id == project_id
        )
    if action_id in {
        ActionId.PROJECT_GUIDE_SUFFICIENCY_RUN,
        ActionId.PROJECT_SUBMISSION_ARTIFACT_POLICY_DERIVE,
    }:
        expected_component = (
            "guide_sufficiency"
            if action_id is ActionId.PROJECT_GUIDE_SUFFICIENCY_RUN
            else "submission_artifact_policy"
        )
        return (
            isinstance(resource, ProjectGuideProjectionResourceContext)
            and resource.component == expected_component
            and resource.scope_project_id == project_id
        )
    if action_id is ActionId.PROJECT_GUIDE_COMPILATION_EXECUTE:
        return (
            isinstance(resource, ProjectGuideCompilationExecuteResourceContext)
            and resource.scope_project_id == project_id
        )
    if action_id is ActionId.PROJECT_GUIDE_COMPILATION_REQUEST_AUTOMATIC:
        return (
            isinstance(resource, ProjectGuideCompilationRequestResourceContext)
            and resource.trigger == "automatic_source_ready"
            and resource.scope_project_id == project_id
        )
    if action_id in SETUP_MODEL_USAGE_ACTIONS:
        return (
            type(resource) is SetupModelUsageResourceContext
            and resource.action_id is action_id
            and resource.scope_project_id == project_id
        )
    return None


def fixed_service_scope_project(action_id, scope, artifact_resource):
    """Admit exact setup, dispatcher or artifact scopes without conflating owners."""
    outbox = (
        action_id
        in {
            ActionId.OUTBOX_DISPATCH,
            ActionId.TASK_ASSIGNMENT_AUTHORITY_RECONCILE,
            ActionId.TASK_REVISION_EXPIRE,
            ActionId.TASK_REVISION_RECOVER,
        }
        and scope.kind is PreparedAuthorityScopeKind.PROJECT
        and scope.project_id is not None
    )
    if (
        is_project_setup_scope(action_id, scope)
        or outbox
        or (
            action_id
            in FULFILLMENT_EVIDENCE_ACTIONS
            | PRE_SUBMIT_ACTIONS
            | POST_SUBMIT_ACTIONS
            | CHECKER_MODEL_CALL_ACTIONS
            | CHECKER_OUTPUT_ACTIONS
            | {ROUTE}
            and scope.kind is PreparedAuthorityScopeKind.PROJECT
            and scope.project_id is not None
        )
    ):
        return scope.project_id
    if (
        artifact_resource is None
        or scope.kind is not PreparedAuthorityScopeKind.ARTIFACT_INTERNAL
        or scope.artifact_resource_type != artifact_resource[0]
    ):
        from app.modules.authorization.runtime import (
            PreparedAuthorizationUnsupported,
            AuthorizationDenialCode,
        )

        raise PreparedAuthorizationUnsupported(AuthorizationDenialCode.RESOURCE_GUARD_DENIED)
    return None


def fixed_service_resource_matches(
    action_id, resource, project_id, artifact_type, artifact_id, expected,
    *, actor_profile_id, identity_link_id,
):
    """Check the final resource against the exact prepared service scope."""
    if action_id in FULFILLMENT_EVIDENCE_ACTIONS:
        return fulfillment_evidence_action_matches(
            action_id, resource, project_id, actor_profile_id, identity_link_id,
        )
    if action_id is ROUTE:
        return (
            type(resource) is PostSubmitRoutingResourceContext
            and resource.scope_project_id == project_id
        )
    if action_id in POST_SUBMIT_ACTIONS:
        return (
            type(resource) is PostSubmitResourceContext
            and resource.action_id is action_id
            and resource.scope_project_id == project_id
        )
    if action_id in CHECKER_MODEL_CALL_ACTIONS:
        return (
            type(resource) is CheckerModelCallResourceContext
            and resource.action_id is action_id
            and resource.scope_project_id == project_id
        )
    if action_id in CHECKER_OUTPUT_ACTIONS:
        return (
            type(resource) is CheckerOutputResourceContext
            and resource.action_id is action_id
            and resource.scope_project_id == project_id
        )
    if action_id in PRE_SUBMIT_ACTIONS:
        return (
            type(resource) is PreSubmitResourceContext
            and resource.action_id is action_id
            and resource.scope_project_id == project_id
        )
    if action_id is ActionId.TASK_ASSIGNMENT_AUTHORITY_RECONCILE:
        return (
            type(resource) is AssignmentInvalidationResourceContext
            and resource.scope_project_id == project_id
        )
    if action_id is ActionId.TASK_REVISION_EXPIRE:
        return (
            type(resource) is RevisionExpiryResourceContext
            and resource.scope_project_id == project_id
        )
    if action_id is ActionId.TASK_REVISION_RECOVER:
        return (
            type(resource) is RevisionRecoveryResourceContext
            and resource.scope_project_id == project_id
        )
    if action_id is ActionId.OUTBOX_DISPATCH:
        return (
            type(resource) is OutboxDispatchResourceContext
            and resource.scope_project_id == project_id
        )
    setup = project_setup_resource_matches(action_id, resource, project_id)
    if setup is not None:
        return setup
    return (
        expected is not None
        and isinstance(resource, expected[1])
        and resource.resource_type == artifact_type
        and resource.resource_id == artifact_id
    )


def prepared_request_digest(value):
    """One canonical request commitment shared by PREP issuance and consumption."""
    return canonical_json_hash(
        {"domain": "workstream.prepared_authorization.request.v1", "request": value}
    )


def prepared_fixed_service_bindings(action, caller_input, scope, context, invalid_error):
    """Keep exact dispatcher and assignment effect commitments with service guards."""
    request = caller_input.request_value
    if action is ROUTE:
        routing = parse_post_submit_routing_prepare(action, request, invalid_error)
        if not (
            scope.kind is PreparedAuthorityScopeKind.PROJECT and scope.project_id == routing.project_id
            and caller_input.idempotency_key == context.request_id == context.correlation_id
            == routing.route_operation_id
        ):
            raise invalid_error("invalid prepared routing request")
        return {"routing_request": routing}
    bindings = {
        "fulfillment_evidence_context": parse_fulfillment_evidence_binding(
            action, request, invalid_error,
        ),
        "pre_submit_prepare_context": parse_pre_submit_prepare(action, request, invalid_error),
        "post_submit_prepare_context": parse_post_submit_prepare(action, request, invalid_error),
        "assignment_invalidation_context": parse_assignment_invalidation_binding(
            action, request, invalid_error
        ),
        "revision_expiry_context": parse_revision_expiry_binding(action, request, invalid_error),
        "revision_recovery_context": parse_revision_recovery_binding(
            action, request, invalid_error
        ),
        "outbox_dispatch_digest": prepared_outbox_digest(action, request, invalid_error),
    }
    require_fulfillment_evidence_request(
        action, caller_input, scope, context, bindings["fulfillment_evidence_context"], invalid_error,
    )
    return bindings


def prepared_service_resource_scope(action_id, resource, artifact_resource):
    """Normalize the existing exact service resources before human/admin scopes."""
    if (
        action_id in FULFILLMENT_EVIDENCE_ACTIONS
        and isinstance(resource, FulfillmentEvidenceResourceContext)
    ):
        return PreparedAuthorityScope(
            kind=PreparedAuthorityScopeKind.PROJECT, project_id=resource.scope_project_id,
        )
    if artifact_resource is not None and isinstance(resource, artifact_resource[1]):
        return PreparedAuthorityScope(kind=PreparedAuthorityScopeKind.ARTIFACT_INTERNAL, artifact_resource_type=artifact_resource[0], artifact_resource_id=resource.resource_id)
    if isinstance(resource, (ProjectGuideProjectionResourceContext, PostPolicyResourceContext, OutboxDispatchResourceContext, AssignmentInvalidationResourceContext, RevisionExpiryResourceContext, RevisionRecoveryResourceContext, PreSubmitResourceContext, PostSubmitResourceContext, PostSubmitRoutingResourceContext)):
        return PreparedAuthorityScope(
            kind=PreparedAuthorityScopeKind.PROJECT,
            project_id=resource.scope_project_id,
        )
    if checker_runtime_project := checker_runtime_project_id(action_id, resource):
        return PreparedAuthorityScope(kind=PreparedAuthorityScopeKind.PROJECT, project_id=checker_runtime_project)
    return None


def require_fulfillment_evidence_request(action, caller_input, scope, context, resource, invalid_error):
    """Bind the callback event or exact read request to its actual principal."""
    if action not in FULFILLMENT_EVIDENCE_ACTIONS:
        return
    operation_id = (
        resource.facts.external_event_id
        if action is ActionId.COMPENSATION_FULFILLMENT_REPORT
        else resource.facts.exception_event_id
        if action is ActionId.COMPENSATION_FULFILLMENT_EXCEPTION_REPORT
        else context.request_id
    )
    if not (
        scope.kind is PreparedAuthorityScopeKind.PROJECT
        and caller_input.idempotency_key == operation_id
        and fulfillment_evidence_action_matches(
            action, resource, scope.project_id, context.actor_profile_id, context.identity_link_id,
        )
    ):
        raise invalid_error("invalid fulfillment evidence request")


def fixed_service_prepared_denial(action, resource, project_id, artifact_type, artifact_id, expected, context):
    """Apply fixed-service availability, matrix and exact-resource guards once."""
    if action.availability is not ActionAvailability.ACTIVE:
        return AuthorizationDenialCode.ACTION_UNAVAILABLE
    if action.action_id not in SERVICE_ACTIONS_BY_IDENTITY.get(context.service_identity, ()):
        return AuthorizationDenialCode.PERMISSION_NOT_GRANTED
    if not fixed_service_resource_matches(
        action.action_id, resource, project_id, artifact_type, artifact_id, expected,
        actor_profile_id=context.actor_profile_id, identity_link_id=context.identity_link_id,
    ):
        return AuthorizationDenialCode.RESOURCE_GUARD_DENIED
    return None
