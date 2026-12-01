"""SQL-port query and classification proof; real contention remains in PostgreSQL."""

from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, call
from uuid import UUID

import pytest
from sqlalchemy import and_
from sqlalchemy.dialects import postgresql

from app.modules.projects import submission_policy_mutation_repository as module
from app.modules.projects.guide_compilation.proposal_authority import proposal_resource_json
from tests.projects.guide_compilation.proposals.contract_support import authority_case
from app.modules.projects.submission_policy_mutation_repository import (
    SubmissionPolicyMutationReplayRepository,
)



@pytest.fixture
def repo_case():
    actor, target, facts, _receipt = authority_case()
    values = dict(
        actor_profile_id=str(actor.actor_profile_id),
        identity_link_id=str(actor.identity_link_id),
        action_id=facts.locator.action_id,
        idempotency_key=UUID(int=9),
        request_digest=facts.request_digest,
        resource_context_json=proposal_resource_json(facts),
        resource_context_digest=facts.digest,
        operation_id=facts.locator.operation_id,
        project_id=str(target.project_id),
        guide_id=str(target.guide_id),
        source_snapshot_id=str(target.source_snapshot_id),
        policy_id=str(target.artifact_policy_id),
        setup_generation=target.setup_generation,
    )
    record = SimpleNamespace(
        id=values["operation_id"],
        status="pending",
        **values,
        service_identity=None,
        setup_run_id=None,
        setup_task_id=None,
        correlation_id=None,
        response_json=None,
        committed_policy_id=None,
        committed_at=None,
    )
    session = SimpleNamespace(
        scalar=AsyncMock(return_value=None), get=AsyncMock(return_value=record)
    )
    repository = SubmissionPolicyMutationReplayRepository(session)

    async def find_operation(operation_id):
        return record if operation_id == record.operation_id else None

    repository.find_by_operation = AsyncMock(side_effect=find_operation)
    repository.find_human_namespace = AsyncMock(
        side_effect=AssertionError("exact operation must not use namespace fallback")
    )
    return SimpleNamespace(session=session, repository=repository, record=record, values=values, facts=facts)


@pytest.mark.parametrize("status,expected", [("pending", "pending"), ("committed", "replayed")])
async def test_reservation_classifies_existing_exact_row(repo_case, status, expected):
    case = repo_case
    case.record.status = status
    if status == "committed":
        case.record.response_json = {"id": str(case.values["policy_id"])}
        case.record.committed_policy_id = str(case.values["policy_id"])
        case.record.committed_at = datetime(2026, 1, 1, tzinfo=UTC)
    assert await case.repository.reserve(**case.values) == (expected, case.record)
    case.repository.find_by_operation.assert_awaited_once_with(case.record.operation_id)
    case.repository.find_human_namespace.assert_not_awaited()
    case.session.get.assert_not_awaited()


@pytest.mark.parametrize(
    "field,value",
    [
        ("request_digest", "sha256:" + "c" * 64),
        ("idempotency_key", UUID(int=99)),
        ("action_id", "project.submission_artifact_policy.update"),
    ],
)
async def test_reservation_rejects_changed_operation_facts(repo_case, field, value):
    values = {**repo_case.values, field: value}
    assert await repo_case.repository.reserve(**values) == ("mismatch", repo_case.record)
    repo_case.repository.find_by_operation.assert_awaited_once_with(values["operation_id"])
    repo_case.repository.find_human_namespace.assert_not_awaited()
    repo_case.session.get.assert_not_awaited()


async def test_reservation_rejects_different_operation_in_human_namespace(repo_case):
    case = repo_case
    operation, link = UUID(int=99), UUID(int=100)
    facts = replace(
        case.facts,
        locator=replace(case.facts.locator, operation_id=operation, identity_link_id=link),
        request_digest="sha256:" + "e" * 64,
    )
    # Changed link/operation cannot escape the existing actor/key namespace.
    values = dict(case.values,
        operation_id=operation,
        identity_link_id=str(link),
        request_digest=facts.request_digest,
        resource_context_json=proposal_resource_json(facts),
        resource_context_digest=facts.digest,
    )
    selectors = {
        name: values[name]
        for name in (
            "actor_profile_id",
            "idempotency_key",
        )
    }

    async def find_namespace(**actual):
        assert actual == selectors
        return case.record

    case.repository.find_human_namespace.side_effect = find_namespace
    lookups = MagicMock()
    lookups.attach_mock(case.repository.find_by_operation, "operation")
    lookups.attach_mock(case.repository.find_human_namespace, "namespace")
    assert await case.repository.reserve(**values) == ("mismatch", case.record)
    assert lookups.mock_calls == [
        call.operation(values["operation_id"]),
        call.namespace(**selectors),
    ]
    case.session.get.assert_not_awaited()


