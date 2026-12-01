"""Add exact task read evidence pairs without rewriting previous authority."""
import asyncio

import asyncpg
import pytest

from tests.migrations.test_task_queue_authority import insert, CONSTRAINT

pytestmark = pytest.mark.postgres_schema_contract
PAIRS = (
    ("task.read", "task.queue.read"),
    ("task.submission_requirements.read", "task.queue.read"),
    ("project.task.read", "project.task.manage"),
    ("project.task.submission_requirements.read", "project.task.manage"),
)


@pytest.mark.parametrize("remove_guard", [False, True])
def test_task_read_migration_exact_pairs(isolated_database_env, migration_lock, remove_guard):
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
