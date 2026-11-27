"""HTTP contract proofs for the hidden Operator artifact router."""

from __future__ import annotations

from unittest.mock import AsyncMock
from uuid import UUID, uuid4
from app.core.identifiers import new_record_id

from fastapi.routing import APIRoute
from httpx import ASGITransport, AsyncClient
import pytest
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.db.session import get_db_session
from app.main import create_app
from app.modules.artifacts.metrics import artifact_admission_metrics
from app.modules.artifacts.models import (
    ArtifactBinding,
    ArtifactPutAttempt,
    ArtifactPutObservationReceipt,
    ArtifactReplica,
    ArtifactVerificationReceipt,
)
from app.modules.artifacts.router import (
    _require_human_artifact_operator,
    _concealed,
    get_artifact_authorization_context,
    get_artifact_operator_authority,
    get_artifact_recovery_authority,
    get_artifact_recovery_port,
    router,
)
from app.modules.artifacts.schemas import (
    ArtifactAuthorityDeniedError,
)
from app.modules.artifacts.api.operator_authority import ArtifactOperatorAuthorizationEvidence
from app.modules.authorization.catalogue import ACTION_BY_ID
from app.core.config import Settings
from tests.test_artifact_recovery import (
    _AllowRecoveryAuthority,
    _DenyRecoveryAuthority,
    _context,
    _exhausted_job,
    _settings,
    recovery_database_env,  # noqa: F401 - imported pytest fixture
)


EXPECTED = {
    ("GET", "/api/v1/operator/artifacts/bindings"),
    ("GET", "/api/v1/operator/artifacts/contents/{content_id}/replicas"),
    ("GET", "/api/v1/operator/artifacts/replicas/{replica_id}/receipts"),
    ("GET", "/api/v1/operator/artifacts/verification-jobs/{verification_job_id}"),
    ("POST", "/api/v1/operator/artifacts/verification-jobs/{verification_job_id}/retry"),
    ("GET", "/api/v1/operator/artifacts/recovery-attempts/{recovery_attempt_id}"),
    ("GET", "/api/v1/operator/artifacts/audit-events"),
    ("GET", "/api/v1/operator/artifacts/admission-usage"),
}


def test_operator_router_exposes_exact_hidden_surface() -> None:
    actual = {
        (method, f"/api/v1{route.path}")
        for route in router.routes
        if isinstance(route, APIRoute)
        for method in route.methods
        if route.path.startswith("/operator/artifacts")
    }
    assert actual == EXPECTED


def test_concealed_errors_do_not_expose_authority_or_existence() -> None:
    error = _concealed(RuntimeError("provider_object_ref=s3://secret"))
    assert error.status_code == 404
    assert error.detail == "Artifact resource not found"




def test_admission_usage_openapi_represents_unconfigured_limit() -> None:
    schema = create_app(Settings()).openapi()["components"]["schemas"][
        "ArtifactAdmissionUsageResponse"
    ]
    assert schema["properties"]["configured_limit_bytes"]["anyOf"] == [
        {"type": "integer"}, {"type": "null"},
    ]


class _AllowOperatorAuthority:
    async def authorize(self, *, facts, **_values: object) -> ArtifactOperatorAuthorizationEvidence:
        return ArtifactOperatorAuthorizationEvidence(
            action_id=facts.action_id,
            permission_id=ACTION_BY_ID[facts.action_id].permission_id.value,
            decision_id=new_record_id(),
        )


class _DenyOperatorAuthority:
    async def authorize(self, **_values: object):
        raise ArtifactAuthorityDeniedError("artifact Operator action denied")


class _ProjectOperatorAuthority(_AllowOperatorAuthority):
    def __init__(self, project_id: str) -> None:
        self._project_id = UUID(project_id)

    async def authorize(self, *, facts, **values: object) -> ArtifactOperatorAuthorizationEvidence:
        if facts.project_ids != (self._project_id,):
            raise ArtifactAuthorityDeniedError("project scope is not authorized")
        return await super().authorize(facts=facts, **values)


