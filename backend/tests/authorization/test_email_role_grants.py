"""Real PostgreSQL tests for email-based admin and project role granting."""

from __future__ import annotations

from uuid import uuid4

from sqlalchemy import select, update

from app.db import session as db_session
from app.modules.actors.models import ActorIdentityLink, ActorProfile
from app.modules.authorization.models import AdminRoleGrant, AuthorityControl
from tests.test_tasks import (
    auth_headers,
    create_active_project,
    set_dev_actor,
    task_client as task_client,
    task_database_env as task_database_env,
)


def _qualification() -> dict:
    return {
        "skills_snapshot": {
            "availability": "unavailable",
            "reference_ids": [],
            "unavailable_reason": "not_collected",
        },
        "reputation_snapshot": {
            "availability": "unavailable",
            "reference_ids": [],
            "unavailable_reason": "not_collected",
        },
        "prior_project_work_refs": [],
        "external_expertise_refs": [],
    }


async def _admit_human_with_email(
    task_client, monkeypatch, *, subject: str, email: str, verified: bool = True,
) -> str:
    set_dev_actor(monkeypatch, roles="viewer", subject=subject, email=email)
    me = await task_client.get("/api/v1/actors/me", headers=auth_headers())
    assert me.status_code == 200, me.text
    actor_id = me.json()["actor_profile_id"]
    async with db_session.get_session_factory()() as session, session.begin():
        await session.execute(
            update(ActorProfile).where(ActorProfile.id == actor_id).values(contact_email=email)
        )
        await session.execute(
            update(ActorIdentityLink)
            .where(ActorIdentityLink.actor_profile_id == actor_id)
            .values(email_verified=verified, email_observed_issued_at=1_700_000_000)
        )
    return actor_id


async def _grant_flow_test_access_admin(task_client, monkeypatch) -> None:
    """Grant access_administrator to project-manager-subject under the canonical flow-test issuer."""
    async with db_session.get_session_factory()() as session:
        control = await session.get(AuthorityControl, 1)
        assert control is not None and control.bootstrap_grant_id is not None
        grant = await session.get(AdminRoleGrant, control.bootstrap_grant_id)
        assert grant is not None
        boot_link = await session.scalar(
            select(ActorIdentityLink).where(
                ActorIdentityLink.actor_profile_id == grant.target_actor_profile_id,
                ActorIdentityLink.status == "active",
            )
        )
        pm_link = await session.scalar(
            select(ActorIdentityLink).where(
                ActorIdentityLink.issuer == "flow-test",
                ActorIdentityLink.subject == "project-manager-subject",
                ActorIdentityLink.status == "active",
            )
        )
        assert boot_link is not None and pm_link is not None
        pm_actor_id = pm_link.actor_profile_id
        set_dev_actor(monkeypatch, roles="admin", issuer=boot_link.issuer, subject=boot_link.subject)
    resp = await task_client.post(
        "/api/v1/admin-role-grants",
        headers=auth_headers(),
        json={
            "target_actor_profile_id": pm_actor_id,
            "role": "access_administrator",
            "scope_type": "system",
            "reason": "Test canonical-issuer access administrator",
        },
    )
    assert resp.status_code == 201, resp.text
    set_dev_actor(monkeypatch, roles="project_manager", subject="project-manager-subject")


async def test_admin_role_grant_resolves_verified_email_and_prevents_enumeration(
    task_client, monkeypatch,
):
    project = await create_active_project(task_client)
    target_id = await _admit_human_with_email(
        task_client, monkeypatch, subject="email-target-human", email="Alice.Contributor@Example.Test",
    )

    admin_probes, project_probes = [], []
    for probe_email in ("alice.contributor@example.test", "nobody@example.test"):
        denied_admin = await task_client.post(
            "/api/v1/admin-role-grants",
            headers=auth_headers(),
            json={
                "target_actor_email": probe_email, "role": "project_manager",
                "scope_type": "project", "scope_project_id": project["id"], "reason": "Probe",
            },
        )
        admin_probes.append((denied_admin.status_code, denied_admin.json()["error"]["code"]))
        denied_project = await task_client.post(
            f"/api/v1/projects/{project['id']}/role-grants",
            headers=auth_headers(),
            json={
                "target_actor_email": probe_email, "role": "submitter",
                "qualification": _qualification(), "reason": "Probe",
            },
        )
        project_probes.append((denied_project.status_code, denied_project.json()["error"]["code"]))
    assert admin_probes == [(403, "permission_not_granted"), (403, "permission_not_granted")]
    assert project_probes[0] == project_probes[1] and project_probes[0][0] in (403, 404)

    await _grant_flow_test_access_admin(task_client, monkeypatch)
    for bad_body in (
        {"role": "project_manager", "scope_type": "project", "scope_project_id": project["id"], "reason": "None"},
        {
            "target_actor_profile_id": target_id, "target_actor_email": "alice.contributor@example.test",
            "role": "project_manager", "scope_type": "project", "scope_project_id": project["id"], "reason": "Both",
        },
    ):
        resp = await task_client.post("/api/v1/admin-role-grants", headers=auth_headers(), json=bad_body)
        assert resp.status_code == 422, resp.text

    admin_headers = {**auth_headers(), "Idempotency-Key": str(uuid4())}
    admin_body = {
        "target_actor_email": "  alice.contributor@example.test ", "role": "project_manager",
        "scope_type": "project", "scope_project_id": project["id"], "reason": "Grant PM by email",
    }
    issued = await task_client.post("/api/v1/admin-role-grants", headers=admin_headers, json=admin_body)
    assert issued.status_code == 201, issued.text
    replayed = await task_client.post("/api/v1/admin-role-grants", headers=admin_headers, json=admin_body)
    assert replayed.status_code == 201 and replayed.json() == issued.json()


