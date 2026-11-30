"""Forward migration 0098_task_publication preserves locked screened tasks and history."""

import asyncio
from datetime import UTC, datetime
from uuid import UUID, uuid4

from alembic import command
import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.adapters.tasks import task_service
from app.core.config import get_settings
from app.core.identifiers import new_record_id
from app.db import session as db_session
from app.modules.tasks.models import AuditEvent, TaskCommandReceipt, WorkstreamTask
from app.modules.tasks.service import LOCKED_CONTEXT_REQUIRED_FIELDS, TaskService
from tests.conftest import _drop_test_database_schema
from tests.migration_fixtures import _config
from tests.test_tasks import (
    actor_id,
    admit_and_grant_project_submitter,
    auth_headers,
    complete_guide_payload,
    create_active_project,
    create_policy_bundle_for_guide,
    seed_active_guide_for_downstream_test,
    set_dev_actor,
    task_client as current_task_client,
    task_database_env as task_database_env,
)

pytestmark = pytest.mark.postgres_schema_contract


def _stamp_snapshot(task: WorkstreamTask) -> dict[str, object]:
    return {field: getattr(task, field) for field in LOCKED_CONTEXT_REQUIRED_FIELDS}


async def test_0098_task_publication_migrates_screened_tasks_and_preserves_locks(
    task_database_env, migration_lock, monkeypatch,
):
    """Upgrade from 0097_task_draft_edit to head and prove retained-lock publication."""
    await db_session.dispose_engine()
    with migration_lock():
        await _drop_test_database_schema(task_database_env)
        await asyncio.to_thread(command.upgrade, _config(), "0097_task_draft_edit")

    async for client in current_task_client.__wrapped__(task_database_env):
        project = (await create_active_project(client, slug="mig-pub-" + uuid4().hex))["id"]
        manager_id = await actor_id("project-manager-subject")

        created_ids: dict[str, str] = {}
        for label in ("screened", "ready", "unlocked"):
            response = await client.post(
                f"/api/v1/projects/{project}/tasks",
                headers=auth_headers(),
                json={
                    "title": f"Migration {label} task",
                    "description": f"Predecessor {label} task description",
                    "acceptance_criteria": "Exact migration custody",
                },
            )
            assert response.status_code == 201, response.text
            created_ids[label] = response.json()["id"]

        # Seed authentic 0097_task_draft_edit predecessor states, historical screen/release
        # receipts, and screen authorization audit evidence under live 0097 SQL guards.
        screen_receipt_id = new_record_id()
        release_receipt_id = new_record_id()
        screen_auth_audit_id = str(new_record_id())
        now = datetime.now(UTC)
        digest = "sha256:" + "a" * 64

        async with db_session.get_session_factory()() as session, session.begin():
            service = task_service(session, settings=get_settings())
            facts = await service._load_active_policy_context(project)
            stamps = TaskService._policy_stamps(facts)

            screened_row = await session.get(WorkstreamTask, created_ids["screened"])
            assert screened_row is not None
            for field, value in stamps.items():
                setattr(screened_row, field, value)
            screened_row.status = "screening"

            ready_row = await session.get(WorkstreamTask, created_ids["ready"])
            assert ready_row is not None
            for field, value in stamps.items():
                setattr(ready_row, field, value)
            ready_row.status = "screening"
            await session.flush()
            ready_row.status = "ready"
            await session.flush()

            session.add(TaskCommandReceipt(
                id=screen_receipt_id,
                actor_profile_id=UUID(manager_id),
                action_id="project.task.screen",
                idempotency_key=new_record_id(),
                task_id=UUID(created_ids["screened"]),
                request_digest=digest,
                status="committed",
                locked_context_hash=digest,
                response={"id": created_ids["screened"], "status": "screening"},
                committed_at=now,
            ))
            session.add(TaskCommandReceipt(
                id=release_receipt_id,
                actor_profile_id=UUID(manager_id),
                action_id="project.task.release",
                idempotency_key=new_record_id(),
                task_id=UUID(created_ids["ready"]),
                request_digest=digest,
                status="committed",
                locked_context_hash=digest,
                response={"id": created_ids["ready"], "status": "ready"},
                committed_at=now,
            ))
            await session.execute(
                text(
                    """INSERT INTO audit_events(
                    id,entity_type,entity_id,event_type,actor_id,actor_roles,claim_snapshot,
                    auth_source,is_dev_auth,event_payload,event_domain,event_version,actor_ref_kind,
                    request_id,correlation_id,permission_id,action_id,reason,project_id,resource_type,
                    resource_id,after_facts,matched_grant_id,target_ref_kind,target_ref_id,denial_code)
                    VALUES(:id,'authorization_decision',:id,'SensitiveAuthorizationAllowed',:actor,'[]','{}',
                    'local_authority',false,'{}','authority',1,'actor_profile',:req,:corr,
                    'project.task.manage','project.task.screen','authorization_evaluation',:project,'project',:project_text,
                    json_build_object('allowed',true,'resource_context_digest',CAST(:digest AS text)),
                    :grant,'project',:project_text,NULL)"""
                ),
                {
                    "id": screen_auth_audit_id,
                    "actor": manager_id,
                    "req": str(new_record_id()),
                    "corr": str(new_record_id()),
                    "project": project,
                    "project_text": project,
                    "digest": digest,
                    "grant": str(new_record_id()),
                },
            )
            await session.flush()

            before_screened_stamps = _stamp_snapshot(screened_row)
            before_ready_stamps = _stamp_snapshot(ready_row)

        # Run the real forward migration from 0097_task_draft_edit -> 0098_task_publication -> head.
        await db_session.dispose_engine()
        with migration_lock():
            await asyncio.to_thread(command.upgrade, _config(), "0098_task_publication")
            await asyncio.to_thread(command.upgrade, _config(), "head")

        # 1. Stored screening task migrated to draft with exact policy stamps; ready task
        #    and historical screen/release receipts & audit evidence survive unchanged.
        async with db_session.get_session_factory()() as session:
            screened_after = await session.get(WorkstreamTask, created_ids["screened"])
            ready_after = await session.get(WorkstreamTask, created_ids["ready"])
            unlocked_after = await session.get(WorkstreamTask, created_ids["unlocked"])
            assert screened_after is not None and ready_after is not None and unlocked_after is not None
            assert screened_after.status == "draft"
            assert _stamp_snapshot(screened_after) == before_screened_stamps
            assert ready_after.status == "ready"
            assert _stamp_snapshot(ready_after) == before_ready_stamps
            assert unlocked_after.status == "draft"
            assert unlocked_after.locked_guide_version is None

            retained_screen_receipt = await session.get(TaskCommandReceipt, screen_receipt_id)
            retained_release_receipt = await session.get(TaskCommandReceipt, release_receipt_id)
            retained_screen_audit = await session.get(AuditEvent, UUID(screen_auth_audit_id))
            assert retained_screen_receipt is not None and retained_screen_receipt.action_id == "project.task.screen"
            assert retained_release_receipt is not None and retained_release_receipt.action_id == "project.task.release"
            assert retained_screen_audit is not None and retained_screen_audit.action_id == "project.task.screen"

        # 2. Activate a successor v2 guide so publication proves non-rebinding on screened
        #    versus fresh v2 binding on unlocked, and SQL lock-mutation probes target a real guide.
        successor = await client.post(
            f"/api/v1/projects/{project}/guides",
            headers=auth_headers(),
            json=complete_guide_payload("v2"),
        )
        assert successor.status_code == 201, successor.text
        await create_policy_bundle_for_guide(client, project, successor.json()["id"])
        await seed_active_guide_for_downstream_test(
            db_session.get_session_factory(), project_id=project, guide_id=successor.json()["id"],
        )

        # 3. Post-0098 SQL guards reject 'screening' status and reject mutating retained locks
        #    even when targeting the real existing v2 guide (isolating the trigger from FK errors).
        async with db_session.get_session_factory()() as session:
            with pytest.raises(IntegrityError):
                async with session.begin():
                    await session.execute(
                        text("UPDATE workstream_tasks SET status = 'screening' WHERE id = :id"),
                        {"id": created_ids["unlocked"]},
                    )
        async with db_session.get_session_factory()() as session:
            with pytest.raises(DBAPIError, match="task revision context lacks current preparation"):
                async with session.begin():
                    await session.execute(
                        text("UPDATE workstream_tasks SET locked_guide_version = 'v2' WHERE id = :id"),
                        {"id": created_ids["screened"]},
                    )

        # 4. Manager detail honestly reports can_edit=False for locked migrated draft, True for unlocked draft.
        screened_detail = await client.get(
            f"/api/v1/projects/{project}/tasks/{created_ids['screened']}",
            headers=auth_headers(),
        )
        assert screened_detail.status_code == 200, screened_detail.text
        assert screened_detail.json()["status"] == "draft"
        assert screened_detail.json()["can_edit"] is False
        screened_etag = screened_detail.headers["ETag"]

        unlocked_detail = await client.get(
            f"/api/v1/projects/{project}/tasks/{created_ids['unlocked']}",
            headers=auth_headers(),
        )
        assert unlocked_detail.status_code == 200, unlocked_detail.text
        assert unlocked_detail.json()["status"] == "draft"
        assert unlocked_detail.json()["can_edit"] is True

        # 5. Draft edit is rejected for the already policy-locked migrated task.
        edit_denied = await client.patch(
            f"/api/v1/projects/{project}/tasks/{created_ids['screened']}",
            headers=auth_headers() | {"If-Match": screened_etag, "Idempotency-Key": str(uuid4())},
            json={"title": "Should not overwrite locked draft"},
        )
        assert edit_denied.status_code == 409, edit_denied.text

        # 6. Migrated draft task is nonclaimable until explicitly published.
        await admit_and_grant_project_submitter(client, monkeypatch, project, "mig-submitter")
        set_dev_actor(monkeypatch, roles="viewer", subject="mig-submitter")
        claim_denied = await client.post(
            f"/api/v1/tasks/{created_ids['screened']}/claim",
            headers=auth_headers() | {"Idempotency-Key": str(uuid4())},
            json={},
        )
        assert claim_denied.status_code == 403, claim_denied.text
        assert claim_denied.json()["error"]["code"] == "permission_not_granted"
        set_dev_actor(monkeypatch, roles="project_manager", subject="project-manager-subject")

        # 7. Publishing the migrated task preserves its retained v1 stamps (no silent rebind to v2).
        published_screened = await client.post(
            f"/api/v1/projects/{project}/tasks/{created_ids['screened']}/publish",
            headers=auth_headers() | {"Idempotency-Key": str(uuid4())},
            json={"reason": "Publish migrated screened task"},
        )
        assert published_screened.status_code == 200, published_screened.text
        assert published_screened.json()["status"] == "ready"
        assert published_screened.json()["locked_guide_version"] == before_screened_stamps["locked_guide_version"]

        # 8. Publishing the unlocked draft binds to the newly active v2 guide.
        published_unlocked = await client.post(
            f"/api/v1/projects/{project}/tasks/{created_ids['unlocked']}/publish",
            headers=auth_headers() | {"Idempotency-Key": str(uuid4())},
            json={"reason": "Publish unlocked draft task under v2"},
        )
        assert published_unlocked.status_code == 200, published_unlocked.text
        assert published_unlocked.json()["status"] == "ready"
        assert published_unlocked.json()["locked_guide_version"] == "v2"

        # 9. Post-publish claim control: migrated task becomes claimable once ready.
        set_dev_actor(monkeypatch, roles="viewer", subject="mig-submitter")
        claimed = await client.post(
            f"/api/v1/tasks/{created_ids['screened']}/claim",
            headers=auth_headers() | {"Idempotency-Key": str(uuid4())},
            json={},
        )
        assert claimed.status_code == 200, claimed.text
        assert claimed.json()["task"]["status"] == "in_progress"
        set_dev_actor(monkeypatch, roles="project_manager", subject="project-manager-subject")

        async with db_session.get_session_factory()() as session:
            screened_final = await session.get(WorkstreamTask, created_ids["screened"])
            unlocked_final = await session.get(WorkstreamTask, created_ids["unlocked"])
            assert screened_final is not None and unlocked_final is not None
            assert _stamp_snapshot(screened_final) == before_screened_stamps
            assert unlocked_final.locked_guide_version == "v2"
            events = list(await session.scalars(
                select(AuditEvent.event_type).where(
                    AuditEvent.entity_id == UUID(created_ids["screened"]),
                    AuditEvent.event_type == "TaskPublished",
                )
            ))
            assert events == ["TaskPublished"]
        break
