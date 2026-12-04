"""Durable delivery of deterministic setup policies; no agent or document ports."""

from uuid import UUID

from celery.utils.log import get_task_logger
from sqlalchemy.ext.asyncio import (
    async_sessionmaker,
    async_sessionmaker as _default_async_sessionmaker,
    create_async_engine,
    create_async_engine as _default_create_async_engine,
)
from app.db.session import get_database_url, worker_session_factory

from app.adapters.auth import post_policy_service_authority
from app.adapters.projects import (
    dispatch_post_policy_derivation_after_commit,
    pending_post_policy_approvals,
    project_post_policy_delivery_port,
)
from app.modules.projects.api.post_policy import PostPolicyDelivery
from app.workers.async_runner import run_async_task
from app.workers.celery_app import celery_app

POST_POLICY_SCAN_PAGE_SIZE = 100
logger = get_task_logger(__name__)


@celery_app.task(
    name="workstream.project_setup.derive_post_policy",
    bind=True,
    acks_late=True,
    reject_on_worker_lost=True,
)
def derive_post_policy(self, approval_operation_id):
    """Fence the actual broker task identity and retry bounded infrastructure failures."""
    try:
        delivery = PostPolicyDelivery(
            approval_operation_id=approval_operation_id,
            task_id=self.request.id,
        )
    except (TypeError, ValueError):
        return {"status": "delivery_rejected"}
    outcome = run_async_task(lambda: _derive(delivery))
    if outcome["status"] == "derivation_unavailable":
        raise self.retry(
            exc=RuntimeError("post-policy derivation unavailable"),
            countdown=30 * (2**self.request.retries),
            max_retries=3,
        )
    return outcome


async def _derive(delivery: PostPolicyDelivery) -> dict:
    """Own SQL resources while the PROJECTS port owns authority and policy writes."""
    try:
        engine_override = (
            create_async_engine
            if create_async_engine is not _default_create_async_engine
            else None
        )
        session_override = (
            async_sessionmaker
            if async_sessionmaker is not _default_async_sessionmaker
            else None
        )
        async with worker_session_factory(
            get_database_url(),
            engine_factory=engine_override,
            sessionmaker_factory=session_override,
        ) as session_factory:
            return await project_post_policy_delivery_port(
                session_factory,
                authority=post_policy_service_authority,
            ).run(delivery)
    except Exception:
        logger.warning("post-policy derivation unavailable")
        return {"status": "derivation_unavailable"}


@celery_app.task(
    name="workstream.project_setup.scan_post_policy_approvals",
    bind=True,
    soft_time_limit=120,
    time_limit=180,
)
def scan_post_policy_approvals(self, after=None):
    """Continue a stable keyset page even when earlier candidates cannot derive."""
    try:
        cursor = UUID(after) if after is not None else None
    except (TypeError, ValueError):
        return {"status": "scan_rejected"}
    try:
        result = run_async_task(lambda: _scan(cursor))
        if result["next_after"] is not None:
            scan_post_policy_approvals.apply_async(args=(result["next_after"],))
        return result
    except Exception as exc:
        logger.warning("post-policy recovery scan unavailable")
        raise self.retry(
            exc=RuntimeError("post-policy scan unavailable"),
            countdown=30 * (2**self.request.retries),
            max_retries=3,
        ) from exc


async def _scan(after: UUID | None) -> dict:
    """Release metadata reads before broker calls; failed publication stays pending."""
    async with worker_session_factory(get_database_url()) as session_factory:
        candidates = await pending_post_policy_approvals(
            session_factory,
            after=after,
            limit=POST_POLICY_SCAN_PAGE_SIZE,
        )
        published = 0
        for approval_id in candidates:
            published += bool(await dispatch_post_policy_derivation_after_commit(approval_id))
        return {
            "selected": len(candidates),
            "published": published,
            "next_after": str(candidates[-1])
            if len(candidates) == POST_POLICY_SCAN_PAGE_SIZE
            else None,
        }
