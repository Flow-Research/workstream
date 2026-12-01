"""Real PostgreSQL authority, replay, rollback and append-only registry proof."""

from __future__ import annotations

import asyncio
from uuid import UUID, uuid4

import pytest
from sqlalchemy import insert, select, text
from sqlalchemy.exc import DBAPIError

from app.adapters.auth import checker_registry_authorization
from app.core.identifiers import new_record_id
from app.db import session as db_session
from app.modules.actors.models import ActorIdentityLink
from app.modules.authorization.runtime import (
    ActorKind,
    ActorStatus,
    HumanAuthorizationContext,
    IdentityLinkStatus,
)
from app.modules.checkers.api.external import (
    MAX_SCHEMA_BYTES,
    ExternalCheckerRegistrationAuthorityFacts,
    ExternalCheckerRegistrationCommand,
    ExternalCheckerRegistrationPreparation,
    ExternalCheckerRegistryConflict,
    ExternalCheckerSchema,
    ExternalCheckerRegistryUnavailable,
    external_checker_json_hash,
    external_checker_registration_request_digest,
)
from app.modules.checkers.external_registry import ExternalCheckerRegistryService
from app.modules.checkers.models import ExternalCheckerRegistryEntryRecord
from tests.checkers.external.support import registration_request, registry_spec, schema


async def _context(access, operation_id):
    async with db_session.get_session_factory()() as session:
        link = await session.scalar(
            select(ActorIdentityLink).where(
                ActorIdentityLink.actor_profile_id == str(access.target.id)
            )
        )
    return HumanAuthorizationContext(
        actor_profile_id=access.target.id,
        actor_kind=ActorKind.HUMAN,
        actor_status=ActorStatus.ACTIVE,
        identity_link_id=UUID(link.id),
        identity_link_status=IdentityLinkStatus.ACTIVE,
        request_id=uuid4(),
        correlation_id=operation_id,
    )


async def _register(access, request):
    context = await _context(access, request.operation_id)
    async with db_session.get_session_factory()() as session, session.begin():
        authority = checker_registry_authorization(session, context)
        return await ExternalCheckerRegistryService(session, authority).register(request)


async def _snapshot() -> tuple[list[dict], list[dict]]:
    async with db_session.get_session_factory()() as session:
        rows = (
            (
                await session.execute(
                    text(
                        "select id,registration_operation_id,entry_digest,"
                        "authorization_decision_event_id from "
                        "external_checker_registry_entries order by id"
                    )
                )
            )
            .mappings()
            .all()
        )
        events = (
            (
                await session.execute(
                    text(
                        "select id,actor_id,matched_grant_id,action_id,permission_id,"
                        "project_id,resource_type,resource_id,target_ref_kind,"
                        "target_ref_id,correlation_id,after_facts from audit_events "
                        "where action_id='checker.registry.register' order by id"
                    )
                )
            )
            .mappings()
            .all()
        )
    return [dict(row) for row in rows], [dict(row) for row in events]


def _raw_values(
    command,
    registry_entry_id,
    request_digest,
    authorization_decision_event_id,
    *,
    entry_digest=None,
):
    spec = command.spec
    values = {
        "id": registry_entry_id,
        "registration_operation_id": command.operation_id,
        "request_digest": request_digest,
        "capability_id": spec.capability_id,
        "capability_version": spec.capability_version,
        "phase": spec.phase,
        "image_digest": spec.image_digest,
        "entry_digest": entry_digest or spec.spec_digest,
        "registered_by_actor_profile_id": command.actor_profile_id,
        "authorization_decision_event_id": authorization_decision_event_id,
        **spec.resources.model_dump(),
    }
    for prefix, schema_value in (
        ("configuration", spec.configuration_schema),
        ("input", spec.input_schema),
        ("output", spec.output_schema),
    ):
        values.update(
            {
                f"{prefix}_schema_id": schema_value.schema_id,
                f"{prefix}_schema_version": schema_value.schema_version,
                f"{prefix}_schema_sha256": schema_value.schema_sha256,
                f"{prefix}_schema_document": schema_value.document,
            }
        )
    return values


def _schema_document_at_limit() -> dict:
    overhead = len('{"description":"","type":"object"}'.encode())
    return {"type": "object", "description": "x" * (MAX_SCHEMA_BYTES - overhead)}


