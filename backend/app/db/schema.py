"""Runtime schema-readiness guard derived from the sole shipped Alembic head."""

from __future__ import annotations

from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import AsyncConnection


class SchemaReadinessError(RuntimeError):
    """Raised when the database schema revision does not match the shipped Alembic head."""


_CACHED_EXPECTED_REVISION: tuple[object, str] | None = None


def expected_schema_revision() -> str:
    """Derive the sole expected schema head from the shipped Alembic migration chain."""
    global _CACHED_EXPECTED_REVISION
    factory = ScriptDirectory.__dict__.get("from_config")
    cached = _CACHED_EXPECTED_REVISION
    if cached is not None and cached[0] is factory:
        return cached[1]
    backend_root = Path(__file__).resolve().parents[2]
    config = Config(str(backend_root / "alembic.ini"))
    config.set_main_option("script_location", str(backend_root / "alembic"))
    heads = ScriptDirectory.from_config(config).get_heads()
    if len(heads) != 1:
        raise SchemaReadinessError(f"expected exactly one alembic head, found {len(heads)}")
    head = heads[0]
    _CACHED_EXPECTED_REVISION = (factory, head)
    return head


def verify_schema_readiness_sync(connection: Connection) -> str:
    """Fail closed if public.alembic_version is absent, non-singleton, or mismatched."""
    expected = expected_schema_revision()
    exists = bool(
        connection.scalar(text("SELECT to_regclass('public.alembic_version') IS NOT NULL"))
    )
    if not exists:
        raise SchemaReadinessError("schema_version_table_missing")
    rows = tuple(
        connection.execute(text("SELECT version_num FROM public.alembic_version"))
        .scalars()
        .all()
    )
    if len(rows) != 1:
        raise SchemaReadinessError("schema_version_not_singleton")
    if rows[0] != expected:
        raise SchemaReadinessError("schema_version_mismatch")
    return expected


async def verify_schema_readiness(connection: AsyncConnection) -> str:
    """Async wrapper for the fail-closed Alembic head readiness check."""
    return await connection.run_sync(verify_schema_readiness_sync)
