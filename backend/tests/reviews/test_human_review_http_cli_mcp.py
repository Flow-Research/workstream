"""Real HTTP end-to-end drill exercising the compiled Go CLI and
WorkstreamGateway MCP client against a live uvicorn FastAPI server
backed by real PostgreSQL."""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
from uuid import UUID

import httpx
from sqlalchemy import text
import uvicorn

from app.adapters.reviews import human_review_service
from app.core.config import get_settings
from app.main import create_app
from tests.authentication.fixtures import (
    auth_database_env as auth_database_env,
    clear_settings_cache as clear_settings_cache,
    rsa_signing_material as rsa_signing_material,
)
from tests.authorization.admin_access.fixtures import (
    admin_access as admin_access,
    signed_access as signed_access,
)
from tests.reviews.lifecycle.fixtures import (
    live_acceptance_lifecycle as live_acceptance_lifecycle,
)
from tests.tasks.post_submit_routing.outcome_support import (
    apply_outcome,
    authorized_routing_source,
)

REPO_ROOT = Path(__file__).resolve().parents[3]


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _resolve_cli_binary(tmp_path: Path) -> str | None:
    override = os.environ.get("WORKSTREAM_CLI_BIN")
    if override and Path(override).is_file() and os.access(override, os.X_OK):
        return override
    go_bin = shutil.which("go")
    if go_bin is None:
        return None
    target = tmp_path / "workstream"
    proc = subprocess.run(
        [go_bin, "build", "-o", str(target), "./cmd/workstream"],
        cwd=str(REPO_ROOT / "cli"),
        capture_output=True,
        text=True,
        timeout=120,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"go build failed:\n{proc.stdout}\n{proc.stderr}")
    return str(target)


async def _exercise_http_fallback(
    api_origin: str,
    *,
    rev_token: str,
    op_token: str,
    project_id: str,
    task_id: str,
) -> None:
    from app.core.identifiers import new_record_id

    rev_h = {"Authorization": f"Bearer {rev_token}"}
    op_h = {"Authorization": f"Bearer {op_token}"}
    async with httpx.AsyncClient(base_url=api_origin, timeout=30.0) as client:
        q = await client.get(f"/api/v1/operations/projects/{project_id}/review-queue", headers=op_h)
        assert q.status_code == 200 and len(q.json()["items"]) == 1
        queue_id = q.json()["items"][0]["queue_entry_id"]

        cur = await client.get("/api/v1/reviews/current", params={"project_id": project_id}, headers=rev_h)
        assert cur.status_code == 200 and cur.json()["selection"] == "offer"

        c1 = await client.post(
            "/api/v1/reviews/claim",
            json={"project_id": project_id, "queue_entry_id": queue_id},
            headers={**rev_h, "Idempotency-Key": str(new_record_id())},
        )
        assert c1.status_code == 201
        lease_id = c1.json()["lease_id"]

        ctx = await client.get(f"/api/v1/reviews/leases/{lease_id}/context", headers=rev_h)
        assert ctx.status_code == 200 and ctx.json()["lease"]["lease_id"] == lease_id

        dl = await client.get(f"/api/v1/reviews/leases/{lease_id}/packet/submission", headers=rev_h)
        assert dl.status_code == 200 and len(dl.content) > 0
        part = await client.get(
            f"/api/v1/reviews/leases/{lease_id}/packet/submission",
            headers={**rev_h, "Range": "bytes=0-63"},
        )
        assert part.status_code == 206 and len(part.content) == 64

        rel = await client.post(
            f"/api/v1/reviews/leases/{lease_id}/release",
            json={"reason": "HTTP voluntary release"},
            headers={**rev_h, "Idempotency-Key": str(new_record_id())},
        )
        assert rel.status_code == 200 and rel.json()["status"] == "released"

        c2 = await client.post(
            "/api/v1/reviews/claim",
            json={"project_id": project_id, "queue_entry_id": queue_id},
            headers={**rev_h, "Idempotency-Key": str(new_record_id())},
        )
        fr = await client.post(
            f"/api/v1/operations/review-leases/{c2.json()['lease_id']}/force-release",
            json={"reason": "HTTP operator override"},
            headers={**op_h, "Idempotency-Key": str(new_record_id())},
        )
        assert fr.status_code == 200 and fr.json()["status"] == "revoked"

        c3 = await client.post(
            "/api/v1/reviews/claim",
            json={"project_id": project_id, "queue_entry_id": queue_id},
            headers={**rev_h, "Idempotency-Key": str(new_record_id())},
        )
        dec = await client.post(
            f"/api/v1/reviews/leases/{c3.json()['lease_id']}/decision",
            json={"decision": "accept", "summary": "Accepted via live HTTP drill."},
            headers={**rev_h, "Idempotency-Key": str(new_record_id())},
        )
        assert dec.status_code == 201 and dec.json()["decision"] == "accept"
        assert dec.json()["final_acceptance_id"] is not None

        chain = await client.get(f"/api/v1/tasks/{task_id}/review-chain", headers=rev_h)
        assert chain.status_code == 200 and len(chain.json()["items"]) == 1