async def _authorize_exact(session, access, command, registry_entry_id):
    context = await _context(access, command.operation_id)
    authority = checker_registry_authorization(session, context)
    preparation = ExternalCheckerRegistrationPreparation(
        actor_profile_id=command.actor_profile_id,
        operation_id=command.operation_id,
        entry_digest=command.spec.spec_digest,
    )
    prepared = await authority.prepare_registration(preparation)
    request_digest = external_checker_registration_request_digest(
        command, registry_entry_id
    )
    try:
        receipt = await authority.consume_registration(
            prepared,
            preparation,
            ExternalCheckerRegistrationAuthorityFacts(
                actor_profile_id=command.actor_profile_id,
                operation_id=command.operation_id,
                registry_entry_id=registry_entry_id,
                request_digest=request_digest,
                entry_digest=command.spec.spec_digest,
            ),
        )
    finally:
        authority.close_registration(prepared)
    return receipt, request_digest


@pytest.mark.asyncio
async def test_real_operator_registration_replay_conflict_and_rollback(admin_access) -> None:
    grant_id = await admin_access.signed.grant(
        admin_access.admin, admin_access.target, role="operator"
    )
    request = registration_request(actor_profile_id=admin_access.target.id)

    first = await _register(admin_access, request)
    replay = await _register(admin_access, request)
    assert replay == first
    assert type(first.registry_entry_id) is UUID
    rows, events = await _snapshot()
    assert len(rows) == 1 and len(events) == 2
    assert rows[0]["authorization_decision_event_id"] == events[0]["id"]
    assert all(event["matched_grant_id"] == grant_id for event in events)
    assert all(event["permission_id"] == "operations.reconcile.run" for event in events)
    assert all(event["project_id"] is None for event in events)
    assert all(event["resource_type"] == "external_checker_registry_entry" for event in events)
    assert all(event["resource_id"] == str(first.registry_entry_id) for event in events)
    assert all(event["correlation_id"] == request.operation_id for event in events)
    request_digest = external_checker_registration_request_digest(
        request, first.registry_entry_id
    )
    expected_context_digest = external_checker_json_hash(
        {
            "resource_context": {
                "resource_type": "external_checker_registry_entry",
                "resource_id": str(first.registry_entry_id),
                "operation_id": str(request.operation_id),
                "request_digest": request_digest,
                "entry_digest": request.spec.spec_digest,
            }
        }
    )
    assert all(
        event["after_facts"]["resource_context_digest"] == expected_context_digest
        for event in events
    )
    assert all(event["after_facts"]["allowed"] is True for event in events)

    conflict = registration_request(actor_profile_id=admin_access.target.id)
    conflict = conflict.model_copy(update={"spec": request.spec})
    with pytest.raises(ExternalCheckerRegistryConflict):
        await _register(admin_access, conflict)
    after_conflict = await _snapshot()
    assert after_conflict[0] == rows
    assert len(after_conflict[1]) == 2

    rollback = registration_request(
        "post_submit", actor_profile_id=admin_access.target.id
    )
    context = await _context(admin_access, rollback.operation_id)
    with pytest.raises(RuntimeError, match="force rollback"):
        async with db_session.get_session_factory()() as session, session.begin():
            authority = checker_registry_authorization(session, context)
            await ExternalCheckerRegistryService(session, authority).register(rollback)
            raise RuntimeError("force rollback")
    assert await _snapshot() == after_conflict

    response = await admin_access.signed.revoke(admin_access.admin, grant_id)
    assert response.status_code == 200
    with pytest.raises(ExternalCheckerRegistryUnavailable):
        await _register(admin_access, request)
    assert await _snapshot() == after_conflict


@pytest.mark.asyncio
async def test_same_operation_mutations_roll_back_authority_and_preserve_facts(
    admin_access,
) -> None:
    await admin_access.signed.grant(
        admin_access.admin, admin_access.target, role="operator"
    )
    request = registration_request(actor_profile_id=admin_access.target.id)
    stored = await _register(admin_access, request)
    baseline = await _snapshot()
    spec = request.spec
    changed_image = type(spec).model_validate(
        spec.model_dump() | {"image_digest": "sha256:" + "b" * 64}
    )
    changed_schema = type(spec).model_validate(
        spec.model_dump()
        | {"configuration_schema": schema("acme.changed.configuration")}
    )
    changed_resources = type(spec).model_validate(
        spec.model_dump()
        | {"resources": spec.resources.model_dump() | {"cpu_millis": 600}}
    )
    for changed in (changed_image, changed_schema, changed_resources):
        mutation = ExternalCheckerRegistrationCommand(
            actor_profile_id=request.actor_profile_id,
            operation_id=request.operation_id,
            spec=changed,
        )
        with pytest.raises(ExternalCheckerRegistryConflict):
            await _register(admin_access, mutation)
        assert await _snapshot() == baseline

    assert stored.registry_entry_id.version == 7