async def test_project_role_grant_resolves_verified_email_and_replays(task_client, monkeypatch):
    project = await create_active_project(task_client)
    bob_id = await _admit_human_with_email(
        task_client, monkeypatch, subject="second-contributor", email="Bob.Worker@Example.Test",
    )
    set_dev_actor(monkeypatch, roles="project_manager", subject="project-manager-subject")
    proj_headers = {**auth_headers(), "Idempotency-Key": str(uuid4())}
    proj_body = {
        "target_actor_email": "bob.worker@example.test",
        "role": "submitter",
        "reason": "Grant submitter by email without explicit qualification",
    }
    issued = await task_client.post(
        f"/api/v1/projects/{project['id']}/role-grants", headers=proj_headers, json=proj_body,
    )
    assert issued.status_code == 201, issued.text
    assert issued.json()["actor_profile_id"] == bob_id and issued.json()["role"] == "submitter"
    replayed = await task_client.post(
        f"/api/v1/projects/{project['id']}/role-grants", headers=proj_headers, json=proj_body,
    )
    assert replayed.status_code == 201 and replayed.json() == issued.json()


async def test_email_grant_resolves_issuer_email_without_verified_flag_and_rejects_ambiguous(
    task_client, monkeypatch,
):
    project = await create_active_project(task_client)
    # 1. Single active human with issuer-observed email and email_verified=False MUST resolve
    # (matching live Flow Identity accounts where email is issuer-owned but email_verified=false).
    unverified_target_id = await _admit_human_with_email(
        task_client, monkeypatch, subject="issuer-email-human", email="LiveUser@Example.Test", verified=False,
    )
    await _grant_flow_test_access_admin(task_client, monkeypatch)
    ok_admin = await task_client.post(
        "/api/v1/admin-role-grants",
        headers=auth_headers(),
        json={
            "target_actor_email": "liveuser@example.test", "role": "project_manager",
            "scope_type": "project", "scope_project_id": project["id"], "reason": "Live issuer email",
        },
    )
    assert ok_admin.status_code == 201, ok_admin.text
    ok_proj = await task_client.post(
        f"/api/v1/projects/{project['id']}/role-grants",
        headers=auth_headers(),
        json={"target_actor_email": "liveuser@example.test", "role": "submitter", "reason": "Live issuer email"},
    )
    assert ok_proj.status_code == 201, ok_proj.text
    assert ok_proj.json()["actor_profile_id"] == unverified_target_id

    # 2. Duplicate active humans sharing an email under the same issuer MUST fail closed with 409.
    for subj in ("dup-email-one", "dup-email-two"):
        await _admit_human_with_email(
            task_client, monkeypatch, subject=subj, email="shared@example.test", verified=False,
        )
    set_dev_actor(monkeypatch, roles="project_manager", subject="project-manager-subject")
    admin_body = {
        "target_actor_email": "shared@example.test", "role": "project_manager",
        "scope_type": "project", "scope_project_id": project["id"], "reason": "Ambiguous",
    }
    proj_body = {
        "target_actor_email": "shared@example.test", "role": "submitter", "reason": "Ambiguous",
    }
    amb_admin = await task_client.post("/api/v1/admin-role-grants", headers=auth_headers(), json=admin_body)
    assert amb_admin.status_code == 409 and amb_admin.json()["error"]["code"] == "target_actor_email_ambiguous"
    amb_proj = await task_client.post(f"/api/v1/projects/{project['id']}/role-grants", headers=auth_headers(), json=proj_body)
    assert amb_proj.status_code == 409 and amb_proj.json()["error"]["code"] == "target_actor_email_ambiguous"
