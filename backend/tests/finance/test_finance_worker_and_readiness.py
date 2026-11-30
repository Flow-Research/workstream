"""Proof for the artifact-independent Finance worker profile and /ready endpoint."""

from __future__ import annotations

import os
from types import SimpleNamespace

import pytest
from celery.concurrency.prefork import TaskPool
from celery.concurrency.solo import TaskPool as SoloTaskPool
from celery.exceptions import WorkerShutdown
from httpx import ASGITransport, AsyncClient

from app.core.config import Settings, get_settings
from app.db.schema import SchemaReadinessError
from app.main import create_app
from app.workers import finance_topology
from app.workers.project_setup_topology import PROJECT_GUIDE_CONSUMER_MARKER


def _fake_sender(
    queues: set[str],
    *,
    pool_cls: object = TaskPool,
    eager: bool = False,
) -> object:
    return SimpleNamespace(
        pool_cls=pool_cls,
        app=SimpleNamespace(
            conf=SimpleNamespace(task_always_eager=eager),
            amqp=SimpleNamespace(queues=SimpleNamespace(consume_from=queues)),
        ),
    )


def test_finance_worker_profile_enforces_exact_queue_and_pool_isolation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Finance profile consumes only workstream.finance; general rejects it."""
    monkeypatch.setenv("WORKSTREAM_ENVIRONMENT", "development")
    monkeypatch.setenv("WORKSTREAM_DATABASE_URL", "")
    monkeypatch.setenv("WORKSTREAM_WORKER_PROFILE", "finance")
    get_settings.cache_clear()
    try:
        for bad_queues in ({"celery"}, {"workstream.outbox"}, {"workstream.finance", "celery"}):
            with pytest.raises(WorkerShutdown, match="only workstream.finance"):
                finance_topology.validate_finance_worker(_fake_sender(bad_queues))
        with pytest.raises(WorkerShutdown, match="non-eager prefork"):
            finance_topology.validate_finance_worker(
                _fake_sender({"workstream.finance"}, pool_cls=SoloTaskPool)
            )
        with pytest.raises(WorkerShutdown, match="non-eager prefork"):
            finance_topology.validate_finance_worker(
                _fake_sender({"workstream.finance"}, eager=True)
            )
        finance_topology.validate_finance_worker(_fake_sender({"workstream.finance"}))
        assert finance_topology._validated_finance_parent == os.getpid()

        monkeypatch.setenv("WORKSTREAM_ENVIRONMENT", "production")
        get_settings.cache_clear()
        with pytest.raises(WorkerShutdown, match="database URL is required"):
            finance_topology.validate_finance_worker(_fake_sender({"workstream.finance"}))

        monkeypatch.setenv("WORKSTREAM_ENVIRONMENT", "development")
        monkeypatch.setenv("WORKSTREAM_WORKER_PROFILE", "general")
        get_settings.cache_clear()
        with pytest.raises(WorkerShutdown, match="cannot consume workstream.finance"):
            finance_topology.validate_finance_worker(_fake_sender({"workstream.finance"}))
        finance_topology.validate_finance_worker(_fake_sender({"celery", "workstream.outbox"}))
        assert finance_topology._validated_finance_parent is None
    finally:
        finance_topology._validated_finance_parent = None
        get_settings.cache_clear()


def test_require_finance_worker_rejects_unvalidated_or_unbounded_calls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Finance tasks fail closed outside a validated finance prefork child."""
    monkeypatch.setenv("WORKSTREAM_WORKER_PROFILE", "finance")
    get_settings.cache_clear()
    monkeypatch.setattr(finance_topology, "_validated_finance_parent", os.getppid())
    try:
        good_task = SimpleNamespace(
            app=SimpleNamespace(conf=SimpleNamespace(task_always_eager=False)),
            request=SimpleNamespace(
                is_eager=False,
                called_directly=False,
                timelimit=(finance_topology.FINANCE_HARD_LIMIT_SECONDS, None),
            ),
            time_limit=finance_topology.FINANCE_HARD_LIMIT_SECONDS,
        )
        finance_topology.require_finance_worker(good_task, require_hard_limit=True)

        bad_direct = SimpleNamespace(
            app=good_task.app,
            request=SimpleNamespace(is_eager=False, called_directly=True, timelimit=None),
            time_limit=finance_topology.FINANCE_HARD_LIMIT_SECONDS,
        )
        with pytest.raises(RuntimeError, match="validated finance-profile prefork worker"):
            finance_topology.require_finance_worker(bad_direct)

        bad_limit = SimpleNamespace(
            app=good_task.app,
            request=SimpleNamespace(is_eager=False, called_directly=False, timelimit=(60, None)),
            time_limit=finance_topology.FINANCE_HARD_LIMIT_SECONDS,
        )
        with pytest.raises(RuntimeError, match="bounded 360-second hard time limit"):
            finance_topology.require_finance_worker(bad_limit, require_hard_limit=True)
        finance_topology.require_finance_worker(bad_limit, require_hard_limit=False)
    finally:
        finance_topology._validated_finance_parent = None
        get_settings.cache_clear()


