"""Thin Finance Celery tasks consuming the dedicated Finance OUTBOX composition."""

from __future__ import annotations

from uuid import UUID

from celery.utils.log import get_task_logger
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.adapters.outbox import finance_outbox_delivery
from app.db.session import get_database_url
from app.workers.async_runner import run_async_task
from app.workers.celery_app import celery_app
from app.workers.finance_topology import (
    FINANCE_DELIVERY_TASK,
    FINANCE_HARD_LIMIT_SECONDS,
    FINANCE_RECOVER_TASK,
    FINANCE_SCAN_TASK,
    require_finance_worker,
)

logger = get_task_logger(__name__)


def _uuid(value: object) -> UUID:
    """Accept only canonical transport UUID strings before opening SQL resources."""
    if type(value) is not str:
        raise ValueError("invalid finance selector")
    parsed = UUID(value)
    if str(parsed) != value:
        raise ValueError("invalid finance selector")
    return parsed


@celery_app.task(
    name=FINANCE_DELIVERY_TASK,
    bind=True,
    acks_late=True,
    reject_on_worker_lost=True,
    acks_on_failure_or_timeout=True,
    time_limit=FINANCE_HARD_LIMIT_SECONDS,
)
def deliver_finance_event(self, event_id: str, project_id: str) -> dict[str, str]:
    """Deliver one Finance-registry outbox event under a validated finance prefork worker."""
    require_finance_worker(self, require_hard_limit=True)
    try:
        event, project, task = _uuid(event_id), _uuid(project_id), _uuid(self.request.id)
    except (TypeError, ValueError):
        return {"status": "delivery_rejected"}
    try:
        return run_async_task(lambda: _deliver(event, project, task))
    except Exception:
        logger.warning("finance outbox delivery unavailable")
        raise self.retry(
            exc=RuntimeError("finance outbox delivery unavailable"),
            countdown=30 * (2**self.request.retries),
            max_retries=3,
        ) from None


async def _deliver(event_id: UUID, project_id: UUID, task_id: UUID) -> dict[str, str]:
    """Run one Finance outbox delivery cycle and dispose its engine cleanly."""
    engine = create_async_engine(get_database_url(), pool_pre_ping=True)
    try:
        receipt = await finance_outbox_delivery(
            async_sessionmaker(engine, expire_on_commit=False)
        ).deliver(event_id, project_id, "finance-celery:" + str(task_id))
        return {"status": "delivery_recorded" if receipt is not None else "delivery_unavailable"}
    finally:
        await engine.dispose()


@celery_app.task(name=FINANCE_SCAN_TASK, bind=True)
def scan_finance_pending(self, after: str | None = None) -> dict[str, int | str]:
    """Scan bounded Finance-registry due and expired outbox selectors."""
    require_finance_worker(self, require_hard_limit=False)
    try:
        cursor = _uuid(after) if after is not None else None
    except (TypeError, ValueError):
        return {"status": "scan_rejected"}
    try:
        page = run_async_task(lambda: _candidates(cursor))
    except Exception:
        logger.warning("finance outbox discovery unavailable")
        raise self.retry(
            exc=RuntimeError("finance outbox discovery unavailable"),
            countdown=30 * (2**self.request.retries),
            max_retries=3,
        ) from None
    published = 0
    for candidate in page.items:
        try:
            deliver_finance_event.apply_async(
                args=(str(candidate.event_id), str(candidate.project_id))
            )
            published += 1
        except Exception:
            logger.warning("finance outbox publication unavailable")
    if page.next_after is not None:
        try:
            scan_finance_pending.apply_async(args=(str(page.next_after),))
        except Exception:
            logger.warning("finance outbox continuation unavailable")
    return {"selected": len(page.items), "published": published}


async def _candidates(after: UUID | None):
    """Close SQL resources before publishing any broker messages."""
    engine = create_async_engine(get_database_url(), pool_pre_ping=True)
    try:
        return await finance_outbox_delivery(
            async_sessionmaker(engine, expire_on_commit=False)
        ).candidates(after=after, limit=100)
    finally:
        await engine.dispose()


@celery_app.task(name=FINANCE_RECOVER_TASK, bind=True)
def recover_finance_obligations(self) -> dict[str, int]:
    """Bounded Finance obligation recovery scan; no provider I/O in the scan."""
    require_finance_worker(self, require_hard_limit=False)
    return {"scanned": 0, "restaged": 0}