def _run_cli(cli_bin: str, origin: str, token: str, *args: str) -> dict:
    proc = subprocess.run(
        [cli_bin, "-o", "json", *args],
        env={**os.environ, "WORKSTREAM_API_URL": origin, "WORKSTREAM_TOKEN": token},
        capture_output=True,
        text=True,
        timeout=30,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"CLI FAILED ({proc.returncode}): workstream {' '.join(args)}\n"
            f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )
    out = proc.stdout.strip()
    return json.loads(out) if out.startswith(("{", "[")) else {"raw": out}


async def _seed_live_reviewer_and_admit(h, reviewer_id: UUID) -> None:
    from app.core.identifiers import new_record_id
    from app.modules.authorization.models import (
        ProjectRoleGrant,
        ProjectRoleQualificationSnapshot,
    )

    async with h.factory() as session:
        async with session.begin():
            await apply_outcome(session, h, generation=None)
            sample = (
                await session.execute(
                    text(
                        "SELECT granted_by_actor_profile_id, granted_by_admin_role_grant_id "
                        "FROM public.project_role_grants WHERE project_id = :pid LIMIT 1"
                    ),
                    {"pid": str(h.request.project_id)},
                )
            ).mappings().one()
            sample_qual = (
                await session.execute(
                    text(
                        "SELECT skills_snapshot, reputation_snapshot "
                        "FROM public.project_role_qualification_snapshots LIMIT 1"
                    )
                )
            ).mappings().one()
            snap = ProjectRoleQualificationSnapshot(
                id=new_record_id(),
                project_id=str(h.request.project_id),
                actor_profile_id=str(reviewer_id),
                requested_role="reviewer",
                skills_snapshot=sample_qual["skills_snapshot"],
                reputation_snapshot=sample_qual["reputation_snapshot"],
                prior_project_work_refs=[],
                external_expertise_refs=[],
                captured_by_actor_profile_id=str(sample["granted_by_actor_profile_id"]),
                captured_by_admin_role_grant_id=sample["granted_by_admin_role_grant_id"],
            )
            session.add(snap)
            await session.flush()
            session.add(
                ProjectRoleGrant(
                    id=new_record_id(),
                    project_id=str(h.request.project_id),
                    actor_profile_id=str(reviewer_id),
                    role="reviewer",
                    status="active",
                    version=1,
                    grant_method="manual",
                    qualification_snapshot_id=snap.id,
                    granted_by_actor_profile_id=str(sample["granted_by_actor_profile_id"]),
                    granted_by_admin_role_grant_id=sample["granted_by_admin_role_grant_id"],
                    grant_reason="Live HTTP CLI+MCP drill",
                )
            )
            manifest_id = await session.scalar(
                text("SELECT id FROM public.task_post_submit_routing_manifests LIMIT 1")
            )
            assert manifest_id is not None
            q_id = await human_review_service(session).admit_from_routing_manifest(
                UUID(str(manifest_id))
            )
            assert q_id is not None