def test_finance_profile_skips_artifact_runtime_and_guide_marker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Finance worker skips artifact startup/shutdown and omits the guide consumer marker."""
    monkeypatch.setenv("WORKSTREAM_WORKER_PROFILE", "finance")
    monkeypatch.setenv("WORKSTREAM_CELERY_BROKER_URL", "redis://localhost:6379/0")
    get_settings.cache_clear()
    from app.workers import celery_app as celery_module

    called: list[str] = []
    monkeypatch.setattr(
        celery_module,
        "run_async_task",
        lambda fn: called.append(getattr(fn, "__name__", "fn")),
    )
    monkeypatch.setattr(
        celery_module,
        "shutdown_artifact_internal_runtime",
        lambda: called.append("shutdown"),
    )
    try:
        celery_module.initialize_artifact_runtime_for_process()
        celery_module.shutdown_artifact_runtime_for_process()
        assert called == []

        app = celery_module.create_celery_app()
        assert getattr(app.conf, PROJECT_GUIDE_CONSUMER_MARKER, False) is False
        assert app.conf.task_routes[finance_topology.FINANCE_DELIVERY_TASK] == {
            "queue": finance_topology.FINANCE_QUEUE
        }
        assert app.conf.task_routes[finance_topology.FINANCE_SCAN_TASK] == {
            "queue": finance_topology.FINANCE_QUEUE
        }
        assert app.conf.task_routes[finance_topology.FINANCE_RECOVER_TASK] == {
            "queue": finance_topology.FINANCE_QUEUE
        }
        assert "finance-outbox-scan" in app.conf.beat_schedule
        assert "finance-obligation-recovery" in app.conf.beat_schedule
    finally:
        get_settings.cache_clear()


async def test_ready_endpoint_returns_503_without_database_or_sensitive_reason() -> None:
    """Public /ready fails closed with canonical service_unavailable and no secret leak."""
    app = create_app(Settings(database_url=None))
    schema = app.openapi()
    assert not schema["paths"]["/ready"]["get"].get("security")
    assert not schema["paths"]["/api/v1/ready"]["get"].get("security")

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        for path in ("/ready", "/api/v1/ready"):
            response = await client.get(path)
            assert response.status_code == 503
            body = response.json()
            assert body["error"]["code"] == "service_unavailable"
            assert body["error"]["retryable"] is True
            assert body["error"]["details"] == {}
            assert "alembic" not in response.text.lower()
            assert "postgres" not in response.text.lower()


async def test_ready_endpoint_and_lifespan_verify_real_postgresql_schema(
    postgres_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Real PostgreSQL readiness returns 200 at shipped head and 503 on schema mismatch."""
    from app import main as main_module
    from app.api.routes import health as health_routes
    from app.db import session as db_session_module

    monkeypatch.setenv("WORKSTREAM_DATABASE_URL", postgres_database_url)
    get_settings.cache_clear()
    try:
        finance_topology.verify_worker_schema_readiness()

        prod_bad_auth = create_app(
            Settings(
                environment="production",
                auth_provider="flow",
                database_url=postgres_database_url,
            )
        )
        async with AsyncClient(
            transport=ASGITransport(app=prod_bad_auth),
            base_url="http://testserver",
        ) as client:
            bad_auth_resp = await client.get("/api/v1/ready")
            assert bad_auth_resp.status_code == 503
            assert bad_auth_resp.json()["error"]["code"] == "service_unavailable"

        app = create_app(Settings(environment="development", database_url=postgres_database_url))
        async with app.router.lifespan_context(app):
            async with AsyncClient(
                transport=ASGITransport(app=app),
                base_url="http://testserver",
            ) as client:
                for path in ("/ready", "/api/v1/ready"):
                    ok_response = await client.get(path)
                    assert ok_response.status_code == 200
                    assert ok_response.json() == {"status": "ready"}

                async def _fail_schema(_conn):
                    raise SchemaReadinessError("schema_version_mismatch: secret-dsn-info")

                monkeypatch.setattr(health_routes, "verify_schema_readiness", _fail_schema)
                fail_response = await client.get("/api/v1/ready")
                assert fail_response.status_code == 503
                assert fail_response.json()["error"]["code"] == "service_unavailable"
                assert "secret-dsn-info" not in fail_response.text
                assert "schema_version_mismatch" not in fail_response.text

        monkeypatch.setattr(main_module, "verify_schema_readiness", _fail_schema)
        with pytest.raises(SchemaReadinessError):
            async with app.router.lifespan_context(app):
                pass

        monkeypatch.setattr(finance_topology, "verify_schema_readiness", _fail_schema)
        with pytest.raises(WorkerShutdown, match="database schema readiness check failed"):
            finance_topology.verify_worker_schema_readiness()
    finally:
        await db_session_module.dispose_engine()
        get_settings.cache_clear()
