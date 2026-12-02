"""Exact closed catalogue and active unified proposal authority."""

from collections import Counter

import pytest

from app.modules.actors.api import SERVICE_IDENTITIES, ServiceIdentity
from app.modules.authorization.admin_service import AdminRoleGrantService

from app.modules.authorization.catalogue import (
    ACTION_IDS,
    ACTION_DEFINITIONS,
    ACTION_BY_ID,
    PERMISSION_IDS,
    HISTORICAL_PERMISSION_IDS,
    NEW_PERMISSION_IDS,
    ActionId,
    PermissionId,
    ActionOwner,
    ActionAvailability,
    resolve_executable_action,
    FUTURE_INTENT_REQUIRED_ACTIONS,
    SERVICE_ACTIONS_BY_IDENTITY,
)
from tests.authorization.catalogue_fixtures import (
    ART_CUSTODY_EXPECTATIONS,
    REV_CUSTODY_EXPECTATIONS,
    FIXED_SERVICE_ACTION_EXPECTATIONS,
)


def test_closed_permission_and_action_catalogue_is_exact_and_non_executable() -> None:
    from tests.authorization.catalogue_fixtures import (
        historical_permissions,
        new_permissions,
        expected,
    )

    assert {item.value for item in HISTORICAL_PERMISSION_IDS} == historical_permissions
    assert {item.value for item in NEW_PERMISSION_IDS} == new_permissions
    assert {item.value for item in PERMISSION_IDS} == historical_permissions | new_permissions
    assert len(ACTION_IDS) == len(ACTION_DEFINITIONS) == len(ACTION_BY_ID) == 235
    assert set(ACTION_BY_ID) == ACTION_IDS
    assert {definition.owner for definition in ACTION_DEFINITIONS} == set(ActionOwner)
    assert {
        definition.action_id.value: (
            definition.permission_id.value,
            definition.owner.value,
        )
        for definition in ACTION_DEFINITIONS
    } == expected
    assert {
        action: (
            ACTION_BY_ID[ActionId(action)].permission_id.value,
            ACTION_BY_ID[ActionId(action)].owner.value,
            ACTION_BY_ID[ActionId(action)].availability.value,
        )
        for action in ART_CUSTODY_EXPECTATIONS
    } == ART_CUSTODY_EXPECTATIONS
    assert {
        action: (
            ACTION_BY_ID[ActionId(action)].permission_id.value,
            ACTION_BY_ID[ActionId(action)].owner.value,
            ACTION_BY_ID[ActionId(action)].availability.value,
        )
        for action in REV_CUSTODY_EXPECTATIONS
    } == REV_CUSTODY_EXPECTATIONS
    assert {
        owner: sum(definition.owner is owner for definition in ACTION_DEFINITIONS)
        for owner in {
            ActionOwner.AUTH_ART_02D_OPERATOR,
            ActionOwner.AUTH_ART_02D_INTERNAL,
            ActionOwner.XINT_002_04B,
            ActionOwner.XINT_002_06A,
            ActionOwner.AUTH_ART_05,
            ActionOwner.AUTH_ART_06A,
            ActionOwner.AUTH_ART_06B,
            ActionOwner.XINT_002_04A,
            ActionOwner.XINT_002_05A,
            ActionOwner.XINT_002_07,
        }
    } == {
        ActionOwner.AUTH_ART_02D_OPERATOR: 8,
        ActionOwner.AUTH_ART_02D_INTERNAL: 4,
        ActionOwner.XINT_002_04B: 1,
        ActionOwner.XINT_002_06A: 1,
        ActionOwner.AUTH_ART_05: 2,
        ActionOwner.AUTH_ART_06A: 1,
        ActionOwner.AUTH_ART_06B: 2,
        ActionOwner.XINT_002_04A: 1,
        ActionOwner.XINT_002_05A: 1,
        ActionOwner.XINT_002_07: 2,
    }
    assert all(not owner.value.startswith("WS-ART-") for owner in ActionOwner)
    assert {
        owner: sum(definition.owner is owner for definition in ACTION_DEFINITIONS)
        for owner in {
            ActionOwner.AUTH_REV_05,
            ActionOwner.AUTH_REV_06,
            ActionOwner.AUTH_REV_07,
            ActionOwner.AUTH_REV_08,
            ActionOwner.AUTH_REV_09A,
            ActionOwner.AUTH_REV_11,
            ActionOwner.AUTH_REV_12,
            ActionOwner.XINT_003_08A,
            ActionOwner.XINT_003_08B,
        }
    } == {
        ActionOwner.AUTH_REV_05: 2,
        ActionOwner.AUTH_REV_06: 5,
        ActionOwner.AUTH_REV_07: 3,
        ActionOwner.AUTH_REV_08: 1,
        ActionOwner.AUTH_REV_09A: 1,
        ActionOwner.AUTH_REV_11: 5,
        ActionOwner.AUTH_REV_12: 2,
        ActionOwner.XINT_003_08A: 2,
        ActionOwner.XINT_003_08B: 1,
    }
    assert all(not owner.value.startswith("WS-REV-") for owner in ActionOwner)
    assert Counter(definition.availability for definition in ACTION_DEFINITIONS) == {
        ActionAvailability.ACTIVE: 171,
        ActionAvailability.PLANNED: 64,
    }
    assert (
        resolve_executable_action(ActionId.ACTOR_PROFILE_READ_SELF).permission_id
        is PermissionId.ACTOR_PROFILE_READ_SELF
    )
    with pytest.raises(ValueError, match="not active"):
        resolve_executable_action(ActionId.REVIEW_QUEUE_READ)
    with pytest.raises(TypeError):
        ACTION_BY_ID[ActionId.ACTOR_PROFILE_READ_SELF] = ACTION_DEFINITIONS[0]