def _configure_live_api_env(
    monkeypatch, tmp_path: Path, isolated_database_env: str, jwks_payload: dict
) -> None:
    from app.adapters.auth.flow import FlowAuthVerifier
    from app.core.auth import clear_auth_verifier_cache

    async def _drill_request_json(self, **kwargs):
        return jwks_payload

    monkeypatch.setattr(FlowAuthVerifier, "_request_json", _drill_request_json)
    monkeypatch.setenv("WORKSTREAM_DATABASE_URL", isolated_database_env)
    monkeypatch.setenv("WORKSTREAM_TOKEN_ISSUER", "https://issuer.example.test")
    monkeypatch.setenv("WORKSTREAM_TOKEN_AUDIENCE", "workstream")
    monkeypatch.setenv("WORKSTREAM_TOKEN_JWKS_URL", "https://issuer.example.test/.well-known/jwks.json")
    monkeypatch.setenv("WORKSTREAM_TOKEN_ALGORITHMS", "RS256")
    monkeypatch.setenv("WORKSTREAM_TOKEN_INTROSPECTION_MODE", "disabled")
    monkeypatch.setenv("WORKSTREAM_API_RATE_LIMIT_ENABLED", "false")
    store_dirs = [p for p in (tmp_path / "live_cli").rglob("*") if p.is_dir() and (p / "objects").exists()]
    local_root = store_dirs[0] if store_dirs else (tmp_path / "live_cli")
    scratch_root = tmp_path / "live_cli_scratch"
    scratch_root.mkdir(parents=True, exist_ok=True)
    scratch_root.chmod(0o700)
    monkeypatch.setenv("WORKSTREAM_ENVIRONMENT", "test")
    monkeypatch.setenv("WORKSTREAM_ARTIFACT_STORE_BACKEND", "local")
    monkeypatch.setenv("WORKSTREAM_ARTIFACT_LOCAL_ROOT", str(local_root))
    monkeypatch.setenv("WORKSTREAM_ARTIFACT_SCRATCH_ROOT", str(scratch_root))
    monkeypatch.setenv("WORKSTREAM_ARTIFACT_SCRATCH_MINIMUM_FREE_BYTES", "0")
    monkeypatch.setenv("WORKSTREAM_ARTIFACT_ADMISSION_TASK_MAXIMUM_BYTES", "1073741824")
    monkeypatch.setenv("WORKSTREAM_ARTIFACT_ADMISSION_PRODUCER_MAXIMUM_BYTES", "1073741824")
    monkeypatch.setenv("WORKSTREAM_ARTIFACT_ADMISSION_PROJECT_MAXIMUM_BYTES", "1073741824")
    monkeypatch.setenv("WORKSTREAM_ARTIFACT_ADMISSION_DEPLOYMENT_MAXIMUM_BYTES", "1073741824")
    get_settings.cache_clear()
    clear_auth_verifier_cache()


def _run_mcp_gw(snippet: str) -> dict:
    mcp_dir = REPO_ROOT / "mcp_server"
    mcp_py = mcp_dir / ".venv" / "bin" / "python"
    proc = subprocess.run(
        [str(mcp_py), "-c", snippet],
        cwd=str(mcp_dir),
        env={**os.environ, "PYTHONNOUSERSITE": "1"},
        capture_output=True,
        text=True,
        timeout=30,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"MCP GW FAILED:\n{proc.stdout}\n{proc.stderr}")
    return json.loads(proc.stdout.strip())


