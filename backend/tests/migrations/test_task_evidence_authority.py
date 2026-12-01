"""Add exact task read evidence pairs without rewriting previous authority."""
import asyncio

import asyncpg
import pytest

from tests.migrations.test_task_queue_authority import insert, CONSTRAINT

pytestmark = pytest.mark.postgres_schema_contract
PAIRS = (("audit.task.evidence.read", "audit.read"),)


def test_evidence_migration_exact_pair(isolated_database_env, migration_lock, remove_guard=False):
    with migration_lock():
        async def probe():
            connection = await asyncpg.connect(isolated_database_env.replace("+asyncpg", ""))
            try:
                if remove_guard:
                    await connection.execute(f"alter table audit_events drop constraint {CONSTRAINT}")
                for action,permission in PAIRS:
                    for allowed in (False,True):
                        assert await insert(connection, action, permission, allowed=allowed)
                        with pytest.raises(asyncpg.CheckViolationError) as error:
                            await insert(connection, action, "project.read", allowed=allowed)
                        assert error.value.constraint_name == CONSTRAINT
            finally:
                await connection.close()
        if remove_guard:
            with pytest.raises(pytest.fail.Exception, match="DID NOT RAISE"):
                asyncio.run(probe())
        else:
            asyncio.run(probe())


def test_evidence_constraint_probe(isolated_database_env, migration_lock):
    test_evidence_migration_exact_pair(isolated_database_env, migration_lock, remove_guard=True)