class _ProjectRecoveryAuthority(_AllowRecoveryAuthority):
    def __init__(self, project_id: str) -> None:
        self._project_id = UUID(project_id)

    async def authorize(self, *, facts, **values: object):
        if facts.project_id != self._project_id:
            raise ArtifactAuthorityDeniedError("project scope is not authorized")
        return await super().authorize(facts=facts, **values)


def _retry_payload(project_id: str, task_id: str, submission_id: str | None,
                   reason: str, idempotency_key: str, source_job_version: int) -> dict:
    """Build the shared operator retry contract for success and denial probes."""
    payload = {
        "project_id": project_id, "task_id": task_id, "reason": reason,
        "client_idempotency_key": idempotency_key,
        "expected_source_job_cas_version": source_job_version,
    }
    if submission_id is not None:
        payload["submission_id"] = submission_id
    return payload


async def _assert_operator_concealment(
    app, client: AsyncClient, *, content_id: str, source_job_id: str,
    project_id: str, task_id: str, submission_id: str | None, source_job_cas_version: int,
) -> None:
    app.dependency_overrides[get_artifact_operator_authority] = lambda: (
        _ProjectOperatorAuthority(str(uuid4()))
    )
    cross_project = await client.get(
        f"/api/v1/operator/artifacts/contents/{content_id}/replicas"
    )
    missing = await client.get(
        f"/api/v1/operator/artifacts/contents/{uuid4()}/replicas"
    )
    assert cross_project.status_code == missing.status_code == 404
    assert cross_project.json()["error"]["message"] == missing.json()["error"]["message"]
    assert cross_project.json()["error"]["code"] == missing.json()["error"]["code"]

    app.dependency_overrides[get_artifact_operator_authority] = _DenyOperatorAuthority
    concealed = await client.get(
        f"/api/v1/operator/artifacts/contents/{content_id}/replicas"
    )
    assert concealed.status_code == 404
    assert content_id not in concealed.text

    app.dependency_overrides[get_artifact_recovery_authority] = lambda: (
        _ProjectRecoveryAuthority(str(uuid4()))
    )
    cross_project_retry = await client.post(
        f"/api/v1/operator/artifacts/verification-jobs/{source_job_id}/retry",
        json=_retry_payload(project_id, task_id, submission_id, "cross-project probe",
                            "cross-project-probe", source_job_cas_version),
    )
    denied_retry = await client.post(
        f"/api/v1/operator/artifacts/verification-jobs/{uuid4()}/retry",
        json=_retry_payload(project_id, task_id, None, "probe", "denied-probe", 0),
    )
    assert cross_project_retry.status_code == denied_retry.status_code == 404
    assert cross_project_retry.json()["error"]["message"] == denied_retry.json()["error"]["message"]


