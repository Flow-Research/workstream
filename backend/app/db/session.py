"""Async SQLAlchemy engine and session management."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.core.config import get_settings
from app.db import models  # noqa: F401 — register the complete runtime FK graph

_engine: AsyncEngine | None = None
_session_factory: async_sessionmaker[AsyncSession] | None = None
_persistent_worker_loops: set[int] = set()
_worker_engines: dict[tuple[int, str], tuple[AsyncEngine, async_sessionmaker[AsyncSession]]] = {}

WORKER_DB_POOL_SIZE = 3
WORKER_DB_MAX_OVERFLOW = 2


def create_configured_async_engine(
    database_url: object,
    *,
    pool_size: int | None = None,
    max_overflow: int | None = None,
) -> AsyncEngine:
    """Create an async SQLAlchemy engine with Workstream pool and timeout defaults."""
    settings = get_settings()
    kwargs: dict[str, object] = {
        "pool_pre_ping": True,
        "pool_recycle": settings.db_pool_recycle_seconds,
    }
    if str(database_url).startswith("postgresql+asyncpg"):
        kwargs["pool_size"] = settings.db_pool_size if pool_size is None else pool_size
        kwargs["max_overflow"] = (
            settings.db_max_overflow if max_overflow is None else max_overflow
        )
        kwargs["pool_timeout"] = settings.db_pool_timeout_seconds
        if settings.environment != "test":
            kwargs["connect_args"] = {
                "command_timeout": settings.db_command_timeout_seconds,
                "server_settings": {
                    "statement_timeout": str(settings.db_statement_timeout_ms),
                },
            }
    return create_async_engine(database_url, **kwargs)


def register_persistent_worker_loop(loop: asyncio.AbstractEventLoop) -> None:
    """Mark a worker-process event loop as eligible to reuse pooled AsyncEngines."""
    _persistent_worker_loops.add(id(loop))


async def dispose_persistent_worker_engines(loop: asyncio.AbstractEventLoop) -> None:
    """Dispose all pooled worker AsyncEngines owned by the given event loop."""
    loop_id = id(loop)
    _persistent_worker_loops.discard(loop_id)
    keys = [key for key in _worker_engines if key[0] == loop_id]
    for key in keys:
        engine, _ = _worker_engines.pop(key)
        await engine.dispose()


@asynccontextmanager
async def worker_session_factory(
    database_url: object | None = None,
    *,
    engine_factory=None,
    sessionmaker_factory=None,
) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    """Yield a worker-process pooled session factory (or short-lived factory outside persistent loops)."""
    url = database_url if database_url is not None else get_database_url()
    if engine_factory is not None or sessionmaker_factory is not None:
        make_engine = engine_factory or (
            lambda u, **_kw: create_configured_async_engine(
                u, pool_size=WORKER_DB_POOL_SIZE, max_overflow=WORKER_DB_MAX_OVERFLOW
            )
        )
        make_session = sessionmaker_factory or async_sessionmaker
        engine = make_engine(url, pool_pre_ping=True)
        try:
            yield make_session(engine, expire_on_commit=False)
        finally:
            await engine.dispose()
        return
    loop_id = id(asyncio.get_running_loop())
    if loop_id in _persistent_worker_loops:
        key = (loop_id, str(url))
        cached = _worker_engines.get(key)
        if cached is None:
            engine = create_configured_async_engine(
                url,
                pool_size=WORKER_DB_POOL_SIZE,
                max_overflow=WORKER_DB_MAX_OVERFLOW,
            )
            factory = async_sessionmaker(engine, expire_on_commit=False)
            cached = (engine, factory)
            _worker_engines[key] = cached
        yield cached[1]
        return
    engine = create_configured_async_engine(
        url,
        pool_size=WORKER_DB_POOL_SIZE,
        max_overflow=WORKER_DB_MAX_OVERFLOW,
    )
    try:
        yield async_sessionmaker(engine, expire_on_commit=False)
    finally:
        await engine.dispose()


def get_database_url() -> str:
    """Return the configured database URL.

    Returns:
        Async SQLAlchemy database URL.

    Raises:
        RuntimeError: If ``WORKSTREAM_DATABASE_URL`` is not configured.
    """
    database_url = get_settings().database_url
    if not database_url:
        raise RuntimeError("WORKSTREAM_DATABASE_URL must be set before database access")
    return database_url


def get_engine() -> AsyncEngine:
    """Return the process-wide async SQLAlchemy engine.

    Returns:
        Lazily initialized async engine.
    """
    global _engine
    if _engine is None:
        _engine = create_configured_async_engine(get_database_url())
    return _engine


def get_session_factory() -> async_sessionmaker[AsyncSession]:
    """Return the process-wide async session factory.

    Returns:
        Lazily initialized async session factory.
    """
    global _session_factory
    if _session_factory is None:
        _session_factory = async_sessionmaker(get_engine(), expire_on_commit=False)
    return _session_factory


async def get_db_session() -> AsyncIterator[AsyncSession]:
    """Yield a database session for a FastAPI request.

    Yields:
        Async SQLAlchemy session.
    """
    async with get_session_factory()() as session:
        yield session


async def dispose_engine() -> None:
    """Dispose cached database resources and reset lazy singletons."""
    global _engine, _session_factory
    if _engine is not None:
        await _engine.dispose()
    _engine = None
    _session_factory = None
