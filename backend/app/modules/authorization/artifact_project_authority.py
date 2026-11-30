"""Shared project-authority locks and ART resource evaluation for the AUTH kernel."""

from __future__ import annotations

from uuid import UUID

from app.modules.authorization.domain.submission_intake import (
    IntakeAcceptanceResourceContext,
    IntakeReservationResourceContext,
    SubmissionUploadAuthorizeResourceContext,
)
from app.modules.authorization.catalogue import ActionAvailability, ActionId
from app.modules.authorization.schemas import AdminRole
from app.modules.authorization.domain.task_authority import (
    TASK_ACTIONS, TASK_IMPORT_BATCH_ACTIONS, TASK_PROJECT_ROLE_READ_ACTIONS, TASK_SUBMITTER_ACTIONS,
    evaluate_task_authority,
)
from app.modules.authorization.runtime import (
    AuthorizationDenialCode,
    HumanAuthorizationContext,
    MatchedAuthorityKind,
    PreparedAuthorizationUnsupported,
    PreparedAuthorityScopeKind,
    SubmissionBundlePreparationResourceContext,
    SubmissionCreationResourceContext,
)


PROJECT_SUBMITTER_ACTIONS = TASK_SUBMITTER_ACTIONS | {
    ActionId.ARTIFACT_SUBMISSION_BUNDLE_PREPARE, ActionId.SUBMISSION_CREATE, ActionId.SUBMISSION_INTAKE_RESERVE,
    ActionId.SUBMISSION_UPLOAD_AUTHORIZE,
}
PROJECT_AUTHORITY_ACTIONS = TASK_ACTIONS | TASK_IMPORT_BATCH_ACTIONS | PROJECT_SUBMITTER_ACTIONS | {
    ActionId.ARTIFACT_GUIDE_SOURCE_INGEST,
    ActionId.ARTIFACT_TASK_IMPORT_SOURCE_DECLARE,
    ActionId.ARTIFACT_TASK_IMPORT_SOURCE_UPLOAD,
    ActionId.ARTIFACT_TASK_IMPORT_SOURCE_READ,
}

TASK_IMPORT_SOURCE_ACTIONS = frozenset({
    ActionId.ARTIFACT_TASK_IMPORT_SOURCE_DECLARE,
    ActionId.ARTIFACT_TASK_IMPORT_SOURCE_UPLOAD,
    ActionId.ARTIFACT_TASK_IMPORT_SOURCE_READ,
})


async def lock_project_authority(repository, context, scope, action, locked_context):
    """Dispatch the closed project-action set to its existing authority owner."""
    if action.action_id in TASK_PROJECT_ROLE_READ_ACTIONS:
        return await lock_contributor_authority(repository, context, scope, locked_context)
    if action.action_id in PROJECT_SUBMITTER_ACTIONS:
        return await lock_submitter_authority(repository, context, scope, locked_context)
    if action.action_id not in PROJECT_AUTHORITY_ACTIONS:
        raise PreparedAuthorizationUnsupported(AuthorizationDenialCode.ACTION_UNAVAILABLE)
    return await lock_project_admin_authority(
        repository, context, scope, action.permission_id, locked_context,
        system_scope_only=action.action_id in {
            ActionId.OPERATIONS_TASK_LOCKED_CONTEXT_READ,
        },
        allowed_roles={
            **{action: frozenset({AdminRole.PROJECT_MANAGER}) for action in TASK_IMPORT_SOURCE_ACTIONS | TASK_IMPORT_BATCH_ACTIONS},
            ActionId.PROJECT_TASK_LOCKED_CONTEXT_READ: frozenset({AdminRole.PROJECT_MANAGER}),
            ActionId.OPERATIONS_TASK_LOCKED_CONTEXT_READ: frozenset({AdminRole.OPERATOR}),
            ActionId.AUDIT_TASK_LOCKED_CONTEXT_READ: frozenset({AdminRole.AUDIT_AUTHORITY}),
            ActionId.AUDIT_TASK_EVIDENCE_READ: frozenset({AdminRole.AUDIT_AUTHORITY}),
        }.get(action.action_id),
    )