@pytest.mark.parametrize(
    "action",
    [
        ActionId.PROJECT_GUIDE_COMPILATION_REVIEW_PACKAGE_READ,
        ActionId.PROJECT_GUIDE_COMPILATION_CORRECTION_REQUEST,
        ActionId.PROJECT_SUBMISSION_ARTIFACT_POLICY_APPROVE,
    ],
)
def test_proposal_actions_have_exact_executable_authority(action):
    definition = resolve_executable_action(action)
    assert definition is ACTION_BY_ID[action]
    assert definition.availability is ActionAvailability.ACTIVE
    assert definition.owner is ActionOwner.AUTH_12F4


def test_permission_definition_response_is_exact() -> None:
    permission_response = AdminRoleGrantService.permission_definitions()
    assert permission_response.total == 125
    assert [item.permission_id.value for item in permission_response.items] == sorted(
        permission.value for permission in PermissionId
    )


def test_fixed_service_action_matrix_and_activation_are_exact_and_immutable() -> None:
    expected = FIXED_SERVICE_ACTION_EXPECTATIONS
    assert set(SERVICE_ACTIONS_BY_IDENTITY) == SERVICE_IDENTITIES
    assert {
        identity: {action.value for action in actions}
        for identity, actions in SERVICE_ACTIONS_BY_IDENTITY.items()
    } == expected
    assert sum(map(len, SERVICE_ACTIONS_BY_IDENTITY.values())) == 61
    assert FUTURE_INTENT_REQUIRED_ACTIONS == {
        ActionId.REVIEW_FINDING_EVIDENCE_INGEST,
        ActionId.REVIEW_FINDING_RESPONSE_EVIDENCE_INGEST,
    }
    assert all(
        ACTION_BY_ID[action].availability is ActionAvailability.PLANNED
        for action in FUTURE_INTENT_REQUIRED_ACTIONS
    )
    assert FUTURE_INTENT_REQUIRED_ACTIONS.isdisjoint(
        set().union(*SERVICE_ACTIONS_BY_IDENTITY.values())
    )
    for action in SERVICE_ACTIONS_BY_IDENTITY[ServiceIdentity.COMPENSATION_ADAPTER]:
        assert resolve_executable_action(action) == ACTION_BY_ID[action]
    project_setup_actions = SERVICE_ACTIONS_BY_IDENTITY[ServiceIdentity.PROJECT_SETUP]
    assert {
        action: (
            ACTION_BY_ID[action].permission_id,
            ACTION_BY_ID[action].owner,
            ACTION_BY_ID[action].availability,
        )
        for action in project_setup_actions
    } == {
        ActionId.PROJECT_GUIDE_COMPILATION_REQUEST_AUTOMATIC: (
            PermissionId.PROJECT_GUIDE_COMPILATION_EXECUTE,
            ActionOwner.AUTH_12I,
            ActionAvailability.PLANNED,
        ),
        ActionId.PROJECT_GUIDE_COMPILATION_EXECUTE: (
            PermissionId.PROJECT_GUIDE_COMPILATION_EXECUTE,
            ActionOwner.AUTH_12I,
            ActionAvailability.ACTIVE,
        ),
        ActionId.PROJECT_GUIDE_COMPILATION_MODEL_PREPARE: (
            PermissionId.PROJECT_GUIDE_COMPILATION_MODEL_PREPARE,
            ActionOwner.PILOT_05,
            ActionAvailability.ACTIVE,
        ),
        ActionId.PROJECT_GUIDE_COMPILATION_MODEL_DISPATCH: (
            PermissionId.PROJECT_GUIDE_COMPILATION_MODEL_DISPATCH,
            ActionOwner.PILOT_05,
            ActionAvailability.ACTIVE,
        ),
        ActionId.PROJECT_GUIDE_COMPILATION_MODEL_OBSERVE: (
            PermissionId.PROJECT_GUIDE_COMPILATION_MODEL_OBSERVE,
            ActionOwner.PILOT_05,
            ActionAvailability.ACTIVE,
        ),
        ActionId.PROJECT_GUIDE_COMPILATION_MODEL_COMPLETE: (
            PermissionId.PROJECT_GUIDE_COMPILATION_MODEL_COMPLETE,
            ActionOwner.PILOT_05,
            ActionAvailability.ACTIVE,
        ),
        ActionId.PROJECT_GUIDE_SUFFICIENCY_RUN: (
            PermissionId.PROJECT_GUIDE_MANAGE,
            ActionOwner.AUTH_12E,
            ActionAvailability.ACTIVE,
        ),
        ActionId.PROJECT_SUBMISSION_ARTIFACT_POLICY_DERIVE: (
            PermissionId.PROJECT_EFFECTIVE_POLICY_MANAGE,
            ActionOwner.AUTH_12F3,
            ActionAvailability.ACTIVE,
        ),
        ActionId.PROJECT_POST_SUBMIT_CHECKER_POLICY_DERIVE: (
            PermissionId.PROJECT_EFFECTIVE_POLICY_MANAGE,
            ActionOwner.AUTH_12G,
            ActionAvailability.ACTIVE,
        ),
        ActionId.PROJECT_SETUP_RUN_UPDATE: (
            PermissionId.PROJECT_GUIDE_MANAGE,
            ActionOwner.AUTH_12B2,
            ActionAvailability.ACTIVE,
        ),
    }


