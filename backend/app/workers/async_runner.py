"""Shared async runner helpers for synchronous Celery task boundaries."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from concurrent.futures import ThreadPoolExecutor
from typing import TypeVar

from app.db.session import (
    dispose_persistent_worker_engines,
    register_persistent_worker_loop,
)

T = TypeVar("T")

_worker_loop: asyncio.AbstractEventLoop | None = None


def initialize_worker_async_runtime() -> None:
    """Create a persistent event loop for a prefork Celery worker process."""
    global _worker_loop
    if _worker_loop is not None and not _worker_loop.is_closed():
        return
    loop = asyncio.new_event_loop()
    register_persistent_worker_loop(loop)
    _worker_loop = loop


def shutdown_worker_async_runtime() -> None:
    """Dispose pooled worker AsyncEngines and close the persistent worker event loop."""
    global _worker_loop
    loop = _worker_loop
    _worker_loop = None
    if loop is None or loop.is_closed():
        return
    try:
        loop.run_until_complete(dispose_persistent_worker_engines(loop))
    finally:
        loop.close()


def run_async_task(coro_factory: Callable[[], Awaitable[T]]) -> T:
    """Run an async task body from a synchronous Celery task boundary.

    Prefork Celery workers reuse a process-scoped persistent event loop so
    database connection pools stay warm across tasks. Eager test execution
    can happen inside an async API request, so that case runs on a short-lived
    thread instead of nesting event loops.
    """
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        if _worker_loop is not None and not _worker_loop.is_closed():
            try:
                return _worker_loop.run_until_complete(coro_factory())
            finally:
                pending = asyncio.all_tasks(_worker_loop)
                if pending:
                    for task in pending:
                        task.cancel()
                    _worker_loop.run_until_complete(
                        asyncio.gather(*pending, return_exceptions=True)
                    )
        return asyncio.run(coro_factory())

    with ThreadPoolExecutor(max_workers=1) as executor:
        return executor.submit(lambda: asyncio.run(coro_factory())).result()