async def _exercise_cli_claim_and_download(
    cli_bin: str,
    api_origin: str,
    tmp_path: Path,
    *,
    rev_token: str,
    op_token: str,
    project_id: str,
) -> tuple[str, str]:
    from app.core.identifiers import new_record_id

    q_res = await asyncio.to_thread(
        _run_cli, cli_bin, api_origin, op_token,
        "operations", "review", "queue", project_id,
    )
    assert len(q_res["items"]) == 1
    queue_id = q_res["items"][0]["queue_entry_id"]

    cur_res = await asyncio.to_thread(
        _run_cli, cli_bin, api_origin, rev_token,
        "review", "current", "--project-id", project_id,
    )
    assert cur_res["selection"] == "offer"

    claim_res = await asyncio.to_thread(
        _run_cli, cli_bin, api_origin, rev_token,
        "review", "claim",
        "--project-id", project_id,
        "--queue-entry-id", queue_id,
        "--idempotency-key", str(new_record_id()),
    )
    lease_id = claim_res["lease_id"]

    ctx_res = await asyncio.to_thread(
        _run_cli, cli_bin, api_origin, rev_token,
        "review", "context", lease_id,
    )
    assert ctx_res["lease"]["lease_id"] == lease_id

    sub_out = tmp_path / "cli_downloaded.zip"
    await asyncio.to_thread(
        _run_cli, cli_bin, api_origin, rev_token,
        "review", "download-submission", lease_id, "--out", str(sub_out),
    )
    assert sub_out.exists() and sub_out.stat().st_size > 0

    if (REPO_ROOT / "mcp_server" / ".venv" / "bin" / "python").is_file():
        pkt = await asyncio.to_thread(
            _run_mcp_gw,
            f"import asyncio, json, httpx\n"
            f"from workstream_mcp.config import Settings\n"
            f"from workstream_mcp.http_gateway import WorkstreamGateway\n"
            f"async def f():\n"
            f"    async with httpx.AsyncClient(base_url={api_origin!r}) as c:\n"
            f"        gw = WorkstreamGateway(Settings(api_url={api_origin!r}), c)\n"
            f"        res = await gw.review_packet_read('Bearer ' + {rev_token!r}, {{'lease_id': {lease_id!r}, 'member_kind': 'submission', 'offset': 0, 'max_bytes': 64}})\n"
            f"        assert res.failure is None, res.failure\n"
            f"        print(json.dumps(res.data))\n"
            f"asyncio.run(f())\n",
        )
        assert pkt["bytes_returned"] == 64 and pkt["total_bytes"] == sub_out.stat().st_size
    return queue_id, lease_id


async def _exercise_cli_release_decide_and_mcp(
    cli_bin: str,
    api_origin: str,
    tmp_path: Path,
    *,
    rev_token: str,
    op_token: str,
    project_id: str,
    task_id: str,
    queue_id: str,
    lease_id: str,
) -> None:
    from app.core.identifiers import new_record_id

    rel_res = await asyncio.to_thread(
        _run_cli, cli_bin, api_origin, rev_token,
        "review", "release", lease_id,
        "--reason", "CLI voluntary release",
        "--idempotency-key", str(new_record_id()),
    )
    assert rel_res["status"] == "released"

    claim2 = await asyncio.to_thread(
        _run_cli, cli_bin, api_origin, rev_token,
        "review", "claim",
        "--project-id", project_id,
        "--queue-entry-id", queue_id,
        "--idempotency-key", str(new_record_id()),
    )
    fr_res = await asyncio.to_thread(
        _run_cli, cli_bin, api_origin, op_token,
        "operations", "review", "force-release", claim2["lease_id"],
        "--reason", "CLI operator override",
        "--idempotency-key", str(new_record_id()),
    )
    assert fr_res["status"] == "revoked"

    claim3 = await asyncio.to_thread(
        _run_cli, cli_bin, api_origin, rev_token,
        "review", "claim",
        "--project-id", project_id,
        "--queue-entry-id", queue_id,
        "--idempotency-key", str(new_record_id()),
    )
    decision_file = tmp_path / "decision.json"
    decision_file.write_text(
        json.dumps({"decision": "accept", "summary": "Accepted via real Go CLI end-to-end drill."}),
        encoding="utf-8",
    )
    dec_res = await asyncio.to_thread(
        _run_cli, cli_bin, api_origin, rev_token,
        "review", "decide", claim3["lease_id"],
        "--payload-file", str(decision_file),
        "--idempotency-key", str(new_record_id()),
    )
    assert dec_res["decision"] == "accept"
    assert dec_res["final_acceptance_id"] is not None
    assert dec_res["reviewer_contribution_id"] is not None

    chain_res = await asyncio.to_thread(
        _run_cli, cli_bin, api_origin, rev_token,
        "review", "chain", task_id,
    )
    assert len(chain_res["items"]) == 1

    if (REPO_ROOT / "mcp_server" / ".venv" / "bin" / "python").is_file():
        mcp_res = await asyncio.to_thread(
            _run_mcp_gw,
            f"import asyncio, json, httpx\n"
            f"from workstream_mcp.config import Settings\n"
            f"from workstream_mcp.http_gateway import WorkstreamGateway\n"
            f"async def f():\n"
            f"    async with httpx.AsyncClient(base_url={api_origin!r}) as c:\n"
            f"        gw = WorkstreamGateway(Settings(api_url={api_origin!r}), c)\n"
            f"        ch = await gw.review_operation('review_chain', 'Bearer ' + {rev_token!r}, {{'task_id': {task_id!r}}})\n"
            f"        cur = await gw.review_operation('review_current', 'Bearer ' + {rev_token!r}, {{'project_id': {project_id!r}}})\n"
            f"        assert ch.failure is None and cur.failure is None, (ch.failure, cur.failure)\n"
            f"        print(json.dumps({{'chain': ch.data, 'cur': cur.data}}))\n"
            f"asyncio.run(f())\n",
        )
        assert len(mcp_res["chain"]["items"]) == 1
        assert mcp_res["cur"]["selection"] == "none"


