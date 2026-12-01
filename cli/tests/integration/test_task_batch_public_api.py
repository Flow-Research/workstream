"""Built CLI over real sockets, PostgreSQL and verified MinIO JSON task imports.

Active-guide prerequisites and the canonical development identity verifier are
qualified fixture setup. Task membership, AUTH, source bytes and all transitions
use the actual public owners; no route or authority dependency is replaced.
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import csv
import hashlib
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
from time import monotonic
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from sqlalchemy import or_, select
import uvicorn

BACKEND = Path(__file__).resolve().parents[3] / "backend"
sys.path.insert(0, str(BACKEND / "tests"))
sys.path.insert(0, str(BACKEND / "scripts"))

from app.db import session as db_session  # noqa: E402
from app.main import create_app  # noqa: E402
from app.modules.authorization.models import AdminRoleGrant  # noqa: E402
from app.modules.tasks.api.task_input import TaskCreate  # noqa: E402
from tests.conftest import (  # noqa: E402
    clean_postgres_database as clean_postgres_database,
    postgres_database_url as postgres_database_url,
    pagination_cursor_hmac_secret as pagination_cursor_hmac_secret,
)
from tests.authorization.guide_activation.pg_support import revoke_manager_grant  # noqa: E402
from tests.authorization.task_authority.test_concurrency import actor_context  # noqa: E402
from tests.test_task_import_sources import import_source_client as _import_source_client  # noqa: E402
from tests.test_tasks import (  # noqa: E402
    auth_headers,
    create_active_project,
    task_database_env as task_database_env,
)
from tests.tasks.test_task_batch_transitions import _success_facts  # noqa: E402
from tests.tasks.test_task_import_contract import document  # noqa: E402
from tests.tasks.test_task_import_batches import _counts  # noqa: E402

# CLI collection uses strict asyncio mode. Preserve the canonical fixture body.
import_source_client = pytest_asyncio.fixture(_import_source_client.__wrapped__)


@asynccontextmanager
async def socket_api(app):
    """Use real lifespan and a reserved loopback socket without route overrides."""
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", 0))
    listener.listen(128)
    origin = f"http://127.0.0.1:{listener.getsockname()[1]}"
    server = uvicorn.Server(
        uvicorn.Config(app, lifespan="on", log_level="error", access_log=False)
    )
    running = asyncio.create_task(server.serve(sockets=[listener]))
    try:
        deadline = monotonic() + 30
        while not server.started:
            assert not running.done(), "canonical API startup failed"
            assert monotonic() < deadline, "API startup exceeded its bound"
            await asyncio.sleep(0.02)
        yield origin
    finally:
        server.should_exit = True
        try:
            await asyncio.wait_for(running, timeout=20)
        finally:
            listener.close()


async def invoke(origin, operation, *args):
    """Allow only this native caller the measured three-minute write budget."""
    executable = os.environ["WORKSTREAM_CLI_EXECUTABLE"]
    env = {
        key: value
        for key, value in os.environ.items()
        if key in {"PATH", "LANG", "LC_ALL"}
    }
    env.update(WORKSTREAM_API_URL=origin, WORKSTREAM_TOKEN="task-token")
    result = await asyncio.to_thread(
        subprocess.run,  # noqa: S603 - built executable and bounded owned arguments
        [executable, "-o", "json", "project", "task-batch", operation, *args],
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=200,
    )
    assert "task-token" not in result.stdout + result.stderr, "credential leaked"
    return result


async def successful(origin, operation, *args):
    result = await invoke(origin, operation, *args)
    assert result.returncode == 0 and result.stderr == "", result.stderr
    return json.loads(result.stdout)


@pytest.mark.asyncio
async def test_task_batch_import_replay_and_changed_payload_conflict(
    import_source_client,
    tmp_path,
):
    """Exact idempotent replay preserves one native batch; changed bytes conflict."""
    path = tmp_path / "briefs.json"
    path.write_text(json.dumps(document(2), ensure_ascii=False), encoding="utf-8")
    changed_path = tmp_path / "briefs-changed.json"
    changed_doc = document(2)
    changed_doc["tasks"][0]["title"] = "Changed title"
    changed_path.write_text(
        json.dumps(changed_doc, ensure_ascii=False), encoding="utf-8"
    )
    project_response = await import_source_client.post(
        "/api/v1/projects",
        headers=auth_headers(),
        json={"name": "Equivalent source", "slug": "cli-recovery-" + uuid4().hex},
    )
    assert project_response.status_code == 201, project_response.text
    project = project_response.json()["id"]
    async with socket_api(create_app()) as origin:
        key = str(uuid4())
        original = await successful(
            origin,
            "import",
            project,
            "--input",
            str(path),
            "--idempotency-key",
            key,
        )
        before = await _counts(project)
        assert before == (1, 2, 1, 2, 2, 2)
        recovered = await successful(
            origin,
            "import",
            project,
            "--input",
            str(path),
            "--idempotency-key",
            key,
        )
        assert recovered == original
        assert await _counts(project) == before
        changed = await invoke(
            origin,
            "import",
            project,
            "--input",
            str(changed_path),
            "--idempotency-key",
            key,
        )
        assert changed.returncode == 1 and changed.stdout == ""
        error = json.loads(changed.stderr)["error"]
        assert (
            error["status"] == 409
            and error["code"] == "task_import_idempotency_mismatch"
        )
        assert not error.get("outcome_unknown", False)
        assert await _counts(project) == before


@pytest.mark.asyncio
async def test_200_row_csv_import_publish_and_fresh_denial(
    import_source_client,
    tmp_path,
    record_property,
):
    """Real complete membership and exact bytes survive replay and denied late calls."""
    csv_path, json_path = tmp_path / "briefs.csv", tmp_path / "briefs.json"
    with csv_path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(TaskCreate.model_fields))
        writer.writeheader()
        for index, row in enumerate(document(200)["tasks"]):
            row.update(
                title=f'Caption café, "{index}"',
                description="Quoted\nmultilingual brief",
                skill_tags="French;Arabic",
                acceptance_criteria="Accurate, complete work" if index % 2 else "",
                rejection_criteria="Incomplete work",
            )
            writer.writerow(row)

    # The canonical source fixture claims the configured provider namespace
    # before any hidden guide setup; genuine lifespan validates that same claim.
    async with socket_api(create_app()) as origin:
        project = (
            await create_active_project(
                import_source_client, slug="cli-bulk-" + uuid4().hex
            )
        )["id"]
        converted = await successful(
            origin, "convert-csv", "--input", str(csv_path), "--out", str(json_path)
        )
        raw = json_path.read_bytes()
        converted_rows = json.loads(raw)["tasks"]
        assert all("acceptance_criteria" not in row for row in converted_rows[::2])
        assert all(
            row["acceptance_criteria"] == "Accurate, complete work"
            for row in converted_rows[1::2]
        )
        commitment = "sha256:" + hashlib.sha256(raw).hexdigest()
        assert converted["sha256"] == commitment and converted["byte_count"] == len(raw)

        started = monotonic()
        original = await successful(
            origin,
            "import",
            project,
            "--input",
            str(json_path),
            "--idempotency-key",
            str(uuid4()),
        )
        record_property("cli_200_import_seconds", monotonic() - started)
        batch_id = original["batch_id"]
        source_id = original["source_id"]
        assert original["row_count"] == 200 and original["sha256"] == commitment
        assert all(
            row["status"] == "draft" and row["skill_tags"] == ["French", "Arabic"]
            for row in original["tasks"]
        )
        assert [row["acceptance_criteria"] for row in original["tasks"]] == [
            "Accurate, complete work" if index % 2 else None for index in range(200)
        ]

        destination = tmp_path / "download"
        destination.mkdir()
        download_receipt = await successful(
            origin,
            "source-download",
            project,
            source_id,
            "--download",
            str(destination),
        )
        assert download_receipt["downloaded"] == f"{source_id}.json"
        assert download_receipt["source"]["source_id"] == source_id
        assert (destination / download_receipt["downloaded"]).read_bytes() == raw

        publish_key = str(uuid4())
        publish_args = (
            project,
            batch_id,
            "--idempotency-key",
            publish_key,
            "--reason",
            "All briefs approved",
        )
        started = monotonic()
        published = await successful(origin, "publish", *publish_args)
        record_property("cli_200_publish_seconds", monotonic() - started)
        assert published["row_count"] == 200
        assert [row["task_id"] for row in published["tasks"]] == [
            row["id"] for row in original["tasks"]
        ]
        assert all(
            row["status"] == "ready" and row["locked_guide_version"]
            for row in published["tasks"]
        )
        before_replay = await _success_facts(project)
        replay = await successful(origin, "publish", *publish_args)
        assert replay == published
        after_replay = await _success_facts(project)
        assert (
            before_replay[:-1] == after_replay[:-1]
            and before_replay[-1] <= after_replay[-1]
            and len(after_replay[-1] - before_replay[-1]) == 200
        )

        observed = await successful(origin, "status", project, batch_id)
        assert (
            observed["creation"] == original and len(observed["current_tasks"]) == 200
        )
        assert {row["task_id"] for row in observed["current_tasks"]} == {
            row["id"] for row in original["tasks"]
        }
        assert all(row["status"] == "ready" for row in observed["current_tasks"])
        before = await _success_facts(project)
        assert len(before[1]) == 1 and all(len(rows) == 200 for rows in before[2:5])

        draft_doc = document(1)
        draft_doc["tasks"][0]["external_task_id"] = "revocation-draft-0"
        draft_path = tmp_path / "draft-batch.json"
        draft_path.write_text(
            json.dumps(draft_doc, ensure_ascii=False), encoding="utf-8"
        )
        draft_batch = await successful(
            origin,
            "import",
            project,
            "--input",
            str(draft_path),
            "--idempotency-key",
            str(uuid4()),
        )
        before_revocation = await _success_facts(project)

        async with db_session.get_session_factory()() as session:
            grants = list(
                await session.scalars(
                    select(AdminRoleGrant)
                    .where(
                        AdminRoleGrant.target_actor_profile_id
                        == original["tasks"][0]["created_by"],
                        AdminRoleGrant.role == "project_manager",
                        AdminRoleGrant.status == "active",
                        or_(
                            AdminRoleGrant.scope_type == "system",
                            AdminRoleGrant.scope_project_id == project,
                        ),
                    )
                    .order_by(AdminRoleGrant.id)
                )
            )
            references = [
                (grant.id, grant.granted_by_actor_profile_id) for grant in grants
            ]
        assert references
        for grant_id, administrator_id in references:
            context = await actor_context(administrator_id)
            async with db_session.get_session_factory()() as session, session.begin():
                await revoke_manager_grant(session, context, UUID(str(grant_id)))
        denied = await invoke(origin, "publish", *publish_args)
        assert denied.returncode == 1 and denied.stdout == ""
        error = json.loads(denied.stderr)["error"]
        assert error["status"] == 403 and error["code"] == "permission_not_granted"
        assert not error.get("outcome_unknown", False)

        fresh_denied = await invoke(
            origin,
            "publish",
            project,
            draft_batch["batch_id"],
            "--idempotency-key",
            str(uuid4()),
        )
        assert fresh_denied.returncode == 1 and fresh_denied.stdout == ""
        fresh_error = json.loads(fresh_denied.stderr)["error"]
        assert (
            fresh_error["status"] == 403
            and fresh_error["code"] == "permission_not_granted"
        )
        assert not fresh_error.get("outcome_unknown", False)

        revoked_destination = tmp_path / "revoked-download"
        revoked_destination.mkdir()
        denied_download = await invoke(
            origin,
            "source-download",
            project,
            source_id,
            "--download",
            str(revoked_destination),
        )
        assert denied_download.returncode == 1 and denied_download.stdout == ""
        download_error = json.loads(denied_download.stderr)["error"]
        assert (
            download_error["status"] == 404
            and download_error["code"] == "task_import_source_not_found"
        )
        assert not download_error.get("outcome_unknown", False)
        assert list(revoked_destination.iterdir()) == []

        assert await _success_facts(project) == before_revocation