async def lock_project_admin_authority(
    repository, context, scope, permission_id, locked_context, *, system_scope_only=False, allowed_roles=None,
):
    """Lock a project-covering admin grant, or require a system grant for override."""
    if (
        not isinstance(context, HumanAuthorizationContext)
        or scope.kind is not PreparedAuthorityScopeKind.PROJECT
        or scope.project_id is None
    ):
        raise PreparedAuthorizationUnsupported(AuthorizationDenialCode.SCOPE_NOT_AUTHORIZED)
    locked = await repository.lock_request_actor(context.identity_link_id, context.actor_profile_id)
    context = locked_context(locked, context)
    grant = await repository.find_effective_grant(
        context.actor_profile_id,
        permission_id,
        scope_project_id=scope.project_id,
        system_scope_only=system_scope_only,
        allowed_roles=allowed_roles,
        for_update=True,
    )
    if grant is None:
        raise PreparedAuthorizationUnsupported(AuthorizationDenialCode.PERMISSION_NOT_GRANTED)
    return context, grant


def evaluate_project_authority(action, context, authority, resource, lifecycle_denial):
    """Keep each resource guard distinct while sharing the closed dispatch boundary."""
    if action.action_id in TASK_ACTIONS:
        return evaluate_task_authority(action, context, authority, resource, lifecycle_denial)
    if action.action_id in TASK_IMPORT_SOURCE_ACTIONS | TASK_IMPORT_BATCH_ACTIONS:
        from app.modules.authorization.runtime import TaskImportSourceResourceContext, TaskImportBatchResourceContext
        expected_resource = (TaskImportBatchResourceContext if action.action_id in TASK_IMPORT_BATCH_ACTIONS
                             else TaskImportSourceResourceContext)
        denial = lifecycle_denial
        if denial is None and action.availability is not ActionAvailability.ACTIVE:
            denial = AuthorizationDenialCode.ACTION_UNAVAILABLE
        if denial is None and (
            type(resource) is not expected_resource
            or resource.scope_project_id != authority.scope_project_id
            or resource.actor_profile_id != context.actor_profile_id
            or resource.identity_link_id != context.identity_link_id
        ):
            denial = AuthorizationDenialCode.RESOURCE_GUARD_DENIED
        if denial is None and (authority.matched_grant_id is None or authority.matched_grant_status != "active"):
            denial = AuthorizationDenialCode.PERMISSION_NOT_GRANTED
        return (denial, None, None, None) if denial is not None else (
            None, MatchedAuthorityKind.ADMIN_ROLE_GRANT, authority.matched_grant_id, authority.scope_project_id,
        )
    if action.action_id is ActionId.ARTIFACT_GUIDE_SOURCE_INGEST:
        return evaluate_guide_ingest_authority(action, authority, resource, lifecycle_denial)
    if action.action_id in PROJECT_SUBMITTER_ACTIONS:
        return evaluate_submitter_authority(action, context, authority, resource, lifecycle_denial)
    return AuthorizationDenialCode.ACTION_UNAVAILABLE, None, None, None


def evaluate_guide_ingest_authority(action, authority, resource, lifecycle_denial):
    """Evaluate guide-ingest facts against the locked project authority."""
    from app.modules.authorization.runtime import GuideSourceIngestResourceContext

    denial = lifecycle_denial
    if denial is None and action.availability is not ActionAvailability.ACTIVE:
        denial = AuthorizationDenialCode.ACTION_UNAVAILABLE
    elif denial is None and not isinstance(resource, GuideSourceIngestResourceContext):
        denial = AuthorizationDenialCode.RESOURCE_GUARD_DENIED
    elif denial is None and resource.scope_project_id != authority.scope_project_id:
        denial = AuthorizationDenialCode.SCOPE_NOT_AUTHORIZED
    elif denial is None and (
        authority.matched_grant_id is None or authority.matched_grant_status != "active"
    ):
        denial = AuthorizationDenialCode.PERMISSION_NOT_GRANTED
    if denial is not None:
        return denial, None, None, None
    return (
        None,
        MatchedAuthorityKind.ADMIN_ROLE_GRANT,
        authority.matched_grant_id,
        authority.scope_project_id,
    )


async def lock_submitter_authority(repository, context, scope, locked_context):
    """Lock the exact human identity and active submitter grant."""
    if (
        not isinstance(context, HumanAuthorizationContext)
        or scope.kind is not PreparedAuthorityScopeKind.PROJECT
        or scope.project_id is None
    ):
        raise PreparedAuthorizationUnsupported(AuthorizationDenialCode.SCOPE_NOT_AUTHORIZED)
    locked = await repository.lock_request_actor(context.identity_link_id, context.actor_profile_id)
    context = locked_context(locked, context)
    grant = await repository.find_active_project_role(
        project_id=scope.project_id,
        actor_profile_id=context.actor_profile_id,
        role="submitter",
        for_update=True,
    )
    if grant is None or (scope.grant_id is not None and grant.id != scope.grant_id):
        raise PreparedAuthorizationUnsupported(AuthorizationDenialCode.PERMISSION_NOT_GRANTED)
    return context, grant