@pytest.mark.asyncio
async def test_numeric_schema_and_exact_size_boundary_share_database_encoding(
    admin_access,
) -> None:
    await admin_access.signed.grant(
        admin_access.admin, admin_access.target, role="operator"
    )
    numeric_document = {
        "type": "object",
        "description": "line\n\t\bsnowman:☃",
        "properties": {"rate": {"type": "number", "minimum": 1e-6}},
    }
    numeric_schema = ExternalCheckerSchema(
        schema_id="acme.numeric.configuration",
        schema_version="v1",
        document=numeric_document,
        schema_sha256=external_checker_json_hash(numeric_document),
    )
    numeric_spec = registry_spec()
    numeric_spec = type(numeric_spec).model_validate(
        numeric_spec.model_dump()
        | {
            "capability_version": "v1.2.4",
            "configuration_schema": numeric_schema,
        }
    )
    numeric_request = ExternalCheckerRegistrationCommand(
        actor_profile_id=admin_access.target.id,
        operation_id=uuid4(),
        spec=numeric_spec,
    )
    assert (await _register(admin_access, numeric_request)).entry_digest == (
        numeric_spec.spec_digest
    )

    boundary_document = _schema_document_at_limit()
    boundary_schema = ExternalCheckerSchema(
        schema_id="acme.boundary.configuration",
        schema_version="v1",
        document=boundary_document,
        schema_sha256=external_checker_json_hash(boundary_document),
    )
    boundary_spec = registry_spec("post_submit")
    boundary_spec = type(boundary_spec).model_validate(
        boundary_spec.model_dump()
        | {
            "capability_version": "v1.2.5",
            "configuration_schema": boundary_schema,
        }
    )
    boundary_request = ExternalCheckerRegistrationCommand(
        actor_profile_id=admin_access.target.id,
        operation_id=uuid4(),
        spec=boundary_spec,
    )
    assert (await _register(admin_access, boundary_request)).entry_digest == (
        boundary_spec.spec_digest
    )

    oversized_request = ExternalCheckerRegistrationCommand(
        actor_profile_id=admin_access.target.id,
        operation_id=uuid4(),
        spec=type(numeric_spec).model_validate(
            numeric_spec.model_dump() | {"capability_version": "v1.2.6"}
        ),
    )
    with pytest.raises(DBAPIError, match="schema_documents"):
        async with db_session.get_session_factory()() as session, session.begin():
            registry_entry_id = new_record_id()
            receipt, request_digest = await _authorize_exact(
                session, admin_access, oversized_request, registry_entry_id
            )
            values = _raw_values(
                oversized_request,
                registry_entry_id,
                request_digest,
                receipt.authorization_decision_event_id,
            )
            values["configuration_schema_document"] = _schema_document_at_limit() | {
                "description": _schema_document_at_limit()["description"] + "x"
            }
            await session.execute(insert(ExternalCheckerRegistryEntryRecord).values(**values))


@pytest.mark.asyncio
async def test_exact_concurrent_registration_serializes_to_one_row(admin_access) -> None:
    await admin_access.signed.grant(
        admin_access.admin, admin_access.target, role="operator"
    )
    request = registration_request(actor_profile_id=admin_access.target.id)

    first, second = await asyncio.gather(
        _register(admin_access, request),
        _register(admin_access, request),
    )

    assert first == second
    rows, events = await _snapshot()
    assert len(rows) == 1
    assert len(events) == 2
    assert all(event["resource_id"] == str(first.registry_entry_id) for event in events)
    assert all(event["correlation_id"] == request.operation_id for event in events)
    request_digest = external_checker_registration_request_digest(
        request, first.registry_entry_id
    )
    expected_context_digest = external_checker_json_hash(
        {
            "resource_context": {
                "resource_type": "external_checker_registry_entry",
                "resource_id": str(first.registry_entry_id),
                "operation_id": str(request.operation_id),
                "request_digest": request_digest,
                "entry_digest": request.spec.spec_digest,
            }
        }
    )
    assert all(
        event["after_facts"] == {
            "allowed": True,
            "resource_context_digest": expected_context_digest,
        }
        for event in events
    )