@pytest.mark.asyncio
async def test_real_http_operator_path_returns_redacted_lineage_and_recovery(
    recovery_database_env: str,  # noqa: F811
    tmp_path,
) -> None:
    engine = create_async_engine(recovery_database_env)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    bootstrap = None
    try:
        async with factory() as session:
            context = _context()
            settings = _settings(tmp_path)
            (
                project_id,
                task_id,
                submission_id,
                source_job,
                _orchestrator,
                bootstrap,
            ) = await _exhausted_job(session, settings, tmp_path, context)
            assert {scope_type for scope_type, _band in artifact_admission_metrics.snapshot()} == {
                "deployment",
                "project",
                "producer",
                "task",
            }
            attempt = await session.get(ArtifactPutAttempt, source_job.originating_put_attempt_id)
            assert attempt is not None and attempt.replica_id is not None
            attempt_id = attempt.id
            attempt_sha256 = attempt.sha256
            attempt_byte_count = attempt.byte_count
            replica = await session.get(ArtifactReplica, attempt.replica_id)
            assert replica is not None
            replica_id = replica.id
            content_id = replica.content_id
            source_job_id = source_job.id
            source_job_cas_version = source_job.cas_version
            binding_id = "00000000-0000-7000-8000-000000000101"
            second_binding_id = "00000000-0000-7000-8000-000000000102"
            observation_receipt_id = "00000000-0000-7000-8000-000000000201"
            verification_receipt_id = "00000000-0000-7000-8000-000000000202"
            app = create_app(settings)

            async def session_override():
                try:
                    yield session
                finally:
                    if session.in_transaction():
                        await session.rollback()

            async def context_override():
                return context

            app.dependency_overrides[get_db_session] = session_override
            app.dependency_overrides[_require_human_artifact_operator] = lambda: None
            app.dependency_overrides[get_artifact_authorization_context] = context_override
            app.dependency_overrides[get_artifact_operator_authority] = _AllowOperatorAuthority
            app.dependency_overrides[get_artifact_recovery_authority] = _AllowRecoveryAuthority

            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                unbound_replicas = await client.get(
                    f"/api/v1/operator/artifacts/contents/{content_id}/replicas"
                )
                unbound_job = await client.get(
                    f"/api/v1/operator/artifacts/verification-jobs/{source_job_id}"
                )
                assert unbound_replicas.status_code == unbound_job.status_code == 200
                session.add_all(
                    [
                        *(ArtifactBinding(
                            id=item_id,
                            content_id=content_id,
                            project_id=project_id,
                            resource_type="task",
                            resource_id=task_id,
                            logical_role=role,
                            scope_version=1,
                            actor_id=str(context.actor_profile_id),
                            attribution_type="human",
                        ) for item_id, role in ((binding_id, "submission"), (second_binding_id, "diagnostic"))),
                        ArtifactPutObservationReceipt(
                            id=observation_receipt_id,
                            put_attempt_id=attempt_id,
                            execution_generation=99,
                            outcome="conflict",
                            expected_sha256=attempt_sha256,
                            expected_byte_count=attempt_byte_count,
                        ),
                        ArtifactVerificationReceipt(
                            id=verification_receipt_id,
                            verification_job_id=source_job_id,
                            execution_generation=99,
                            outcome="conflict",
                        ),
                    ]
                )
                await session.commit()
                binding = await client.get(
                    "/api/v1/operator/artifacts/bindings",
                    params={"resource_type": "task", "resource_id": task_id, "limit": 1},
                )
                assert binding.status_code == 200
                assert binding.json()["items"][0]["id"] == binding_id
                assert binding.json()["next_cursor"] == binding_id
                assert binding.json()["items"][0]["content_id"] == content_id
                next_binding = await client.get(
                    "/api/v1/operator/artifacts/bindings",
                    params={
                        "resource_type": "task",
                        "resource_id": task_id,
                        "cursor": binding_id,
                        "limit": 1,
                    },
                )
                assert next_binding.json()["items"][0]["id"] == second_binding_id
                final_binding_page = await client.get(
                    "/api/v1/operator/artifacts/bindings",
                    params={
                        "resource_type": "task",
                        "resource_id": task_id,
                        "cursor": second_binding_id,
                        "limit": 1,
                    },
                )
                assert final_binding_page.status_code == 200
                assert final_binding_page.json() == {"items": [], "next_cursor": None}

                replicas = await client.get(
                    f"/api/v1/operator/artifacts/contents/{content_id}/replicas"
                )
                assert replicas.status_code == 200
                replica_payload = replicas.json()["items"][0]
                assert replica_payload["id"] == replica_id
                assert "provider_object_ref" not in replica_payload
                assert "provider_profile" not in replica_payload

                receipts = await client.get(
                    f"/api/v1/operator/artifacts/replicas/{replica_id}/receipts",
                    params={"limit": 1},
                )
                assert receipts.status_code == 200
                assert "request_digest" not in receipts.text
                assert "idempotency_key" not in receipts.text
                receipt_types = [receipts.json()["items"][0]["receipt_type"]]
                receipt_cursor = receipts.json()["next_cursor"]
                while receipt_cursor is not None:
                    receipt_page = await client.get(
                        f"/api/v1/operator/artifacts/replicas/{replica_id}/receipts",
                        params={"limit": 1, "cursor": receipt_cursor},
                    )
                    assert receipt_page.status_code == 200, receipt_page.text
                    receipt_types.extend(
                        item["receipt_type"] for item in receipt_page.json()["items"]
                    )
                    receipt_cursor = receipt_page.json().get("next_cursor")
                assert receipt_types == ["put", "put_observation", "verification"]
                for link, bad_cursor in (
                    (f"/api/v1/operator/artifacts/contents/{content_id}/replicas", "not-a-record-id"),
                    (f"/api/v1/operator/artifacts/replicas/{replica_id}/receipts", "invalid"),
                    (f"/api/v1/operator/artifacts/replicas/{replica_id}/receipts", "put:not-a-record-id"),
                ):
                    malformed = await client.get(link, params={"cursor": bad_cursor})
                    assert malformed.status_code == 422, malformed.text
                    error = malformed.json()["error"]
                    assert error["violations"] == [{
                        "path": ["query", "cursor"], "code": "invalid_cursor", "message": error["message"],
                    }]
                    assert bad_cursor not in error["message"]
                for receipt_id in (observation_receipt_id, verification_receipt_id):
                    receipt_audit = await client.get(
                        "/api/v1/operator/artifacts/audit-events",
                        params={
                            "resource_type": "artifact_receipt",
                            "resource_id": receipt_id,
                        },
                    )
                    assert receipt_audit.status_code == 200
                    assert receipt_audit.json()["items"] == []

                job = await client.get(
                    f"/api/v1/operator/artifacts/verification-jobs/{source_job_id}"
                )
                assert job.status_code == 200
                assert job.json()["status"] == "provider_unavailable"

                app.dependency_overrides[get_artifact_recovery_authority] = (
                    _DenyRecoveryAuthority
                )
                denied_before_create = await client.post(
                    f"/api/v1/operator/artifacts/verification-jobs/{source_job_id}/retry",
                    json=_retry_payload(project_id, task_id, submission_id, "authority race",
                                        "authority-race", source_job_cas_version),
                )
                assert denied_before_create.status_code == 404
                app.dependency_overrides[get_artifact_recovery_authority] = _AllowRecoveryAuthority
                stale_source = await client.post(
                    f"/api/v1/operator/artifacts/verification-jobs/{source_job_id}/retry",
                    json=_retry_payload(project_id, task_id, submission_id, "stale source fence",
                                        "stale-source", source_job_cas_version + 1),
                )
                assert stale_source.status_code == 409

                retry_payload = _retry_payload(
                    project_id, task_id, submission_id, "provider remained unavailable",
                    "operator-http-retry", source_job_cas_version)
                retry = await client.post(
                    f"/api/v1/operator/artifacts/verification-jobs/{source_job_id}/retry",
                    json=retry_payload,
                )
                assert retry.status_code == 202, retry.text
                recovery_id = retry.json()["recovery_attempt_id"]
                retry_job_id = retry.json()["retry_verification_job_id"]
                replay = await client.post(
                    f"/api/v1/operator/artifacts/verification-jobs/{source_job_id}/retry",
                    json=retry_payload,
                )
                assert replay.status_code == 202
                assert replay.json()["replayed"] is True
                assert replay.json()["recovery_attempt_id"] == recovery_id
                altered = await client.post(
                    f"/api/v1/operator/artifacts/verification-jobs/{source_job_id}/retry",
                    json=_retry_payload(project_id, task_id, submission_id, "altered replay",
                                        "operator-http-retry", source_job_cas_version),
                )
                assert altered.status_code == 409
                ineligible = await client.post(
                    f"/api/v1/operator/artifacts/verification-jobs/{retry_job_id}/retry",
                    json=_retry_payload(project_id, task_id, submission_id,
                                        "pending retry is ineligible", "ineligible-retry", 0),
                )
                assert ineligible.status_code == 422

                recovery = await client.get(
                    f"/api/v1/operator/artifacts/recovery-attempts/{recovery_id}"
                )
                assert recovery.status_code == 200
                assert recovery.json()["source_verification_job_id"] == source_job_id

                audit = await client.get(
                    "/api/v1/operator/artifacts/audit-events",
                    params={
                        "resource_type": "artifact_recovery_attempt",
                        "resource_id": recovery_id,
                    },
                )
                assert audit.status_code == 200
                assert audit.json()["items"][0]["event_type"] == "ArtifactRecoveryInitiated"

                usage = await client.get(
                    "/api/v1/operator/artifacts/admission-usage",
                    params={"project_id": project_id, "task_id": task_id, "limit": 1},
                )
                assert usage.status_code == 200
                assert usage.json()["items"]
                for item in usage.json()["items"]:
                    assert {
                        "unbound_ready_count": item["unbound_ready_count"],
                        "unbound_ready_bytes": item["unbound_ready_bytes"],
                        "stale_count": item["stale_count"],
                        "stale_bytes": item["stale_bytes"],
                    } == {
                        "unbound_ready_count": 0,
                        "unbound_ready_bytes": 0,
                        "stale_count": 0,
                        "stale_bytes": 0,
                    }
                assert "producer_ref" not in usage.text
                usage_types = [usage.json()["items"][0]["scope_type"]]
                usage_cursor = usage.json()["next_cursor"]
                while usage_cursor is not None:
                    usage_page = await client.get(
                        "/api/v1/operator/artifacts/admission-usage",
                        params={
                            "project_id": project_id,
                            "task_id": task_id,
                            "limit": 1,
                            "cursor": usage_cursor,
                        },
                    )
                    usage_types.extend(item["scope_type"] for item in usage_page.json()["items"])
                    usage_cursor = usage_page.json()["next_cursor"]
                assert usage_types == ["deployment", "project", "task"]
                invalid_cursor = await client.get(
                    "/api/v1/operator/artifacts/admission-usage",
                    params={"project_id": project_id, "cursor": "invalid"},
                )
                assert invalid_cursor.status_code == 422
                missing_project_usage = await client.get(
                    "/api/v1/operator/artifacts/admission-usage",
                    params={"project_id": str(uuid4())},
                )
                wrong_project_usage = await client.get(
                    "/api/v1/operator/artifacts/admission-usage",
                    params={"project_id": str(uuid4()), "task_id": task_id},
                )
                assert missing_project_usage.status_code == wrong_project_usage.status_code == 404
                assert (
                    missing_project_usage.json()["error"]["message"] == wrong_project_usage.json()["error"]["message"]
                )

                deferred_review_lookup = await client.get(
                    "/api/v1/operator/artifacts/bindings",
                    params={"resource_type": "review", "resource_id": str(uuid4())},
                )
                assert deferred_review_lookup.status_code == 422

                readiness = await client.get("/api/v1/operator/artifacts/readiness")
                assert readiness.status_code == 404

                await _assert_operator_concealment(
                    app, client, content_id=content_id, source_job_id=source_job_id,
                    project_id=project_id, task_id=task_id,
                    submission_id=submission_id,
                    source_job_cas_version=source_job_cas_version,
                )
    finally:
        if bootstrap is not None:
            bootstrap.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_retry_database_failure_is_bounded_unavailability() -> None:
    class _FailingRecovery:
        async def retry_verification(self, _request):
            raise SQLAlchemyError("injected persistence failure")

    app = create_app(Settings())
    session = AsyncMock()
    app.dependency_overrides[get_db_session] = lambda: session
    app.dependency_overrides[_require_human_artifact_operator] = lambda: None
    app.dependency_overrides[get_artifact_authorization_context] = _context
    app.dependency_overrides[get_artifact_recovery_authority] = _AllowRecoveryAuthority
    app.dependency_overrides[get_artifact_recovery_port] = _FailingRecovery
    async with AsyncClient(
        transport=ASGITransport(app=app, raise_app_exceptions=False),
        base_url="http://workstream.test",
    ) as client:
        response = await client.post(
            f"/api/v1/operator/artifacts/verification-jobs/{uuid4()}/retry",
            json=_retry_payload(str(uuid4()), str(uuid4()), None, "retry", "fault-probe", 0),
        )
    assert response.status_code == 503, response.text
    assert "injected persistence failure" not in response.text
    session.rollback.assert_awaited_once()