async def lock_contributor_authority(repository, context, scope, locked_context):
    """Lock one deterministic active Submitter or Reviewer grant on the exact project."""
    if (
        not isinstance(context, HumanAuthorizationContext)
        or scope.kind is not PreparedAuthorityScopeKind.PROJECT
        or scope.project_id is None
    ):
        raise PreparedAuthorizationUnsupported(AuthorizationDenialCode.SCOPE_NOT_AUTHORIZED)
    locked = await repository.lock_request_actor(context.identity_link_id, context.actor_profile_id)
    context = locked_context(locked, context)
    grant = await repository.find_active_project_role_any(
        project_id=scope.project_id,
        actor_profile_id=context.actor_profile_id,
        for_update=True,
    )
    if grant is None:
        raise PreparedAuthorizationUnsupported(AuthorizationDenialCode.PERMISSION_NOT_GRANTED)
    return context, grant


def evaluate_submitter_authority(action, context, authority, resource, lifecycle_denial):
    """Evaluate the exact final facts against the locked submitter authority."""
    denial = lifecycle_denial
    if denial is None and action.availability is not ActionAvailability.ACTIVE:
        denial = AuthorizationDenialCode.ACTION_UNAVAILABLE
    elif denial is None and (
        type(resource) not in {
            ActionId.SUBMISSION_INTAKE_RESERVE: (IntakeReservationResourceContext,),
            ActionId.SUBMISSION_UPLOAD_AUTHORIZE: (SubmissionUploadAuthorizeResourceContext,),
            ActionId.ARTIFACT_SUBMISSION_BUNDLE_PREPARE: (SubmissionBundlePreparationResourceContext,),
            ActionId.SUBMISSION_CREATE: (SubmissionCreationResourceContext, IntakeAcceptanceResourceContext),
        }.get(action.action_id, ())
    ):
        denial = AuthorizationDenialCode.RESOURCE_GUARD_DENIED
    elif denial is None and resource.scope_project_id != authority.scope_project_id:
        denial = AuthorizationDenialCode.SCOPE_NOT_AUTHORIZED
    elif denial is None and (
        resource.actor_profile_id != context.actor_profile_id
        or resource.identity_link_id != context.identity_link_id
    ):
        denial = AuthorizationDenialCode.RESOURCE_GUARD_DENIED
    elif denial is None and (
        authority.matched_grant_id is None or authority.matched_grant_status != "active"
    ):
        denial = AuthorizationDenialCode.PERMISSION_NOT_GRANTED
    if denial is not None:
        return denial, None, None, None
    return (
        None,
        MatchedAuthorityKind.PROJECT_ROLE_GRANT,
        authority.matched_grant_id,
        authority.scope_project_id,
    )


async def lock_project_role_mutation_principals(repository, context, scope, action_id):
    """Fence role targets before Project access; AuthorityControl is already held."""
    target_actor_profile_id = None
    if action_id is ActionId.PROJECT_ROLE_GRANT_ISSUE:
        if scope.target_actor_profile_id is None or scope.role is None:
            raise PreparedAuthorizationUnsupported(AuthorizationDenialCode.RESOURCE_GUARD_DENIED)
        target_actor_profile_id = scope.target_actor_profile_id
    elif action_id is ActionId.PROJECT_ROLE_GRANT_REVOKE:
        if scope.project_id is not None and scope.grant_id is not None:
            # Only the stored exact-project target can select this lock. Grant
            # identity is immutable; the router still locks and validates the
            # final resource before consume. No new public selector is needed.
            target = await repository.get_project_role_grant(
                project_id=scope.project_id, grant_id=scope.grant_id,
            )
            if target is not None:
                target_actor_profile_id = UUID(target[0].actor_profile_id)
    else:
        raise PreparedAuthorizationUnsupported(AuthorizationDenialCode.ACTION_UNAVAILABLE)
    if target_actor_profile_id is not None:
        locked, _target_eligible = await repository.lock_project_role_principals(
            caller_actor_profile_id=context.actor_profile_id,
            caller_identity_link_id=context.identity_link_id,
            target_actor_profile_id=target_actor_profile_id,
        )
        # Target eligibility is an issuance decision, never a revocation guard.
        return locked
    # Missing or foreign targets retain the concealed final resource denial.
    return await repository.lock_request_actor(context.identity_link_id, context.actor_profile_id)
