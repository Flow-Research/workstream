"""Durable periodic expiry for human review leases and reviewer preferences."""

from __future__ import annotations

from celery.utils.log import get_task_logger

from app.adapters.reviews import expire_due_review_work
from app.db.session import get_database_url, worker_session_factory
from app.workers.async_runner import run_async_task
from app.workers.celery_app import REVIEW_EXPIRY_SCAN_TASK, celery_app

logger = get_task_logger(__name__)


async def _expire_reviews() -> dict[str, int]:
    async with worker_session_factory(get_database_url()) as session_factory:
        async with session_factory() as session:
            async with session.begin():
                return await expire_due_review_work(session)


@celery_app.task(
    name=REVIEW_EXPIRY_SCAN_TASK,
    bind=True,
    soft_time_limit=120,
    time_limit=180,
)
def expire_review_leases_and_preferences(self) -> dict[str, int]:
    """Expire overdue active review leases and preference windows."""
    try:
        return run_async_task(_expire_reviews)
    except Exception:
        logger.warning("review expiry scan unavailable")
        raise self.retry(
            exc=RuntimeError("review expiry scan unavailable"),
            countdown=30 * (2**self.request.retries),
            max_retries=3,
        ) from None
