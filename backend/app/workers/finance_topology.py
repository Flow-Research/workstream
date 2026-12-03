"""Validate the dedicated artifact-independent Finance Celery worker profile."""

from __future__ import annotations

import os

from celery.concurrency import get_implementation
from celery.concurrency.prefork import TaskPool
from celery.exceptions import WorkerShutdown
from celery.signals import worker_init
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import PRODUCTION_LIKE_ENVIRONMENTS, get_settings
from app.db.schema import verify_schema_readiness
from app.workers.async_runner import run_async_task

FINANCE_QUEUE = "workstream.finance"
FINANCE_DELIVERY_TASK = "workstream.finance.deliver_event"
FINANCE_SCAN_TASK = "workstream.finance.scan_pending"
FINANCE_RECOVER_TASK = "workstream.finance.recover_obligations"
FINANCE_DELIVERY_LEASE_SECONDS = 300
FINANCE_HANDLER_TIMEOUT_SECONDS = 240
FINANCE_HARD_LIMIT_SECONDS = 360
FINANCE_SHUTDOWN_GRACE_SECONDS = 420

_validated_finance_parent: int | None = None


async def _verify_database_schema(database_url: str) -> None:
    """Verify Alembic head readiness on a disposable pre-fork connection."""
    engine = create_async_engine(database_url, pool_pre_ping=True)
    try:
        async with engine.connect() as connection:
            await verify_schema_readiness(connection)
    finally:
        await engine.dispose()


def verify_worker_schema_readiness() -> None:
    """Fail closed before worker/beat startup if database schema is not at shipped head."""
    settings = get_settings()
    database_url = settings.database_url
    if not database_url:
        if settings.environment in PRODUCTION_LIKE_ENVIRONMENTS:
            raise WorkerShutdown("database URL is required for schema readiness")
        return
    try:
        run_async_task(lambda: _verify_database_schema(database_url))
    except Exception as exc:
        raise WorkerShutdown("database schema readiness check failed") from exc


@worker_init.connect
def validate_finance_worker(sender, **_kwargs) -> None:
    """Enforce exact queue/pool separation between general and finance worker profiles."""
    global _validated_finance_parent
    _validated_finance_parent = None
    profile = get_settings().worker_profile
    actual_queues = set(sender.app.amqp.queues.consume_from)
    if profile == "finance":
        if actual_queues != {FINANCE_QUEUE}:
            raise WorkerShutdown("Finance worker must consume only workstream.finance")
        pool = sender.pool_cls
        if isinstance(pool, str):
            pool = get_implementation(pool)
        if pool is not TaskPool or sender.app.conf.task_always_eager:
            raise WorkerShutdown("Finance worker requires a non-eager prefork pool")
        verify_worker_schema_readiness()
        _validated_finance_parent = os.getpid()
        return
    if FINANCE_QUEUE in actual_queues:
        raise WorkerShutdown("General worker cannot consume workstream.finance")
    verify_worker_schema_readiness()


def require_finance_worker(task, *, require_hard_limit: bool = True) -> None:
    """Reject direct, eager, wrong-profile, or unbounded Finance task execution."""
    if (
        get_settings().worker_profile != "finance"
        or _validated_finance_parent is None
        or os.getppid() != _validated_finance_parent
        or task.app.conf.task_always_eager
        or task.request.is_eager
        or task.request.called_directly
    ):
        raise RuntimeError("Finance delivery requires a validated finance-profile prefork worker")
    if not require_hard_limit:
        return
    message_limit = (task.request.timelimit or (None, None))[0]
    if (
        type(task.time_limit) is not int
        or task.time_limit != FINANCE_HARD_LIMIT_SECONDS
        or (
            message_limit is not None
            and (type(message_limit) is not int or message_limit != FINANCE_HARD_LIMIT_SECONDS)
        )
    ):
        raise RuntimeError("Finance delivery requires a bounded 360-second hard time limit")
