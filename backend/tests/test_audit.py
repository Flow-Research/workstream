# pyright: reportOptionalSubscript=false
from __future__ import annotations

import asyncio
from collections import UserDict
from collections.abc import Mapping
import json
from types import MappingProxyType
from typing import cast
from uuid import UUID
from app.core.identifiers import new_record_id
import warnings

from pydantic import ValidationError
import pytest
from sqlalchemy import delete, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import (  # type: ignore[import-not-found]
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.adapters.audit import task_transition_audit
from app.modules.audit.repository import AuditRepository, LifecycleAuditConflict
from app.modules.audit.schemas import (
    ActorReferenceKind,
    AuthorityAuditEventInput,
    AuthorityEventType,
    LifecycleAuditEntityType,
    LifecycleAuditEventInput,
    LifecycleAuditEventType,
    LifecycleAuditReason,
    LifecycleAuditReferenceKind,
)
from app.modules.audit.service import AuditService, LifecycleAuditParticipant
from app.modules.tasks.api.authorization import TaskAuthorityDecision
from app.modules.tasks.api.revision_exhaustion import TaskRevisionExhaustionAuditFacts
from app.modules.tasks.models import AuditEvent
from tests.assertion_helpers import assert_secret_not_retained


@pytest.fixture
def audit_database_env(clean_postgres_database: str) -> str:
    """Use the clean migrated database for audit tests."""
    return clean_postgres_database


@pytest.fixture
async def audit_factory(audit_database_env: str):
    """Provide independent sessions over the isolated migrated database."""
    engine = create_async_engine(audit_database_env)
    async with engine.connect() as connection:
        existing = set(
            (
                await connection.execute(text("select id from audit_events"))
            ).scalars()
        )
    try:
        yield async_sessionmaker(engine, expire_on_commit=False)
    finally:
        async with engine.begin() as connection:
            created = (
                set(
                    (
                        await connection.execute(
                            text("select id from audit_events")
                        )
                    ).scalars()
                )
                - existing
            )
            if created:
                await connection.execute(text("lock table audit_events in access exclusive mode"))
                await connection.execute(
                    text(
                        "alter table audit_events disable trigger audit_events_reject_update_delete"
                    )
                )
                await connection.execute(delete(AuditEvent).where(AuditEvent.id.in_(created)))
                await connection.execute(text("set constraints all immediate"))
                await connection.execute(
                    text("alter table audit_events enable trigger audit_events_reject_update_delete")
                )
        await engine.dispose()


def _authority_input(event_type: AuthorityEventType, **overrides) -> AuthorityAuditEventInput:
    event_id = overrides.pop("event_id", new_record_id())
    defaults = {
        AuthorityEventType.SENSITIVE_AUTHORIZATION_ALLOWED: {
            "entity_type": "authorization_decision",
            "reason": "authorization_evaluation",
            "after_facts": {"allowed": True},
        },
        AuthorityEventType.SENSITIVE_AUTHORIZATION_DENIED: {
            "entity_type": "authorization_decision",
            "reason": "authorization_evaluation",
            "after_facts": {"allowed": False},
        },
        AuthorityEventType.AUTHORITY_INVALIDATION_REQUESTED: {
            "entity_type": "authority_invalidation",
            "reason": "authority_state_changed",
            "before_facts": {"effective": True},
            "after_facts": {"effective": False},
        },
    }[event_type]
    values = {
        "event_id": event_id,
        "event_type": event_type,
        "entity_id": str(event_id),
        "actor_ref_kind": ActorReferenceKind.SYSTEM_PRINCIPAL,
        "actor_ref": "workstream:system:bootstrap",
        "request_id": new_record_id(),
        "correlation_id": new_record_id(),
        "permission_id": "actor.profile.read_any",
        **defaults,
    }
    values.update(overrides)
    return AuthorityAuditEventInput(**values)




def test_project_create_audit_event_binds_operation_to_future_project() -> None:
    operation_id, project_id = new_record_id(), new_record_id()
    event = _authority_input(
        AuthorityEventType.SENSITIVE_AUTHORIZATION_ALLOWED,
        permission_id="project.create",
        action_id="project.create",
        resource_type="project_create_operation",
        resource_id=str(operation_id),
        target_ref_kind="project",
        target_ref_id=str(project_id),
        after_facts={
            "allowed": True,
            "resource_context_digest": f"sha256:{'a' * 64}",
        },
    )

    assert event.resource_id == str(operation_id)
    assert event.target_ref_kind == "project"
    assert event.target_ref_id == str(project_id)


async def test_planned_action_denial_persists_with_bounded_mapping(audit_factory) -> None:
    value = _authority_input(
        AuthorityEventType.SENSITIVE_AUTHORIZATION_DENIED,
        permission_id="artifact.binding.read",
        action_id="artifact.binding.read",
        denial_code="permission_not_granted",
    )
    async with audit_factory() as session:
        stored = await AuditService(session).add_authority_event(value)
        await session.commit()

    assert stored.action_id == "artifact.binding.read"
    assert stored.permission_id == "artifact.binding.read"


def _authority_event_matrix() -> list[dict]:
    """Return every closed event with one valid and one fact-invalid shape."""
    project_id = str(new_record_id())
    system_active = {
        "status": "active",
        "role": "access_administrator",
        "scope_type": "system",
        "effective": True,
    }
    project_active = {
        "status": "active",
        "role": "submitter",
        "scope_type": "project",
        "scope_id": project_id,
        "effective": True,
    }

    def row(event_type, entity_type, reason, before, after, invalid_after, **extra):
        event_id = new_record_id()
        return {
            "event_id": event_id,
            "event_type": event_type,
            "entity_type": entity_type,
            "entity_id": str(event_id)
            if entity_type in {"authorization_decision", "authority_invalidation"}
            else str(new_record_id()),
            "actor_ref_kind": ActorReferenceKind.SYSTEM_PRINCIPAL,
            "actor_ref": "workstream:system:bootstrap",
            "request_id": new_record_id(),
            "correlation_id": new_record_id(),
            "reason": reason,
            "before_facts": before,
            "after_facts": after,
            "invalid_patch": {"after_facts": invalid_after},
            **extra,
        }

    rows = [
        row(
            AuthorityEventType.ACTOR_PROFILE_PROVISIONED,
            "actor_profile",
            "automatic_first_access",
            None,
            {
                "status": "active",
                "subject_kind": "human",
                "provisioning_method": "automatic_first_access",
            },
            {
                "status": "active",
                "subject_kind": "service",
                "provisioning_method": "automatic_first_access",
            },
        ),
        row(
            AuthorityEventType.SERVICE_ACTOR_PROVISIONED,
            "actor_profile",
            "manual_service_provisioning",
            None,
            {
                "status": "active",
                "subject_kind": "service",
                "provisioning_method": "manual_service_provisioning",
            },
            {
                "status": "active",
                "subject_kind": "human",
                "provisioning_method": "manual_service_provisioning",
            },
        ),
        row(
            AuthorityEventType.ACTOR_IDENTITY_LINKED,
            "actor_identity_link",
            "identity_lifecycle_change",
            None,
            {"status": "active", "subject_kind": "human"},
            {"status": "revoked", "subject_kind": "human"},
        ),
        row(
            AuthorityEventType.ACTOR_IDENTITY_LINK_REVOKED,
            "actor_identity_link",
            "identity_lifecycle_change",
            {"status": "active"},
            {"status": "revoked"},
            {"status": "active"},
        ),
        row(
            AuthorityEventType.ACTOR_IDENTITY_LINK_REACTIVATED,
            "actor_identity_link",
            "identity_lifecycle_change",
            {"status": "revoked"},
            {"status": "active"},
            {"status": "suspended"},
        ),
        row(
            AuthorityEventType.ACTOR_PROFILE_SUSPENDED,
            "actor_profile",
            "security_response",
            {"status": "active"},
            {"status": "suspended"},
            {"status": "deactivated"},
        ),
        row(
            AuthorityEventType.ACTOR_PROFILE_REACTIVATED,
            "actor_profile",
            "administrative_correction",
            {"status": "suspended"},
            {"status": "active"},
            {"status": "deactivated"},
        ),
        row(
            AuthorityEventType.ACTOR_PROFILE_DEACTIVATED,
            "actor_profile",
            "security_response",
            {"status": "active"},
            {"status": "deactivated"},
            {"status": "suspended"},
        ),
        row(
            AuthorityEventType.INITIAL_ACCESS_ADMIN_BOOTSTRAPPED,
            "admin_role_grant",
            "initial_access_bootstrap",
            None,
            system_active,
            system_active | {"effective": False},
        ),
        row(
            AuthorityEventType.ADMIN_ROLE_GRANT_ISSUED,
            "admin_role_grant",
            "authority_assignment",
            None,
            system_active,
            system_active | {"status": "revoked"},
        ),
        row(
            AuthorityEventType.ADMIN_ROLE_GRANT_REVOKED,
            "admin_role_grant",
            "authority_revocation",
            system_active,
            system_active | {"status": "revoked", "effective": False},
            system_active | {"role": "operator", "status": "revoked", "effective": False},
        ),
        row(
            AuthorityEventType.ADMIN_ROLE_GRANT_ISSUE_DENIED,
            "admin_role_grant",
            "authorization_policy_denial",
            None,
            None,
            {"allowed": False},
            denial_code="admin_role_grant_exists",
        ),
        row(
            AuthorityEventType.LAST_ACCESS_ADMIN_OPERATION_DENIED,
            "admin_role_grant",
            "authorization_policy_denial",
            None,
            None,
            {"allowed": False},
            denial_code="last_access_administrator",
        ),
        row(
            AuthorityEventType.PROJECT_ROLE_QUALIFICATION_CAPTURED,
            "qualification_snapshot",
            "qualification_evidence_captured",
            None,
            {"status": "captured"},
            {"status": "active"},
            project_id=project_id,
        ),
        row(
            AuthorityEventType.PROJECT_ROLE_GRANT_ISSUED,
            "project_role_grant",
            "authority_assignment",
            None,
            project_active,
            {
                "status": "active",
                "role": "submitter",
                "scope_type": "system",
                "effective": True,
            },
            project_id=project_id,
        ),
        row(
            AuthorityEventType.PROJECT_ROLE_GRANT_REVOKED,
            "project_role_grant",
            "authority_revocation",
            project_active,
            project_active | {"status": "revoked", "effective": False},
            project_active | {"role": "reviewer", "status": "revoked", "effective": False},
            project_id=project_id,
        ),
        row(
            AuthorityEventType.SENSITIVE_AUTHORIZATION_ALLOWED,
            "authorization_decision",
            "authorization_evaluation",
            None,
            {"allowed": True},
            {"allowed": False},
            permission_id="actor.profile.read_any",
        ),
        row(
            AuthorityEventType.SENSITIVE_AUTHORIZATION_DENIED,
            "authorization_decision",
            "authorization_evaluation",
            None,
            {"allowed": False},
            {"allowed": True},
            permission_id="actor.profile.read_any",
            denial_code="actor_suspended",
        ),
    ]
    rows[11]["invalid_patch"] = {"denial_code": None}
    rows[12]["invalid_patch"] = {"denial_code": None}
    rows.append(
        row(
            AuthorityEventType.AUTHORITY_INVALIDATION_REQUESTED,
            "authority_invalidation",
            "authority_state_changed",
            {"effective": True},
            {"effective": False},
            {"effective": True},
            invalidation_cause_event_id=rows[0]["event_id"],
            invalidation_target_kind="actor_profile",
            invalidation_target_ref=str(new_record_id()),
        )
    )
    return rows


def _authority_sql_values(candidate: dict) -> dict:
    """Convert one shared matrix row into direct-SQL bind values."""
    value = candidate.copy()
    value.pop("invalid_patch", None)
    optional = (
        "target_actor_ref_kind",
        "target_actor_ref",
        "matched_grant_id",
        "permission_id",
        "project_id",
        "resource_type",
        "resource_id",
        "target_ref_kind",
        "target_ref_id",
        "denial_code",
        "idempotency_reference",
        "invalidation_cause_event_id",
        "invalidation_target_kind",
        "invalidation_target_ref",
    )
    return {
        **{key: value.get(key) for key in optional},
        "id": str(value["event_id"]),
        "entity_type": value["entity_type"],
        "entity_id": value["entity_id"],
        "event_type": value["event_type"].value,
        "actor_ref_kind": value["actor_ref_kind"].value,
        "actor_id": value["actor_ref"],
        "request_id": str(value["request_id"]),
        "correlation_id": str(value["correlation_id"]),
        "reason": value["reason"],
        "invalidation_cause_event_id": str(value["invalidation_cause_event_id"])
        if value.get("invalidation_cause_event_id") is not None
        else None,
        "before_facts": json.dumps(value["before_facts"])
        if value.get("before_facts") is not None
        else None,
        "after_facts": json.dumps(value["after_facts"])
        if value.get("after_facts") is not None
        else None,
    }


def test_authority_input_rejects_unbounded_or_inconsistent_evidence() -> None:
    secret = "secret-bearer-value"

    class HostileMapping(Mapping):
        def __getitem__(self, key):
            raise KeyError(key)

        def __iter__(self):
            raise RuntimeError(secret)

        def __len__(self):
            return 1

    payload = _authority_input(AuthorityEventType.SENSITIVE_AUTHORIZATION_ALLOWED).model_dump(
        mode="json"
    ) | {"raw_token": secret}
    constructors = (
        lambda value: AuthorityAuditEventInput(**value),
        AuthorityAuditEventInput.model_validate,
    )
    mappings = (payload, UserDict(payload), MappingProxyType(payload))
    for constructor in constructors:
        for mapping in mappings:
            with pytest.raises(TypeError, match="invalid authority audit input") as caught:
                constructor(mapping)
            assert_secret_not_retained(caught.value, secret)
    with pytest.raises(TypeError, match="invalid authority audit input") as caught:
        AuthorityAuditEventInput.model_validate_json(json.dumps(payload))
    assert_secret_not_retained(caught.value, secret)
    with pytest.raises(TypeError, match="invalid authority audit input") as caught:
        AuthorityAuditEventInput.model_validate(HostileMapping())
    assert_secret_not_retained(caught.value, secret)

    safe = _authority_input(AuthorityEventType.SENSITIVE_AUTHORIZATION_ALLOWED).model_dump(
        mode="json"
    )
    safe_python = _authority_input(AuthorityEventType.SENSITIVE_AUTHORIZATION_ALLOWED).model_dump()

    class ChangingMapping(Mapping):
        def __init__(self):
            self.iterations = 0

        def __getitem__(self, key):
            return safe_python[key] if key in safe_python else secret

        def __iter__(self):
            self.iterations += 1
            keys = safe_python if self.iterations == 1 else safe_python | {"raw_token": secret}
            return iter(keys)

        def __len__(self):
            return len(safe_python)

    class HostileBytearray(bytearray):
        def decode(self, *args, **kwargs):
            raise RuntimeError(secret)

    class LyingBytearray(bytearray):
        def decode(self, *args, **kwargs):
            return json.dumps(safe)

    class ChangingFacts(Mapping):
        def __init__(self):
            self.iterations = 0

        def __getitem__(self, key):
            return True if key == "allowed" else secret

        def __iter__(self):
            self.iterations += 1
            return iter(("allowed",) if self.iterations == 1 else ("raw_token",))

        def __len__(self):
            return 1

        def __repr__(self):
            return f"<{secret}>"

    changing = ChangingMapping()
    assert AuthorityAuditEventInput.model_validate(changing).event_type == safe_python["event_type"]
    assert changing.iterations == 1
    changing_facts = ChangingFacts()
    with warnings.catch_warnings(record=True) as caught_warnings:
        normalized = AuthorityAuditEventInput.model_validate(
            safe_python | {"after_facts": changing_facts}
        )
    assert normalized.after_facts == {"allowed": True}
    assert changing_facts.iterations == 1
    assert caught_warnings == []
    assert (
        AuthorityAuditEventInput.model_validate_json(json.dumps(safe)).model_dump(mode="json")
        == safe
    )
    duplicate = json.dumps(safe).replace(
        '"allowed": true',
        '"allowed": false, "allowed": true, "raw_token": "secret-bearer-value"',
    )
    for raw in (
        "{secret-bearer-value",
        '"secret-bearer-value"',
        '["secret-bearer-value"]',
        "0",
        "true",
        "false",
        "null",
        duplicate,
    ):
        for document in (raw, raw.encode(), bytearray(raw.encode())):
            with pytest.raises(TypeError, match="invalid authority audit input") as caught:
                AuthorityAuditEventInput.model_validate_json(document)
            assert_secret_not_retained(caught.value, secret)
    for document in (HostileBytearray(b"{}"), LyingBytearray(duplicate.encode())):
        with pytest.raises(TypeError, match="invalid authority audit input") as caught:
            AuthorityAuditEventInput.model_validate_json(document)
        assert_secret_not_retained(caught.value, secret)

    for patch, forbidden in (
        (
            {
                "actor_ref_kind": ActorReferenceKind.LEGACY_ACTOR,
                "actor_ref": "provider@example.com",
            },
            "provider@example.com",
        ),
        ({"after_facts": {"allowed": "secret-bearer-value"}}, secret),
        ({"after_facts": {"allowed": {"secret": secret}}}, secret),
        (
            {"after_facts": {"decision_code": "https://issuer.example/private"}},
            "https://issuer.example/private",
        ),
        ({"reason": "secret-bearer-value"}, secret),
        ({"entity_type": "secret-bearer-value"}, secret),
        ({"permission_id": [secret]}, secret),
        ({"action_id": [secret]}, secret),
    ):
        candidate = safe | patch
        for constructor in constructors:
            with pytest.raises(TypeError, match="invalid authority audit input") as caught:
                constructor(candidate)
            assert_secret_not_retained(caught.value, forbidden)
        with pytest.raises(TypeError, match="invalid authority audit input") as caught:
            AuthorityAuditEventInput.model_validate_json(json.dumps(candidate))
        assert_secret_not_retained(caught.value, forbidden)
    with pytest.raises(ValidationError, match="resource ID requires"):
        _authority_input(
            AuthorityEventType.SENSITIVE_AUTHORIZATION_ALLOWED,
            resource_id=str(new_record_id()),
        )
    with pytest.raises(ValidationError, match="invalid denied authorization"):
        _authority_input(
            AuthorityEventType.SENSITIVE_AUTHORIZATION_DENIED,
            denial_code="actor_suspended",
            idempotency_reference=new_record_id(),
        )
    with pytest.raises(ValidationError, match="invalidation evidence"):
        _authority_input(AuthorityEventType.AUTHORITY_INVALIDATION_REQUESTED)
    target_id = str(new_record_id())
    issued = _authority_input(
        AuthorityEventType.AUTHORITY_INVALIDATION_REQUESTED,
        permission_id="admin_role.grant",
        resource_type="actor_profile",
        resource_id=target_id,
        invalidation_cause_event_id=new_record_id(),
        invalidation_target_kind="actor_profile",
        invalidation_target_ref=target_id,
        before_facts={"effective": False},
        after_facts={"effective": True},
    )
    assert issued.before_facts == {"effective": False}
    with pytest.raises(ValidationError, match="invalidation direction"):
        _authority_input(
            AuthorityEventType.AUTHORITY_INVALIDATION_REQUESTED,
            permission_id="admin_role.grant",
            resource_type="actor_profile",
            resource_id=target_id,
            invalidation_cause_event_id=new_record_id(),
            invalidation_target_kind="actor_profile",
            invalidation_target_ref=target_id,
        )
    event_id = new_record_id()
    with pytest.raises(ValidationError, match="own event"):
        _authority_input(
            AuthorityEventType.AUTHORITY_INVALIDATION_REQUESTED,
            event_id=event_id,
            permission_id=None,
            invalidation_cause_event_id=event_id,
            invalidation_target_kind="actor_profile",
            invalidation_target_ref=str(new_record_id()),
        )


def test_authority_input_enforces_grant_scope_matrix() -> None:
    """Grant evidence cannot contradict role, project, or replacement scope."""
    source = _authority_input(AuthorityEventType.SENSITIVE_AUTHORIZATION_ALLOWED).model_dump()
    event_id = new_record_id()
    project_id = str(new_record_id())
    source.update(
        event_id=event_id,
        event_type=AuthorityEventType.ADMIN_ROLE_GRANT_ISSUED,
        entity_type="admin_role_grant",
        entity_id=str(new_record_id()),
        permission_id=None,
        reason="authority_assignment",
        project_id=project_id,
        after_facts={
            "status": "active",
            "role": "project_manager",
            "scope_type": "project",
            "scope_id": project_id,
            "effective": True,
        },
    )
    assert AuthorityAuditEventInput.model_validate(source).project_id == project_id

    for patch in (
        {"after_facts": source["after_facts"] | {"role": "access_administrator"}},
        {"after_facts": source["after_facts"] | {"scope_id": str(new_record_id())}},
        {"project_id": None},
    ):
        with pytest.raises(ValidationError, match="facts|scope"):
            AuthorityAuditEventInput.model_validate(source | patch)

    replacement = source | {
        "event_type": "ProjectRoleGrantReplaced",
        "entity_type": "project_role_grant",
        "reason": "authority_replacement",
        "before_facts": {
            "status": "active",
            "role": "submitter",
            "scope_type": "project",
            "scope_id": project_id,
            "effective": True,
        },
        "after_facts": {
            "status": "active",
            "role": "reviewer",
            "scope_type": "project",
            "scope_id": str(new_record_id()),
            "effective": True,
        },
    }
    with pytest.raises(TypeError, match="invalid authority audit input"):
        AuthorityAuditEventInput.model_validate(replacement)
    with pytest.raises(ValidationError, match="project resource"):
        AuthorityAuditEventInput.model_validate(
            source
            | {
                "resource_type": "project",
                "resource_id": str(new_record_id()),
            }
        )


async def test_authority_event_matrix_preserves_shapes_and_requires_idempotency_links(
    audit_factory,
) -> None:
    """Preserve 05A shapes while 05B-linked mutations fail closed without a claim."""
    insert = text(
        "insert into audit_events "
        "(id, entity_type, entity_id, event_type, actor_id, actor_roles, claim_snapshot, "
        "auth_source, is_dev_auth, event_payload, event_domain, event_version, actor_ref_kind, "
        "request_id, correlation_id, target_actor_ref_kind, target_actor_ref, matched_grant_id, "
        "permission_id, project_id, resource_type, resource_id, target_ref_kind, target_ref_id, "
        "reason, denial_code, idempotency_reference, invalidation_cause_event_id, "
        "invalidation_target_kind, invalidation_target_ref, before_facts, after_facts) values "
        "(:id, :entity_type, :entity_id, :event_type, :actor_id, '[]', '{}', "
        "'local_authority', false, '{}', 'authority', 1, :actor_ref_kind, :request_id, "
        ":correlation_id, :target_actor_ref_kind, :target_actor_ref, :matched_grant_id, "
        ":permission_id, :project_id, :resource_type, :resource_id, :target_ref_kind, "
        ":target_ref_id, :reason, :denial_code, :idempotency_reference, "
        ":invalidation_cause_event_id, :invalidation_target_kind, :invalidation_target_ref, "
        "cast(:before_facts as json), cast(:after_facts as json))"
    )
    cases = _authority_event_matrix()
    assert {case["event_type"] for case in cases} == set(AuthorityEventType)
    linked = {
        AuthorityEventType.SERVICE_ACTOR_PROVISIONED,
        AuthorityEventType.ADMIN_ROLE_GRANT_ISSUED,
        AuthorityEventType.ADMIN_ROLE_GRANT_REVOKED,
        AuthorityEventType.PROJECT_ROLE_QUALIFICATION_CAPTURED,
        AuthorityEventType.PROJECT_ROLE_GRANT_ISSUED,
        AuthorityEventType.PROJECT_ROLE_GRANT_REVOKED,
        AuthorityEventType.ACTOR_PROFILE_SUSPENDED,
        AuthorityEventType.ACTOR_PROFILE_REACTIVATED,
        AuthorityEventType.ACTOR_PROFILE_DEACTIVATED,
        AuthorityEventType.ACTOR_IDENTITY_LINK_REVOKED,
        AuthorityEventType.ACTOR_IDENTITY_LINK_REACTIVATED,
        AuthorityEventType.AUTHORITY_INVALIDATION_REQUESTED,
    }

    async with audit_factory() as session:
        for case in cases:
            candidate = {key: value for key, value in case.items() if key != "invalid_patch"}
            assert (
                AuthorityAuditEventInput.model_validate(candidate).event_type == case["event_type"]
            )
            if case["event_type"] in linked:
                with pytest.raises(IntegrityError, match="idempotency reference"):
                    await session.execute(insert, _authority_sql_values(candidate))
                await session.rollback()
            else:
                await session.execute(insert, _authority_sql_values(candidate))
                await session.commit()

        for case in cases:
            event_id = new_record_id()
            candidate = {
                **{key: value for key, value in case.items() if key != "invalid_patch"},
                **case["invalid_patch"],
                "event_id": event_id,
            }
            if candidate["entity_type"] in {"authorization_decision", "authority_invalidation"}:
                candidate["entity_id"] = str(event_id)
            with pytest.raises(ValidationError):
                AuthorityAuditEventInput.model_validate(candidate)
            with pytest.raises(IntegrityError):
                await session.execute(insert, _authority_sql_values(candidate))
            await session.rollback()


async def test_authority_service_readmits_mutated_inputs_without_retention(audit_factory) -> None:
    """The service never forwards post-validation mutations to SQLAlchemy."""
    secret = "secret-bearer-value"

    class HostileFacts(Mapping):
        def __getitem__(self, key):
            raise KeyError(key)

        def __iter__(self):
            raise RuntimeError(secret)

        def __len__(self):
            return 1

        def __repr__(self):
            return f"<{secret}>"

    class ChangingFacts(Mapping):
        def __init__(self):
            self.iterations = 0

        def __getitem__(self, key):
            return True if key == "allowed" else secret

        def __iter__(self):
            self.iterations += 1
            return iter(("allowed",) if self.iterations == 1 else ("raw_token",))

        def __len__(self):
            return 1

        def __repr__(self):
            return f"<{secret}>"

    values = [
        _authority_input(AuthorityEventType.SENSITIVE_AUTHORIZATION_ALLOWED),
        _authority_input(AuthorityEventType.SENSITIVE_AUTHORIZATION_ALLOWED),
        _authority_input(AuthorityEventType.SENSITIVE_AUTHORIZATION_ALLOWED),
    ]
    values[0].actor_ref = secret
    values[1].after_facts["allowed"] = secret
    values[2].after_facts = cast(dict[str, str | bool], HostileFacts())
    valid_hostile_repr = _authority_input(AuthorityEventType.SENSITIVE_AUTHORIZATION_ALLOWED)
    changing_facts = ChangingFacts()
    valid_hostile_repr.after_facts = cast(dict[str, str | bool], changing_facts)

    async with audit_factory() as session:
        for value in values:
            with warnings.catch_warnings(record=True) as caught_warnings:
                with pytest.raises(TypeError, match="invalid authority audit input") as caught:
                    await AuditService(session).add_authority_event(value)
            assert_secret_not_retained(caught.value, secret)
            assert caught_warnings == []
            assert await session.get(AuditEvent, str(value.event_id)) is None
        with warnings.catch_warnings(record=True) as caught_warnings:
            stored = await AuditService(session).add_authority_event(valid_hostile_repr)
        assert stored.after_facts == {"allowed": True}
        assert changing_facts.iterations == 1
        assert caught_warnings == []


async def test_authority_writer_persists_typed_privacy_neutral_events(audit_factory) -> None:
    future_idempotency = new_record_id()
    project_id = str(new_record_id())
    allowed = _authority_input(
        AuthorityEventType.SENSITIVE_AUTHORIZATION_ALLOWED,
        project_id=project_id,
        resource_type="project",
        resource_id=project_id,
    )
    denied = _authority_input(
        AuthorityEventType.SENSITIVE_AUTHORIZATION_DENIED,
        denial_code="permission_not_granted",
    )
    invalidation = _authority_input(
        AuthorityEventType.AUTHORITY_INVALIDATION_REQUESTED,
        permission_id=None,
        invalidation_cause_event_id=allowed.event_id,
        invalidation_target_kind="actor_profile",
        invalidation_target_ref=str(new_record_id()),
        idempotency_reference=future_idempotency,
    )

    async with audit_factory() as session:
        service = AuditService(session)
        stored = [await service.add_authority_event(value) for value in (allowed, denied)]
        await session.commit()
        stored_values = [
            {
                "event_type": event.event_type,
                "occurred_at": event.occurred_at,
                "event_domain": event.event_domain,
                "event_version": event.event_version,
                "external_subject": event.external_subject,
                "external_issuer": event.external_issuer,
                "actor_roles": event.actor_roles,
                "claim_snapshot": event.claim_snapshot,
                "event_payload": event.event_payload,
                "auth_source": event.auth_source,
                "is_dev_auth": event.is_dev_auth,
                "idempotency_reference": event.idempotency_reference,
            }
            for event in stored
        ]
        with pytest.raises(IntegrityError, match="idempotency reference"):
            await service.add_authority_event(invalidation)
        await session.rollback()

    assert [event["event_type"] for event in stored_values] == [
        "SensitiveAuthorizationAllowed",
        "SensitiveAuthorizationDenied",
    ]
    assert all(event["occurred_at"] is not None for event in stored_values)
    for event in stored_values:
        assert event["event_domain"] == "authority"
        assert event["event_version"] == 1
        assert event["external_subject"] is None
        assert event["external_issuer"] is None
        assert event["actor_roles"] == []
        assert event["claim_snapshot"] == {}
        assert event["event_payload"] == {}
        assert event["auth_source"] == "local_authority"
        assert event["is_dev_auth"] is False
    assert stored_values[0]["idempotency_reference"] is None
    assert future_idempotency is not None


async def test_legacy_writer_and_reader_remain_compatible(audit_factory) -> None:
    event = AuditEvent(
        id=str(new_record_id()),
        entity_type="task",
        entity_id=str(new_record_id()),
        event_type="task_created",
        from_status=None,
        to_status="draft",
        actor_id="legacy-actor",
        external_subject="opaque-subject",
        external_issuer="https://issuer.example.test",
        actor_roles=["project_manager"],
        claim_snapshot={"bounded": True},
        auth_source="verified_token",
        is_dev_auth=False,
        event_payload={"source_type": "manual"},
    )
    async with audit_factory() as session:
        repository = AuditRepository(session)
        stored = await repository.add_audit_event(event)
        await session.commit()
        listed = await repository.list_audit_events("task", event.entity_id)

    assert listed == [stored]
    assert stored.event_domain == "legacy_lifecycle"
    assert stored.event_version is None
    assert stored.occurred_at is None
    assert stored.event_payload == {"source_type": "manual"}


async def test_authority_event_rollback_leaves_no_row(audit_factory) -> None:
    value = _authority_input(AuthorityEventType.SENSITIVE_AUTHORIZATION_ALLOWED)
    async with audit_factory() as session:
        await AuditService(session).add_authority_event(value)
        await session.rollback()
    async with audit_factory() as session:
        assert await session.get(AuditEvent, str(value.event_id)) is None


async def test_authority_invalidation_requires_an_existing_authority_cause(audit_factory) -> None:
    legacy_id = str(new_record_id())
    invalidation = _authority_input(
        AuthorityEventType.AUTHORITY_INVALIDATION_REQUESTED,
        permission_id=None,
        invalidation_cause_event_id=new_record_id(),
        invalidation_target_kind="actor_profile",
        invalidation_target_ref=str(new_record_id()),
    )
    async with audit_factory() as session:
        with pytest.raises(ValueError, match="existing authority event"):
            await AuditService(session).add_authority_event(invalidation)
        await AuditRepository(session).add_audit_event(
            AuditEvent(
                id=legacy_id,
                entity_type="task",
                entity_id=str(new_record_id()),
                event_type="task_created",
                actor_id="legacy",
                external_subject="opaque",
                external_issuer="https://issuer.test",
                actor_roles=[],
                claim_snapshot={},
                auth_source="verified_token",
                is_dev_auth=False,
                event_payload={},
            )
        )
        invalidation.invalidation_cause_event_id = UUID(legacy_id)
        with pytest.raises(ValueError, match="existing authority event"):
            await AuditService(session).add_authority_event(invalidation)
        assert await session.get(AuditEvent, str(invalidation.event_id)) is None


async def test_legacy_repository_rejects_unvalidated_authority_rows(audit_factory) -> None:
    raw = AuditEvent(
        id=str(new_record_id()),
        entity_type="actor",
        entity_id=str(new_record_id()),
        event_type="SensitiveAuthorizationAllowed",
        actor_id="provider@example.com",
        actor_roles=[],
        claim_snapshot={},
        auth_source="local_authority",
        is_dev_auth=False,
        event_payload={},
        event_domain="authority",
    )
    async with audit_factory() as session:
        with pytest.raises(ValueError, match="typed audit service"):
            await AuditRepository(session).add_audit_event(raw)
        assert raw not in session


async def test_database_rejects_malformed_and_mutated_audit_rows(audit_factory) -> None:
    value = _authority_input(AuthorityEventType.SENSITIVE_AUTHORIZATION_ALLOWED)
    legacy_id = str(new_record_id())
    async with audit_factory() as session:
        await AuditService(session).add_authority_event(value)
        await AuditRepository(session).add_audit_event(
            AuditEvent(
                id=legacy_id,
                entity_type="task",
                entity_id=str(new_record_id()),
                event_type="task_created",
                actor_id="legacy-actor",
                external_subject="opaque-subject",
                external_issuer="https://issuer.example.test",
                actor_roles=[],
                claim_snapshot={},
                auth_source="verified_token",
                is_dev_auth=False,
                event_payload={},
            )
        )
        await session.commit()

    async with audit_factory() as session:
        for event_id in (str(value.event_id), legacy_id):
            with pytest.raises(DBAPIError, match="append-only"):
                await session.execute(
                    text("update audit_events set reason = 'changed' where id = :id"),
                    {"id": event_id},
                )
            await session.rollback()
            with pytest.raises(DBAPIError, match="append-only"):
                await session.execute(
                    text("delete from audit_events where id = :id"),
                    {"id": event_id},
                )

            await session.rollback()
        with pytest.raises(DBAPIError, match="append-only"):
            await session.execute(text("truncate table audit_events cascade"))
        await session.rollback()
        rows = (
            await session.execute(
                text(
                    "select id, reason, event_domain from audit_events "
                    "where id in (:authority_id, :legacy_id) order by id"
                ),
                {"authority_id": str(value.event_id), "legacy_id": legacy_id},
            )
        ).all()
        observed_rows = {row.id: [row.reason, row.event_domain] for row in rows}
        assert observed_rows[value.event_id] == [
            "authorization_evaluation",
            "authority",
        ]
        assert observed_rows[UUID(legacy_id)] == [None, "legacy_lifecycle"]
        assert len(observed_rows) == 2

        with pytest.raises(IntegrityError):
            await session.execute(
                text(
                    "insert into audit_events "
                    "(id, entity_type, entity_id, event_type, actor_id, actor_roles, "
                    "claim_snapshot, auth_source, is_dev_auth, event_payload, event_domain) "
                    "values (:id, 'actor', :entity_id, 'SensitiveAuthorizationAllowed', "
                    "'legacy', '[]', '{}', 'local_authority', false, '{}', 'authority')"
                ),
                {"id": str(new_record_id()), "entity_id": str(new_record_id())},
            )
        await session.rollback()
        insert = text(
            "insert into audit_events "
            "(id, entity_type, entity_id, event_type, actor_id, actor_roles, claim_snapshot, "
            "auth_source, is_dev_auth, event_payload, event_domain, event_version, actor_ref_kind, "
            "request_id, correlation_id, permission_id, reason, after_facts) values "
            "(:id, :entity_type, :id, 'SensitiveAuthorizationAllowed', :actor_id, '[]', '{}', "
            "'local_authority', false, '{}', 'authority', 1, :actor_kind, :request_id, "
            ":correlation_id, :permission_id, :reason, cast(:facts as json))"
        )
        for patch in (
            {"actor_kind": "legacy_actor", "actor_id": "provider@example.com"},
            {"facts": '{"decision_code":"https://issuer.test"}'},
            {"facts": '{"allowed":"secret-bearer-value"}'},
            {"facts": '{"allowed":false,"allowed":true}'},
            {"entity_type": "provider@example.com"},
            {"id": "secret-bearer-value"},
            {"permission_id": "secret-bearer-value"},
            {"reason": "secret-bearer-value"},
        ):
            with pytest.raises(DBAPIError if "id" in patch else IntegrityError,
                               match="invalid UUID" if "id" in patch else None):
                values = {
                    "id": str(new_record_id()),
                    "actor_id": "workstream:system:bootstrap",
                    "actor_kind": "system_principal",
                    "request_id": str(new_record_id()),
                    "correlation_id": str(new_record_id()),
                    "entity_type": "authorization_decision",
                    "permission_id": "actor.profile.read_any",
                    "reason": "authorization_evaluation",
                    "facts": '{"allowed":true}',
                }
                values.update(patch)
                await session.execute(
                    insert,
                    values,
                )
            await session.rollback()
        grant_insert = text(
            "insert into audit_events "
            "(id, entity_type, entity_id, event_type, actor_id, actor_roles, claim_snapshot, "
            "auth_source, is_dev_auth, event_payload, event_domain, event_version, actor_ref_kind, "
            "request_id, correlation_id, project_id, resource_type, resource_id, reason, "
            "after_facts) values "
            "(:id, 'admin_role_grant', :entity_id, 'AdminRoleGrantIssued', "
            "'workstream:system:bootstrap', '[]', '{}', 'local_authority', false, '{}', "
            "'authority', 1, 'system_principal', :request_id, :correlation_id, :project_id, "
            ":resource_type, :resource_id, 'authority_assignment', cast(:facts as json))"
        )
        project_id = str(new_record_id())

        def grant_values(facts: str, *, scope_project_id: str | None = project_id) -> dict:
            return {
                "id": str(new_record_id()),
                "entity_id": str(new_record_id()),
                "request_id": str(new_record_id()),
                "correlation_id": str(new_record_id()),
                "project_id": scope_project_id,
                "resource_type": "project" if scope_project_id is not None else None,
                "resource_id": scope_project_id,
                "facts": facts,
            }

        valid_facts = json.dumps(
            {
                "status": "active",
                "role": "project_manager",
                "scope_type": "project",
                "scope_id": project_id,
                "effective": True,
            }
        )
        with pytest.raises(IntegrityError, match="idempotency reference"):
            await session.execute(grant_insert, grant_values(valid_facts))
        await session.rollback()
        system_facts = json.dumps(
            {
                "status": "active",
                "role": "access_administrator",
                "scope_type": "system",
                "effective": True,
            }
        )
        with pytest.raises(IntegrityError, match="idempotency reference"):
            await session.execute(grant_insert, grant_values(system_facts, scope_project_id=None))
        await session.rollback()
        for values in (
            grant_values(valid_facts.replace(project_id, str(new_record_id()))),
            grant_values(valid_facts) | {"resource_id": str(new_record_id())},
            grant_values(valid_facts.replace("project_manager", "access_administrator")),
            grant_values(
                json.dumps(
                    {
                        "status": "active",
                        "role": "project_manager",
                        "scope_type": "system",
                        "effective": True,
                    }
                )
            ),
        ):
            with pytest.raises(IntegrityError):
                await session.execute(grant_insert, values)
            await session.rollback()
        invalidation_insert = text(
            "insert into audit_events (id, entity_type, entity_id, event_type, actor_id, "
            "actor_roles, claim_snapshot, auth_source, is_dev_auth, event_payload, event_domain, "
            "event_version, actor_ref_kind, request_id, correlation_id, invalidation_cause_event_id, "
            "invalidation_target_kind, invalidation_target_ref, reason, before_facts, after_facts) "
            "values (:id, 'authority_invalidation', :id, "
            "'AuthorityInvalidationRequested', 'workstream:system:bootstrap', '[]', '{}', "
            "'local_authority', false, '{}', 'authority', 1, 'system_principal', :request_id, "
            ":correlation_id, :cause_id, 'actor_profile', :target_ref, "
            "'authority_state_changed', '{\"effective\": true}', '{\"effective\": false}')"
        )
        for cause_id in (str(new_record_id()), legacy_id):
            with pytest.raises(IntegrityError):
                await session.execute(
                    invalidation_insert,
                    {
                        "id": str(new_record_id()),
                        "request_id": str(new_record_id()),
                        "correlation_id": str(new_record_id()),
                        "cause_id": cause_id,
                        "target_ref": str(new_record_id()),
                    },
                )
            await session.rollback()
        self_id = str(new_record_id())
        with pytest.raises(IntegrityError):
            await session.execute(
                invalidation_insert,
                {
                    "id": self_id,
                    "request_id": str(new_record_id()),
                    "correlation_id": str(new_record_id()),
                    "cause_id": self_id,
                    "target_ref": str(new_record_id()),
                },
            )
        await session.rollback()


def _lifecycle_input(**overrides) -> LifecycleAuditEventInput:
    entity_id = new_record_id()
    values = {
        "event_id": new_record_id(),
        "entity_type": LifecycleAuditEntityType.REVIEW,
        "entity_id": entity_id,
        "event_type": LifecycleAuditEventType.REVIEW_ACCEPTED,
        "actor_id": new_record_id(),
        "reason": LifecycleAuditReason.FACT_RECORDED,
        "references": {
            LifecycleAuditReferenceKind.PROJECT: new_record_id(),
            LifecycleAuditReferenceKind.REVIEW: entity_id,
            LifecycleAuditReferenceKind.FINAL_ACCEPTANCE: new_record_id(),
        },
    }
    values.update(overrides)
    return LifecycleAuditEventInput(**values)


async def test_revision_exhaustion_adapter_stages_authorization_digest(monkeypatch) -> None:
    ids = {key: new_record_id() for key in (
        "event", "project", "task", "assignment", "submission", "routing_manifest",
        "exhaustion_receipt", "actor", "outbox_event", "decision", "identity_link",
    )}
    digest = "sha256:" + "a" * 64
    staged: list[AuditEvent] = []

    async def stage(_repository: AuditRepository, event: AuditEvent) -> AuditEvent:
        staged.append(event)
        return event

    monkeypatch.setattr(AuditRepository, "_add_validated_lifecycle_event", stage)
    await task_transition_audit(cast(AsyncSession, object())).record_revision_exhaustion(
        TaskRevisionExhaustionAuditFacts(
            event_id=ids["event"],
            project_id=ids["project"],
            task_id=ids["task"],
            assignment_id=ids["assignment"],
            submission_id=ids["submission"],
            routing_manifest_id=ids["routing_manifest"],
            exhaustion_receipt_id=ids["exhaustion_receipt"],
            actor_profile_id=ids["actor"],
            outbox_event_id=ids["outbox_event"],
            authority=TaskAuthorityDecision(
                decision_id=ids["decision"],
                identity_link_id=ids["identity_link"],
                resource_context_digest=digest,
                resource_context_json="{}",
            ),
        )
    )

    assert len(staged) == 1
    assert staged[0].event_payload == {
        "references": {
            "project_id": str(ids["project"]),
            "task_id": str(ids["task"]),
            "assignment_id": str(ids["assignment"]),
            "submission_id": str(ids["submission"]),
            "routing_manifest_id": str(ids["routing_manifest"]),
            "revision_exhaustion_id": str(ids["exhaustion_receipt"]),
            "authorization_decision_id": str(ids["decision"]),
            "outbox_event_id": str(ids["outbox_event"]),
        },
        "authorization_resource_digest": digest,
    }




def test_lifecycle_input_covers_every_canonical_event_entity_pair() -> None:
    event_groups = {
        LifecycleAuditEntityType.CHECKER_RUN: {LifecycleAuditEventType.CHECKER_RETRY_REQUESTED},
        LifecycleAuditEntityType.TASK: {
            LifecycleAuditEventType.TASK_CREATED,
            LifecycleAuditEventType.TASK_DRAFT_EDITED,
            LifecycleAuditEventType.TASK_PUBLISHED,
            LifecycleAuditEventType.TASK_SCREENED,
            LifecycleAuditEventType.TASK_RELEASED,
            LifecycleAuditEventType.TASK_CLAIMED,
            LifecycleAuditEventType.TASK_SKIPPED,
            LifecycleAuditEventType.TASK_ASSIGNMENT_AUTHORITY_REVOKED,
            LifecycleAuditEventType.TASK_POST_SUBMIT_ROUTED,
            LifecycleAuditEventType.TASK_REVISION_CONTEXT_REPAIRED,
            LifecycleAuditEventType.TASK_REVISION_EXPIRED,
            LifecycleAuditEventType.TASK_REVISION_EXHAUSTED,
        },
        LifecycleAuditEntityType.REVIEW_QUEUE_ENTRY: {
            LifecycleAuditEventType.REVIEW_QUEUE_ENTRY_CREATED,
            LifecycleAuditEventType.REVIEW_ROUTED_TO_PREFERRED_REVIEWER,
            LifecycleAuditEventType.REVIEWER_PREFERENCE_EXPIRED,
            LifecycleAuditEventType.REVIEWER_PREFERENCE_INVALIDATED,
            LifecycleAuditEventType.REVIEWER_DECLINED_PREFERENCE,
            LifecycleAuditEventType.REVIEW_QUEUE_ENTRY_OPENED,
            LifecycleAuditEventType.REVIEW_QUEUE_ENTRY_CLOSED,
        },
        LifecycleAuditEntityType.REVIEW_LEASE: {
            LifecycleAuditEventType.REVIEWER_CLAIMED_TASK,
            LifecycleAuditEventType.REVIEWER_RELEASED_TASK,
            LifecycleAuditEventType.REVIEWER_LEASE_EXPIRED,
            LifecycleAuditEventType.REVIEWER_LEASE_REVOKED,
            LifecycleAuditEventType.REVIEWER_LEASE_CONSUMED,
            LifecycleAuditEventType.REVIEWER_LEASE_FORCE_RELEASED,
        },
        LifecycleAuditEntityType.REVIEW: {
            LifecycleAuditEventType.REVIEW_RECORDED,
            LifecycleAuditEventType.REVIEW_ACCEPTED,
            LifecycleAuditEventType.REVIEW_NEEDS_REVISION,
            LifecycleAuditEventType.REVIEW_REJECTED,
            LifecycleAuditEventType.REVIEW_EVIDENCE_ACCESSED,
            LifecycleAuditEventType.REVIEW_EVIDENCE_UNAVAILABLE,
            LifecycleAuditEventType.REVIEW_EVIDENCE_INTEGRITY_MISMATCH,
            LifecycleAuditEventType.REVIEW_SNAPSHOT_PROJECTION_REQUESTED,
        },
        LifecycleAuditEntityType.REVIEW_FINDING: {
            LifecycleAuditEventType.REVIEW_FINDING_CREATED,
            LifecycleAuditEventType.REVIEW_FINDING_EVIDENCE_BOUND,
        },
        LifecycleAuditEntityType.FINDING_RESOLUTION: {
            LifecycleAuditEventType.FINDING_RESOLUTION_RECORDED,
        },
        LifecycleAuditEntityType.SUBMISSION_FINDING_RESPONSE: {
            LifecycleAuditEventType.SUBMISSION_FINDING_RESPONSE_CREATED,
            LifecycleAuditEventType.SUBMISSION_FINDING_RESPONSE_EVIDENCE_BOUND,
        },
        LifecycleAuditEntityType.CONTRIBUTION: {
            LifecycleAuditEventType.REVIEWER_CONTRIBUTION_RECORDED,
            LifecycleAuditEventType.SUBMITTER_CONTRIBUTION_RECORDED,
        },
        LifecycleAuditEntityType.COMPENSATION_AWARD: {
            LifecycleAuditEventType.COMPENSATION_AWARD_CREATED,
        },
    }
    assert set().union(*event_groups.values()) == set(LifecycleAuditEventType) - {
        LifecycleAuditEventType.TASK_STARTED, LifecycleAuditEventType.TASK_START_OVERRIDDEN,
    }
    entity_references = {
        LifecycleAuditEntityType.CHECKER_RUN: LifecycleAuditReferenceKind.CHECKER_RUN,
        LifecycleAuditEntityType.TASK: LifecycleAuditReferenceKind.TASK,
        LifecycleAuditEntityType.REVIEW_QUEUE_ENTRY: LifecycleAuditReferenceKind.REVIEW_QUEUE_ENTRY,
        LifecycleAuditEntityType.REVIEW_LEASE: LifecycleAuditReferenceKind.REVIEW_LEASE,
        LifecycleAuditEntityType.REVIEW: LifecycleAuditReferenceKind.REVIEW,
        LifecycleAuditEntityType.REVIEW_FINDING: LifecycleAuditReferenceKind.REVIEW_FINDING,
        LifecycleAuditEntityType.FINDING_RESOLUTION: LifecycleAuditReferenceKind.FINDING_RESOLUTION,
        LifecycleAuditEntityType.SUBMISSION_FINDING_RESPONSE: LifecycleAuditReferenceKind.SUBMISSION_FINDING_RESPONSE,
        LifecycleAuditEntityType.CONTRIBUTION: LifecycleAuditReferenceKind.CONTRIBUTION_RECORD,
        LifecycleAuditEntityType.COMPENSATION_AWARD: LifecycleAuditReferenceKind.COMPENSATION_AWARD,
    }
    for entity_type, event_types in event_groups.items():
        for event_type in event_types:
            if event_type in {
                LifecycleAuditEventType.TASK_CREATED,
                LifecycleAuditEventType.TASK_DRAFT_EDITED,
                LifecycleAuditEventType.TASK_PUBLISHED,
                LifecycleAuditEventType.TASK_SCREENED,
                LifecycleAuditEventType.TASK_RELEASED,
            }:
                from tests.authorization.task_authority.test_management_contracts import manager_event
                value = LifecycleAuditEventInput(**manager_event(event_type))
                assert value.event_type is event_type and value.entity_type is entity_type
                continue
            entity_id = new_record_id()
            references = {
                LifecycleAuditReferenceKind.PROJECT: new_record_id(),
                entity_references[entity_type]: entity_id,
            }
            if event_type is LifecycleAuditEventType.REVIEW_ACCEPTED:
                references[LifecycleAuditReferenceKind.FINAL_ACCEPTANCE] = new_record_id()
            elif event_type is LifecycleAuditEventType.REVIEWER_CONTRIBUTION_RECORDED:
                references.update(
                    {
                        LifecycleAuditReferenceKind.TASK: new_record_id(),
                        LifecycleAuditReferenceKind.SUBMISSION: new_record_id(),
                        LifecycleAuditReferenceKind.REVIEW: new_record_id(),
                        LifecycleAuditReferenceKind.REVIEW_LEASE: new_record_id(),
                    }
                )
            elif event_type is LifecycleAuditEventType.SUBMITTER_CONTRIBUTION_RECORDED:
                references.update(
                    {
                        LifecycleAuditReferenceKind.TASK: new_record_id(),
                        LifecycleAuditReferenceKind.ASSIGNMENT: new_record_id(),
                        LifecycleAuditReferenceKind.SUBMISSION: new_record_id(),
                        LifecycleAuditReferenceKind.FINAL_ACCEPTANCE: new_record_id(),
                    }
                )
            elif event_type is LifecycleAuditEventType.COMPENSATION_AWARD_CREATED:
                references[LifecycleAuditReferenceKind.CONTRIBUTION_RECORD] = new_record_id()
            transition = {}
            if event_type is LifecycleAuditEventType.CHECKER_RETRY_REQUESTED:
                references.update({reference: new_record_id() for reference in (
                    LifecycleAuditReferenceKind.TASK, LifecycleAuditReferenceKind.ASSIGNMENT,
                    LifecycleAuditReferenceKind.SUBMISSION, LifecycleAuditReferenceKind.SOURCE_CHECKER_RUN,
                    LifecycleAuditReferenceKind.AUTHORIZATION_DECISION, LifecycleAuditReferenceKind.OUTBOX_EVENT,
                )})
                transition.update(
                    authorization_resource_digest="sha256:" + "a" * 64,
                    operator_reason="Retry known infrastructure failure",
                )
            if entity_type is LifecycleAuditEntityType.TASK:
                references.update({
                    LifecycleAuditReferenceKind.ASSIGNMENT: new_record_id(),
                    LifecycleAuditReferenceKind.AUTHORIZATION_DECISION: new_record_id(),
                })
                transition = {
                    "reason": LifecycleAuditReason.STATE_CHANGED,
                    "from_status": "ready" if event_type is LifecycleAuditEventType.TASK_CLAIMED else "in_progress",
                    "to_status": "in_progress",
                    "task_reason": "Explicit task operation",
                }
            if event_type is LifecycleAuditEventType.TASK_SKIPPED:
                transition.update(from_status="in_progress", to_status="ready")
            if event_type is LifecycleAuditEventType.TASK_POST_SUBMIT_ROUTED:
                references.update({
                    LifecycleAuditReferenceKind.SUBMISSION: new_record_id(),
                    LifecycleAuditReferenceKind.ROUTING_MANIFEST: new_record_id(),
                })
                transition.update(from_status="evaluation_pending", to_status="review_pending")
            if event_type is LifecycleAuditEventType.TASK_REVISION_EXHAUSTED:
                references.update({reference: new_record_id() for reference in (
                    LifecycleAuditReferenceKind.SUBMISSION,
                    LifecycleAuditReferenceKind.ROUTING_MANIFEST,
                    LifecycleAuditReferenceKind.REVISION_EXHAUSTION,
                    LifecycleAuditReferenceKind.OUTBOX_EVENT,
                )})
                transition.update(from_status="needs_revision", to_status="ready",
                                  authorization_resource_digest="sha256:" + "a" * 64)
            if event_type in {
                LifecycleAuditEventType.TASK_REVISION_CONTEXT_REPAIRED,
                LifecycleAuditEventType.TASK_REVISION_EXPIRED,
            }:
                references.update({reference: new_record_id() for reference in (
                    LifecycleAuditReferenceKind.SUBMISSION,
                    LifecycleAuditReferenceKind.ROUTING_MANIFEST,
                    LifecycleAuditReferenceKind.REVISION_PREPARATION,
                )})
                if event_type is LifecycleAuditEventType.TASK_REVISION_CONTEXT_REPAIRED:
                    transition.update(reason=LifecycleAuditReason.FACT_RECORDED,
                                      from_status=None, to_status=None)
                else:
                    from datetime import UTC, datetime
                    from app.modules.tasks.api.revision_expiry import (
                        TaskRevisionExpiryAuthorityFacts, TaskRevisionExpiryTarget,
                        revision_expiry_resource_digest,
                    )
                    references[LifecycleAuditReferenceKind.OUTBOX_EVENT] = new_record_id()
                    facts = TaskRevisionExpiryAuthorityFacts(
                        target=TaskRevisionExpiryTarget(
                            project_id=references[LifecycleAuditReferenceKind.PROJECT],
                            task_id=entity_id,
                            assignment_id=references[LifecycleAuditReferenceKind.ASSIGNMENT],
                            contributor_id=new_record_id(),
                            source_submission_id=references[LifecycleAuditReferenceKind.SUBMISSION],
                            routing_manifest_id=references[LifecycleAuditReferenceKind.ROUTING_MANIFEST],
                            root_preparation_id=references[LifecycleAuditReferenceKind.REVISION_PREPARATION],
                            root_preparation_sha256="sha256:" + "a" * 64,
                            deadline_at=datetime.now(UTC),
                        ),
                        head_preparation_id=references[LifecycleAuditReferenceKind.REVISION_PREPARATION],
                        head_preparation_sha256="sha256:" + "a" * 64,
                        delivery_event_id=references[LifecycleAuditReferenceKind.OUTBOX_EVENT],
                        delivery_generation=1, invocation_digest="sha256:" + "b" * 64,
                        task_status="needs_revision", assignment_status="active",
                    )
                    transition.update(
                        from_status="needs_revision", to_status="ready",
                        revision_expiry_facts=facts.model_dump(mode="json"),
                        authorization_resource_digest=revision_expiry_resource_digest(facts),
                    )
            if event_type is LifecycleAuditEventType.TASK_ASSIGNMENT_AUTHORITY_REVOKED:
                references[LifecycleAuditReferenceKind.AUTHORITY_INVALIDATION] = new_record_id()
                transition["to_status"] = "ready"
                from app.modules.tasks.api.assignment_invalidation import (
                    AssignmentInvalidationAuthorityFacts, AssignmentInvalidationTarget,
                    assignment_invalidation_resource_digest,
                )
                facts = AssignmentInvalidationAuthorityFacts(
                    target=AssignmentInvalidationTarget(
                        project_id=references[LifecycleAuditReferenceKind.PROJECT], task_id=entity_id,
                        assignment_id=references[LifecycleAuditReferenceKind.ASSIGNMENT], contributor_id=new_record_id(),
                        authority_invalidation_event_id=references[LifecycleAuditReferenceKind.AUTHORITY_INVALIDATION],
                    ), cause_event_id=new_record_id(), delivery_event_id=new_record_id(), delivery_generation=1,
                    cause_digest="sha256:" + "a" * 64, invocation_digest="sha256:" + "b" * 64,
                    task_status=transition["from_status"], locked_context_hash="sha256:" + "c" * 64,
                )
                transition["assignment_invalidation_facts"] = facts.model_dump(mode="json")
                transition["authorization_resource_digest"] = assignment_invalidation_resource_digest(facts)
            value = _lifecycle_input(
                entity_type=entity_type,
                entity_id=entity_id,
                event_type=event_type,
                references=references,
                **transition,
            )
            assert value.event_type is event_type


def test_lifecycle_input_requires_acceptance_and_contribution_source_lineage() -> None:
    review_id = new_record_id()
    with pytest.raises(ValidationError, match="exact canonical references"):
        _lifecycle_input(
            references={
                LifecycleAuditReferenceKind.PROJECT: new_record_id(),
                LifecycleAuditReferenceKind.REVIEW: review_id,
            },
            entity_id=review_id,
        )

    contribution_id = new_record_id()
    with pytest.raises(ValidationError, match="exact canonical references"):
        _lifecycle_input(
            entity_type=LifecycleAuditEntityType.CONTRIBUTION,
            entity_id=contribution_id,
            event_type=LifecycleAuditEventType.SUBMITTER_CONTRIBUTION_RECORDED,
            references={
                LifecycleAuditReferenceKind.PROJECT: new_record_id(),
                LifecycleAuditReferenceKind.CONTRIBUTION_RECORD: contribution_id,
                LifecycleAuditReferenceKind.FINAL_ACCEPTANCE: new_record_id(),
            },
        )


@pytest.mark.parametrize(
    ("event_type", "entity_type", "entity_reference", "reason", "states"),
    [
        (
            LifecycleAuditEventType.REVIEW_QUEUE_ENTRY_CLOSED,
            LifecycleAuditEntityType.REVIEW_QUEUE_ENTRY,
            LifecycleAuditReferenceKind.REVIEW_QUEUE_ENTRY,
            LifecycleAuditReason.STATE_CHANGED,
            ("open", "closed"),
        ),
        (
            LifecycleAuditEventType.REVIEWER_LEASE_CONSUMED,
            LifecycleAuditEntityType.REVIEW_LEASE,
            LifecycleAuditReferenceKind.REVIEW_LEASE,
            LifecycleAuditReason.STATE_CHANGED,
            ("active", "consumed"),
        ),
        (
            LifecycleAuditEventType.REVIEW_FINDING_CREATED,
            LifecycleAuditEntityType.REVIEW_FINDING,
            LifecycleAuditReferenceKind.REVIEW_FINDING,
            LifecycleAuditReason.FACT_RECORDED,
            (None, None),
        ),
        (
            LifecycleAuditEventType.FINDING_RESOLUTION_RECORDED,
            LifecycleAuditEntityType.FINDING_RESOLUTION,
            LifecycleAuditReferenceKind.FINDING_RESOLUTION,
            LifecycleAuditReason.FACT_RECORDED,
            (None, None),
        ),
        (
            LifecycleAuditEventType.SUBMISSION_FINDING_RESPONSE_CREATED,
            LifecycleAuditEntityType.SUBMISSION_FINDING_RESPONSE,
            LifecycleAuditReferenceKind.SUBMISSION_FINDING_RESPONSE,
            LifecycleAuditReason.FACT_RECORDED,
            (None, None),
        ),
        (
            LifecycleAuditEventType.REVIEWER_CONTRIBUTION_RECORDED,
            LifecycleAuditEntityType.CONTRIBUTION,
            LifecycleAuditReferenceKind.CONTRIBUTION_RECORD,
            LifecycleAuditReason.FACT_RECORDED,
            (None, None),
        ),
        (
            LifecycleAuditEventType.COMPENSATION_AWARD_CREATED,
            LifecycleAuditEntityType.COMPENSATION_AWARD,
            LifecycleAuditReferenceKind.COMPENSATION_AWARD,
            LifecycleAuditReason.FACT_RECORDED,
            (None, None),
        ),
    ],
)
async def test_lifecycle_participant_persists_canonical_rev_con_event_vocabulary(
    audit_factory,
    event_type: LifecycleAuditEventType,
    entity_type: LifecycleAuditEntityType,
    entity_reference: LifecycleAuditReferenceKind,
    reason: LifecycleAuditReason,
    states: tuple[str | None, str | None],
) -> None:
    entity_id = new_record_id()
    value = _lifecycle_input(
        event_type=event_type,
        entity_type=entity_type,
        entity_id=entity_id,
        reason=reason,
        from_status=states[0],
        to_status=states[1],
        references={
            LifecycleAuditReferenceKind.PROJECT: new_record_id(),
            entity_reference: entity_id,
            **(
                {LifecycleAuditReferenceKind.CONTRIBUTION_RECORD: new_record_id()}
                if event_type is LifecycleAuditEventType.COMPENSATION_AWARD_CREATED
                else {}
            ),
            **(
                {
                    LifecycleAuditReferenceKind.TASK: new_record_id(),
                    LifecycleAuditReferenceKind.SUBMISSION: new_record_id(),
                    LifecycleAuditReferenceKind.REVIEW: new_record_id(),
                    LifecycleAuditReferenceKind.REVIEW_LEASE: new_record_id(),
                }
                if event_type is LifecycleAuditEventType.REVIEWER_CONTRIBUTION_RECORDED
                else {}
            ),
        },
    )
    async with audit_factory() as session:
        stored = await LifecycleAuditParticipant(session).add_event(value)
        assert stored.event_type == event_type.value
        assert stored.entity_type == entity_type.value
        assert stored.event_payload["references"][entity_reference.value] == str(entity_id)
        await session.rollback()


async def test_lifecycle_participant_boundary_flushes_exact_closed_shape_without_commit(
    audit_factory,
) -> None:
    value = _lifecycle_input()
    async with audit_factory() as session:
        stored = await LifecycleAuditParticipant(session).add_event(value)
        assert await session.get(AuditEvent, str(value.event_id)) is stored
        assert stored.event_domain == "legacy_lifecycle"
        assert stored.event_version is None
        assert stored.occurred_at is None
        assert stored.auth_source == "local_lifecycle"
        assert stored.external_subject == "workstream:lifecycle-participant"
        assert stored.external_issuer == "workstream:internal"
        assert stored.actor_roles == []
        assert stored.claim_snapshot == {}
        assert stored.event_payload == {
            "references": {
                "project_id": str(value.references[LifecycleAuditReferenceKind.PROJECT]),
                "review_id": str(value.references[LifecycleAuditReferenceKind.REVIEW]),
                "final_acceptance_id": str(
                    value.references[LifecycleAuditReferenceKind.FINAL_ACCEPTANCE]
                ),
            }
        }
        assert stored.project_id is None
        assert stored.action_id is None
        assert stored.before_facts is None
        assert stored.after_facts is None
        await session.rollback()


async def test_lifecycle_participant_rollback_removes_staged_event(audit_factory) -> None:
    value = _lifecycle_input()
    async with audit_factory() as session:
        await LifecycleAuditParticipant(session).add_event(value)
        await session.rollback()
    async with audit_factory() as session:
        assert await session.get(AuditEvent, str(value.event_id)) is None


async def test_lifecycle_participant_exact_replay_returns_existing_event(
    audit_factory,
) -> None:
    value = _lifecycle_input()
    async with audit_factory() as session:
        first = await LifecycleAuditParticipant(session).add_event(value)
        await session.commit()
    async with audit_factory() as session:
        replay = await LifecycleAuditParticipant(session).add_event(value.model_copy(deep=True))
        assert replay.id == first.id
        assert replay.event_payload == first.event_payload


async def test_lifecycle_participant_changed_replay_conflicts_without_payload_leak(
    audit_factory,
) -> None:
    value = _lifecycle_input()
    async with audit_factory() as session:
        await LifecycleAuditParticipant(session).add_event(value)
        await session.commit()
    async with audit_factory() as session:
        participant = LifecycleAuditParticipant(session)
        changed_references = dict(value.references)
        changed_references[LifecycleAuditReferenceKind.FINAL_ACCEPTANCE] = new_record_id()
        changed = value.model_copy(update={"references": changed_references})
        with pytest.raises(LifecycleAuditConflict, match="identity conflict") as caught:
            await participant.add_event(changed)
        assert str(changed_references[LifecycleAuditReferenceKind.FINAL_ACCEPTANCE]) not in str(
            caught.value
        )


async def test_lifecycle_participant_concurrent_exact_replay_is_deterministic(
    audit_factory,
) -> None:
    value = _lifecycle_input()

    async def persist(candidate: LifecycleAuditEventInput) -> str:
        async with audit_factory() as session:
            stored = await LifecycleAuditParticipant(session).add_event(candidate)
            await session.commit()
            return stored.id

    async with audit_factory() as first_session:
        first = await LifecycleAuditParticipant(first_session).add_event(value)
        replay_task = asyncio.create_task(persist(value.model_copy(deep=True)))
        await _wait_for_advisory_lock_waiter(audit_factory, value.event_id)
        await first_session.commit()
    assert first.id == await replay_task == str(value.event_id)


async def test_lifecycle_participant_concurrent_changed_replay_conflicts(
    audit_factory,
) -> None:
    value = _lifecycle_input()
    changed_references = dict(value.references)
    changed_references[LifecycleAuditReferenceKind.FINAL_ACCEPTANCE] = new_record_id()
    changed = value.model_copy(update={"references": changed_references})

    async def persist(candidate: LifecycleAuditEventInput) -> str:
        async with audit_factory() as session:
            try:
                stored = await LifecycleAuditParticipant(session).add_event(candidate)
                await session.commit()
                return stored.id
            except Exception:
                await session.rollback()
                raise

    async with audit_factory() as first_session:
        first = await LifecycleAuditParticipant(first_session).add_event(value)
        changed_task = asyncio.create_task(persist(changed))
        await _wait_for_advisory_lock_waiter(audit_factory, value.event_id)
        await first_session.commit()
    assert first.id == str(value.event_id)
    with pytest.raises(LifecycleAuditConflict, match="identity conflict"):
        await changed_task


async def _wait_for_advisory_lock_waiter(audit_factory, event_id: UUID) -> None:
    """Prove the replay transaction overlaps while the first lock is held."""
    for _ in range(100):
        async with audit_factory() as probe:
            waiting = await probe.scalar(
                text(
                    "with key as (select hashtextextended(:event_id, 0) as value) "
                    "select exists (select 1 from pg_locks, key "
                    "where locktype = 'advisory' and not granted "
                    "and classid = (((key.value >> 32) & 4294967295)::oid) "
                    "and objid = ((key.value & 4294967295)::oid) "
                    "and objsubid = 1)"
                ),
                {"event_id": str(event_id)},
            )
        if waiting:
            return
        await asyncio.sleep(0.01)
    raise AssertionError("concurrent replay did not wait on lifecycle event lock")


async def test_lifecycle_participant_boundary_rejects_generic_repository_bypass(
    audit_factory,
) -> None:
    raw = AuditEvent(
        id=str(new_record_id()),
        entity_type="review",
        entity_id=str(new_record_id()),
        event_type="review_state_changed",
        actor_id=str(new_record_id()),
        external_subject="workstream:lifecycle-participant",
        external_issuer="workstream:internal",
        actor_roles=[],
        claim_snapshot={},
        auth_source="local_lifecycle",
        is_dev_auth=False,
        reason="lifecycle_state_changed",
        event_payload={"references": {}},
    )
    async with audit_factory() as session:
        with pytest.raises(ValueError, match="typed audit participant"):
            await AuditRepository(session).add_audit_event(raw)
        assert raw not in session


async def test_lifecycle_participant_payload_revalidates_forged_input_without_secret_leak(
    audit_factory,
) -> None:
    secret = "provider-token-must-not-survive"
    value = _lifecycle_input()
    value.__dict__["access_token"] = secret
    async with audit_factory() as session:
        with pytest.raises(TypeError, match="invalid lifecycle audit input") as caught:
            await LifecycleAuditParticipant(session).add_event(value)
        assert_secret_not_retained(caught.value, secret)
        assert await session.get(AuditEvent, str(value.event_id)) is None


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        (
            {
                "reason": LifecycleAuditReason.FACT_RECORDED,
                "from_status": "pending",
                "to_status": "accepted",
            },
            "fact recording cannot carry lifecycle states",
        ),
        (
            {
                "reason": LifecycleAuditReason.STATE_CHANGED,
                "from_status": "pending",
                "to_status": "pending",
            },
            "state change requires distinct lifecycle states",
        ),
        (
            {
                "reason": LifecycleAuditReason.STATE_CHANGED,
                "from_status": None,
                "to_status": "accepted",
            },
            "state change requires distinct lifecycle states",
        ),
        (
            {
                "reason": LifecycleAuditReason.STATE_CHANGED,
                "from_status": "pending",
                "to_status": None,
            },
            "state change requires distinct lifecycle states",
        ),
        (
            {
                "references": {
                    LifecycleAuditReferenceKind.PROJECT: new_record_id(),
                    LifecycleAuditReferenceKind.REVIEW: new_record_id(),
                }
            },
            "entity reference must match lifecycle entity",
        ),
        (
            {"event_type": LifecycleAuditEventType.REVIEW_QUEUE_ENTRY_CLOSED},
            "event type must match lifecycle entity",
        ),
        (
            {"event_type": LifecycleAuditEventType.REVIEW_NEEDS_REVISION},
            "lifecycle event requires exact canonical references",
        ),
        (
            {"references": {LifecycleAuditReferenceKind.PROJECT: new_record_id()}},
            "entity reference must match lifecycle entity",
        ),
        (
            {
                "references": {
                    LifecycleAuditReferenceKind.REVIEW: new_record_id(),
                }
            },
            "lifecycle audit requires project reference",
        ),
    ],
)
def test_lifecycle_input_rejects_invalid_reason_state_shapes(
    overrides: dict,
    message: str,
) -> None:
    with pytest.raises(ValidationError, match=message):
        _lifecycle_input(**overrides)