def test_active_fixed_service_actions_are_exact():
    """Only the explicitly active fixed-service actions are executable."""
    active_internal = {
        ActionId.COMPENSATION_FULFILLMENT_REPORT,
        ActionId.COMPENSATION_FULFILLMENT_EXCEPTION_REPORT,
        ActionId.COMPENSATION_FULFILLMENT_SOURCE_READ,
        ActionId.CHECKER_PRE_SUBMIT_EXECUTE,
        ActionId.CHECKER_PRE_SUBMIT_FINALIZE,
        ActionId.CHECKER_POST_SUBMIT_EXECUTE,
        ActionId.CHECKER_POST_SUBMIT_FINALIZE,
        ActionId.CHECKER_MODEL_CALL_PREPARE,
        ActionId.CHECKER_MODEL_CALL_DISPATCH,
        ActionId.CHECKER_MODEL_CALL_RECOVER,
        ActionId.CHECKER_MODEL_CALL_OBSERVE,
        ActionId.CHECKER_MODEL_CALL_COMPLETE,
        ActionId.CHECKER_MODEL_CALL_GRANT,
        ActionId.ARTIFACT_POST_SUBMIT_CHECKER_INPUT_MATERIALIZE,
        ActionId.TASK_ASSIGNMENT_AUTHORITY_RECONCILE,
        ActionId.TASK_REVISION_EXPIRE,
        ActionId.TASK_REVISION_RECOVER,
        ActionId.OUTBOX_DISPATCH,
        ActionId.TASK_POST_SUBMIT_ROUTE,
        ActionId.ARTIFACT_VERIFICATION_EXECUTE,
        ActionId.ARTIFACT_PUT_ATTEMPT_RESOLVE,
        ActionId.ARTIFACT_PRE_SUBMIT_CHECKER_INPUT_MATERIALIZE,
        ActionId.ARTIFACT_PENDING_WORK_SCAN,
        ActionId.ARTIFACT_SUBMISSION_BINDING_CREATE,
        ActionId.ARTIFACT_SOURCE_CLEANUP,
        ActionId.ARTIFACT_SUBMISSION_FINALIZE,
        ActionId.ARTIFACT_CHECKER_OUTPUT_BINDING_CREATE,
        ActionId.ARTIFACT_CHECKER_OUTPUT_WRITE,
        ActionId.ARTIFACT_GUIDE_SOURCE_READ,
        ActionId.PROJECT_GUIDE_COMPILATION_EXECUTE,
        ActionId.PROJECT_GUIDE_COMPILATION_MODEL_PREPARE,
        ActionId.PROJECT_GUIDE_COMPILATION_MODEL_DISPATCH,
        ActionId.PROJECT_GUIDE_COMPILATION_MODEL_OBSERVE,
        ActionId.PROJECT_GUIDE_COMPILATION_MODEL_COMPLETE,
        ActionId.PROJECT_GUIDE_SUFFICIENCY_RUN,
        ActionId.PROJECT_SUBMISSION_ARTIFACT_POLICY_DERIVE,
        ActionId.PROJECT_SETUP_RUN_UPDATE,
        ActionId.PROJECT_POST_SUBMIT_CHECKER_POLICY_DERIVE,
    }
    assert {
        action
        for actions in SERVICE_ACTIONS_BY_IDENTITY.values()
        for action in actions
        if ACTION_BY_ID[action].availability is ActionAvailability.ACTIVE
    } == active_internal
    assert all(
        ACTION_BY_ID[action].availability is ActionAvailability.PLANNED
        for actions in SERVICE_ACTIONS_BY_IDENTITY.values()
        for action in actions
        if action not in active_internal
    )
    with pytest.raises(TypeError):
        SERVICE_ACTIONS_BY_IDENTITY[ServiceIdentity.ARTIFACT_VERIFIER] = frozenset()  # type: ignore[index]


@pytest.mark.parametrize("action", [
    "project.guide_sufficiency_report.create",
    "project.guide_sufficiency.warnings.acknowledge",
    "project.submission_artifact_policy.create",
    "project.submission_artifact_policy.update",
])
def test_retired_manual_guide_writes_have_no_live_authority(action):
    with pytest.raises(ValueError):
        ActionId(action)