@pytest.mark.asyncio
async def test_wrong_admin_role_is_concealed_without_allow_or_registry_row(admin_access) -> None:
    await admin_access.signed.grant(
        admin_access.admin, admin_access.target, role="audit_authority"
    )
    request = registration_request(actor_profile_id=admin_access.target.id)
    with pytest.raises(
        ExternalCheckerRegistryUnavailable,
        match="external_checker_registry_unavailable",
    ):
        await _register(admin_access, request)
    rows, events = await _snapshot()
    assert rows == []
    assert events == []


@pytest.mark.asyncio
async def test_registry_rejects_update_delete_truncate_and_unauthorized_insert(
    admin_access,
) -> None:
    await admin_access.signed.grant(
        admin_access.admin, admin_access.target, role="operator"
    )
    request = registration_request(actor_profile_id=admin_access.target.id)
    await _register(admin_access, request)

    baseline = await _snapshot()
    for statement in (
        "update external_checker_registry_entries set capability_version='v2'",
        "delete from external_checker_registry_entries",
    ):
        async with db_session.get_session_factory()() as session:
            with pytest.raises(DBAPIError, match="external checker registry is immutable"):
                async with session.begin():
                    await session.execute(text(statement))
        assert await _snapshot() == baseline

    async with db_session.get_session_factory()() as session:
        with pytest.raises(DBAPIError) as truncate_error:
            async with session.begin():
                await session.execute(text("truncate external_checker_registry_entries"))
    truncate_message = str(truncate_error.value)
    assert "cannot truncate a table referenced in a foreign key constraint" in truncate_message
    assert 'references "external_checker_registry_entries"' in truncate_message
    assert await _snapshot() == baseline

    spec = registry_spec("post_submit")
    async with db_session.get_session_factory()() as session:
        with pytest.raises(DBAPIError):
            async with session.begin():
                await session.execute(
                    text(
                        "insert into external_checker_registry_entries "
                        "select :id,:operation,request_digest,capability_id,"
                        "capability_version,'post_submit',image_digest,"
                        "configuration_schema_id,configuration_schema_version,"
                        "configuration_schema_sha256,configuration_schema_document,"
                        "'external_checker_post_submit_input',input_schema_version,"
                        "input_schema_sha256,input_schema_document,output_schema_id,"
                        "output_schema_version,output_schema_sha256,output_schema_document,"
                        "cpu_millis,memory_bytes,deadline_ms,maximum_output_bytes,"
                        ":digest,registered_by_actor_profile_id,:authority,clock_timestamp() "
                        "from external_checker_registry_entries limit 1"
                    ),
                    {
                        "id": new_record_id(),
                        "operation": uuid4(),
                        "digest": spec.spec_digest,
                        "authority": uuid4(),
                    },
                )

    duplicate = ExternalCheckerRegistrationCommand(
        actor_profile_id=admin_access.target.id,
        operation_id=uuid4(),
        spec=request.spec,
    )
    with pytest.raises(DBAPIError, match="registry_identity|registry_digest"):
        async with db_session.get_session_factory()() as session, session.begin():
            registry_entry_id = new_record_id()
            receipt, request_digest = await _authorize_exact(
                session, admin_access, duplicate, registry_entry_id
            )
            await session.execute(
                insert(ExternalCheckerRegistryEntryRecord).values(
                    **_raw_values(
                        duplicate,
                        registry_entry_id,
                        request_digest,
                        receipt.authorization_decision_event_id,
                    )
                )
            )


@pytest.mark.asyncio
async def test_direct_insert_with_real_authority_but_substituted_digest_rolls_back(
    admin_access,
) -> None:
    await admin_access.signed.grant(
        admin_access.admin, admin_access.target, role="operator"
    )
    request = registration_request(actor_profile_id=admin_access.target.id)
    with pytest.raises(DBAPIError, match="registry authority closure invalid"):
        async with db_session.get_session_factory()() as session, session.begin():
            registry_entry_id = new_record_id()
            receipt, request_digest = await _authorize_exact(
                session, admin_access, request, registry_entry_id
            )
            await session.execute(
                insert(ExternalCheckerRegistryEntryRecord).values(
                    **_raw_values(
                        request,
                        registry_entry_id,
                        request_digest,
                        receipt.authorization_decision_event_id,
                        entry_digest="sha256:" + "0" * 64,
                    )
                )
            )

    assert await _snapshot() == ([], [])