def test_assignment_release_snapshot_is_bounded_copied_and_event_specific():
    from tests.authorization.test_assignment_invalidation_contract import facts
    from app.modules.tasks.api.assignment_invalidation import assignment_invalidation_resource_digest

    value = facts()
    snapshot = value.model_dump(mode="json")
    options = {
        "entity_type": LifecycleAuditEntityType.TASK,
        "entity_id": value.target.task_id,
        "event_type": LifecycleAuditEventType.TASK_ASSIGNMENT_AUTHORITY_REVOKED,
        "reason": LifecycleAuditReason.STATE_CHANGED,
        "from_status": "in_progress", "to_status": "ready",
        "references": {
            LifecycleAuditReferenceKind.PROJECT: value.target.project_id,
            LifecycleAuditReferenceKind.TASK: value.target.task_id,
            LifecycleAuditReferenceKind.ASSIGNMENT: value.target.assignment_id,
            LifecycleAuditReferenceKind.AUTHORIZATION_DECISION: new_record_id(),
            LifecycleAuditReferenceKind.AUTHORITY_INVALIDATION: value.target.authority_invalidation_event_id,
        },
        "authorization_resource_digest": assignment_invalidation_resource_digest(value),
        "assignment_invalidation_facts": snapshot,
    }
    admitted = _lifecycle_input(**options)
    snapshot["target"]["task_id"] = str(new_record_id())
    assert admitted.assignment_invalidation_facts == value.model_dump(mode="json")
    for bad in ({"oversized": "x" * 4096}, {"non_json": object()}, {"not_finite": float("nan")}):
        with pytest.raises(ValidationError, match="invalid bounded assignment facts"):
            _lifecycle_input(**{**options, "assignment_invalidation_facts": bad})
    with pytest.raises(ValidationError, match="restricted to release"):
        _lifecycle_input(assignment_invalidation_facts=value.model_dump(mode="json"))