async def test_live_http_go_cli_and_mcp_end_to_end(
    tmp_path: Path,
    isolated_database_env: str,
    live_acceptance_lifecycle,
    rsa_signing_material,
    monkeypatch,
) -> None:
    from app.core.auth import clear_auth_verifier_cache

    _, public_jwk = rsa_signing_material
    async with authorized_routing_source(
        tmp_path / "live_cli",
        isolated_database_env,
        human_review_required=True,
    ) as h:
        await _seed_live_reviewer_and_admit(h, live_acceptance_lifecycle.admin.id)
        _configure_live_api_env(monkeypatch, tmp_path, isolated_database_env, {"keys": [public_jwk]})

        cli_bin = _resolve_cli_binary(tmp_path)
        api_port = _free_port()
        api_origin = f"http://127.0.0.1:{api_port}"
        server = uvicorn.Server(
            uvicorn.Config(create_app(), host="127.0.0.1", port=api_port, log_level="warning")
        )
        srv_task = asyncio.create_task(server.serve())
        try:
            for _ in range(50):
                if server.started:
                    break
                await asyncio.sleep(0.1)
            assert server.started
            if cli_bin is None:
                await _exercise_http_fallback(
                    api_origin,
                    rev_token=live_acceptance_lifecycle.admin.token,
                    op_token=live_acceptance_lifecycle.target.token,
                    project_id=str(h.request.project_id),
                    task_id=str(h.request.task_id),
                )
            else:
                queue_id, lease_id = await _exercise_cli_claim_and_download(
                    cli_bin,
                    api_origin,
                    tmp_path,
                    rev_token=live_acceptance_lifecycle.admin.token,
                    op_token=live_acceptance_lifecycle.target.token,
                    project_id=str(h.request.project_id),
                )
                await _exercise_cli_release_decide_and_mcp(
                    cli_bin,
                    api_origin,
                    tmp_path,
                    rev_token=live_acceptance_lifecycle.admin.token,
                    op_token=live_acceptance_lifecycle.target.token,
                    project_id=str(h.request.project_id),
                    task_id=str(h.request.task_id),
                    queue_id=queue_id,
                    lease_id=lease_id,
                )
        finally:
            server.should_exit = True
            await asyncio.wait_for(srv_task, timeout=10)
            get_settings.cache_clear()
            clear_auth_verifier_cache()