async def test_reservation_insert_binds_exact_values(repo_case):
    case = repo_case
    case.session.scalar.return_value = case.values["operation_id"]
    assert await case.repository.reserve(**case.values) == ("claimed", case.record)
    case.repository.find_by_operation.assert_not_awaited()
    case.repository.find_human_namespace.assert_not_awaited()
    case.session.get.assert_awaited_once_with(
        module.SubmissionPolicyMutationIdempotencyRecord, case.values["operation_id"]
    )
    compiled = case.session.scalar.await_args.args[0].compile(dialect=postgresql.dialect())
    assert {key: value for key, value in compiled.params.items() if key != "id"} == {
        **case.values,
        "status": "pending",
        "service_identity": None,
        "setup_run_id": None,
        "setup_task_id": None,
        "correlation_id": None,
    }
    assert str(compiled).endswith(
        "ON CONFLICT DO NOTHING RETURNING submission_policy_mutation_idempotency_records.id"
    )


def predicates(statement):
    compiled = statement.whereclause.compile(dialect=postgresql.dialect())
    return str(compiled), compiled.params


UUID_PREDICATE_FIELDS = {
    "actor_profile_id",
    "identity_link_id",
    "idempotency_key",
    "operation_id",
    "project_id",
    "guide_id",
    "source_snapshot_id",
    "policy_id",
    "setup_run_id",
    "setup_task_id",
    "correlation_id",
}


def expected_predicate(field, value):
    column = f"submission_policy_mutation_idempotency_records.{field}"
    if value is None:
        return f"{column} IS NULL"
    return f"{column} = %({field}_1)s" + (
        "::UUID" if field in UUID_PREDICATE_FIELDS else ""
    )


async def test_namespace_query_binds_exact_human_selectors(repo_case):
    case = repo_case
    await SubmissionPolicyMutationReplayRepository.find_human_namespace(
        case.repository,
        actor_profile_id=case.values["actor_profile_id"],
        idempotency_key=case.values["idempotency_key"],
    )
    sql, params = predicates(case.session.scalar.await_args.args[0])
    assert sql == " AND ".join(
        [
            expected_predicate("actor_profile_id", case.values["actor_profile_id"]),
            expected_predicate("service_identity", None),
            expected_predicate("idempotency_key", case.values["idempotency_key"]),
        ]
    )
    assert params == {"actor_profile_id_1": case.values["actor_profile_id"], "idempotency_key_1": case.values["idempotency_key"]}


@pytest.mark.parametrize(
    "field", ["service_identity", "setup_run_id", "setup_task_id", "correlation_id"]
)
async def test_human_reservation_cannot_adopt_retained_service_custody(repo_case, field):
    setattr(repo_case.record, field, "retained-service-custody")
    assert await repo_case.repository.reserve(**repo_case.values) == ("mismatch", repo_case.record)


async def test_operation_lookup_uses_exact_operation_predicate(repo_case):
    case = repo_case
    repo_case.session.scalar.return_value = repo_case.record
    result = await SubmissionPolicyMutationReplayRepository.find_by_operation(
        repo_case.repository, case.values["operation_id"]
    )
    assert result is repo_case.record
    sql, params = predicates(repo_case.session.scalar.await_args.args[0])
    assert (
        sql
        == "submission_policy_mutation_idempotency_records.operation_id = %(operation_id_1)s::UUID"
    )
    assert params == {"operation_id_1": case.values["operation_id"]}


@pytest.mark.parametrize("matched", [False, True])
async def test_completion_requires_exact_pending_row(repo_case, matched):
    case = repo_case
    values = {
        key: value
        for key, value in case.values.items()
        if key
        not in {
            "project_id",
            "guide_id",
            "source_snapshot_id",
            "policy_id",
            "resource_context_json",
        }
    }
    case.session.scalar.return_value = case.values["operation_id"] if matched else None
    call = case.repository.complete(
        **values, response_json={"id": str(case.values["policy_id"])}, committed_policy_id=str(case.values["policy_id"])
    )
    if matched:
        assert await call is None
    else:
        with pytest.raises(module.ProjectRepositoryIntegrityError, match="invalid.*completion"):
            await call
    _, params = predicates(case.session.scalar.await_args.args[0])
    fields = {
        "operation_id": values["operation_id"],
        **values,
        "status": "pending",
        "service_identity": None,
        "setup_run_id": None,
        "setup_task_id": None,
        "correlation_id": None,
    }
    # Prove the predicates, not driver-specific rendering of bind type casts.
    record = module.SubmissionPolicyMutationIdempotencyRecord
    expected = and_(
        record.operation_id == values["operation_id"],
        record.actor_profile_id == values["actor_profile_id"],
        record.identity_link_id == values["identity_link_id"],
        record.service_identity.is_(None),
        record.action_id == values["action_id"],
        record.idempotency_key == values["idempotency_key"],
        record.request_digest == values["request_digest"],
        record.resource_context_digest == values["resource_context_digest"],
        record.setup_run_id.is_(None),
        record.setup_generation == values["setup_generation"],
        record.setup_task_id.is_(None),
        record.correlation_id.is_(None),
        record.status == "pending",
    )
    statement = case.session.scalar.await_args.args[0]
    assert statement.whereclause.compare(expected, compare_values=True, compare_keys=False)
    assert params == {f"{field}_1": value for field, value in fields.items() if value is not None}
