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


async def test_admin_and_project_role_grants_resolve_verified_email_and_reject_invalid_selectors(
    task_client, monkeypatch,
):
    project = await create_active_project(task_client)

    # Admit target human with verified Flow Identity email under flow-test issuer.
    set_dev_actor(
        monkeypatch,
        roles="viewer",
        subject="email-target-human",
        email="Alice.Contributor@Example.Test",
    )
    me_resp = await task_client.get("/api/v1/actors/me", headers=auth_headers())
    assert me_resp.status_code == 200, me_resp.text
    target_id = me_resp.json()["actor_profile_id"]
    async with db_session.get_session_factory()() as session, session.begin():
        await session.execute(
            update(ActorProfile)
            .where(ActorProfile.id == target_id)
            .values(contact_email="Alice.Contributor@Example.Test")
        )
        await session.execute(
            update(ActorIdentityLink)
            .where(ActorIdentityLink.actor_profile_id == target_id)
            .values(email_verified=True, email_observed_issued_at=1_700_000_000)
        )

    # Unauthorized caller must get identical (status_code, error.code) for existing and unknown emails.
    admin_probes = []
    project_probes = []
    for probe_email in ("alice.contributor@example.test", "nobody@example.test"):
        denied_admin = await task_client.post(
            "/api/v1/admin-role-grants",
            headers=auth_headers(),
            json={
                "target_actor_email": probe_email,
                "role": "project_manager",
                "scope_type": "project",
                "scope_project_id": project["id"],
                "reason": "Unauthorized probe",
            },
        )
        admin_probes.append((denied_admin.status_code, denied_admin.json()["error"]["code"]))
        denied_project = await task_client.post(
            f"/api/v1/projects/{project['id']}/role-grants",
            headers=auth_headers(),
            json={
                "target_actor_email": probe_email,
                "role": "submitter",
                "qualification": _qualification(),
                "reason": "Unauthorized probe",
            },
        )
        project_probes.append((denied_project.status_code, denied_project.json()["error"]["code"]))
    assert admin_probes == [
        (403, "permission_not_granted"),
        (403, "permission_not_granted"),
    ]
    assert project_probes[0] == project_probes[1]
    assert project_probes[0][0] in (403, 404)

    # Switch to canonical-issuer access administrator and verify schema validation (neither / both -> 422).
    await _grant_flow_test_access_admin(task_client, monkeypatch)

    neither = await task_client.post(
        "/api/v1/admin-role-grants",
        headers=auth_headers(),
        json={
            "role": "project_manager",
            "scope_type": "project",
            "scope_project_id": project["id"],
            "reason": "Missing target",
        },
    )
    assert neither.status_code == 422, neither.text

    both = await task_client.post(
        "/api/v1/admin-role-grants",
        headers=auth_headers(),
        json={
            "target_actor_profile_id": target_id,
            "target_actor_email": "alice.contributor@example.test",
            "role": "project_manager",
            "scope_type": "project",
            "scope_project_id": project["id"],
            "reason": "Both selectors",
        },
    )
    assert both.status_code == 422, both.text

    # Issue project_manager admin grant by case-insensitive verified email + verify idempotent replay.
    admin_key = str(uuid4())
    admin_headers = {**auth_headers(), "Idempotency-Key": admin_key}
    admin_body = {
        "target_actor_email": "  alice.contributor@example.test ",
        "role": "project_manager",
        "scope_type": "project",
        "scope_project_id": project["id"],
        "reason": "Grant project manager by email",
    }
    issued_admin = await task_client.post(
        "/api/v1/admin-role-grants",
        headers=admin_headers,
        json=admin_body,
    )
    assert issued_admin.status_code == 201, issued_admin.text
    replayed_admin = await task_client.post(
        "/api/v1/admin-role-grants",
        headers=admin_headers,
        json=admin_body,
    )
    assert replayed_admin.status_code == 201, replayed_admin.text
    assert replayed_admin.json() == issued_admin.json()

    # Admit a second contributor with verified email.
    set_dev_actor(
        monkeypatch,
        roles="viewer",
        subject="second-contributor",
        email="Bob.Worker@Example.Test",
    )
    bob_me = await task_client.get("/api/v1/actors/me", headers=auth_headers())
    assert bob_me.status_code == 200, bob_me.text
    bob_id = bob_me.json()["actor_profile_id"]
    async with db_session.get_session_factory()() as session, session.begin():
        await session.execute(
            update(ActorProfile)
            .where(ActorProfile.id == bob_id)
            .values(contact_email="Bob.Worker@Example.Test")
        )
        await session.execute(
            update(ActorIdentityLink)
            .where(ActorIdentityLink.actor_profile_id == bob_id)
            .values(email_verified=True, email_observed_issued_at=1_700_000_000)
        )

    # Newly granted project_manager grants a submitter project role by verified email.
    set_dev_actor(
        monkeypatch,
        roles="viewer",
        subject="email-target-human",
        email="Alice.Contributor@Example.Test",
    )
    proj_key = str(uuid4())
    proj_headers = {**auth_headers(), "Idempotency-Key": proj_key}
    proj_body = {
        "target_actor_email": "bob.worker@example.test",
        "role": "submitter",
        "qualification": _qualification(),
        "reason": "Grant submitter by email",
    }
    issued_proj = await task_client.post(
        f"/api/v1/projects/{project['id']}/role-grants",
        headers=proj_headers,
        json=proj_body,
    )
    assert issued_proj.status_code == 201, issued_proj.text
    assert issued_proj.json()["actor_profile_id"] == bob_id
    assert issued_proj.json()["role"] == "submitter"

    replayed_proj = await task_client.post(
        f"/api/v1/projects/{project['id']}/role-grants",
        headers=proj_headers,
        json=proj_body,
    )
    assert replayed_proj.status_code == 201, replayed_proj.text
    assert replayed_proj.json() == issued_proj.json()


async def test_email_grant_rejects_unverified_and_ambiguous_emails_on_both_surfaces(
    task_client, monkeypatch,
):
    project = await create_active_project(task_client)

    # Admit two humans with the same email under flow-test, initially unverified.
    ids = []
    for subj in ("dup-email-one", "dup-email-two"):
        set_dev_actor(monkeypatch, roles="viewer", subject=subj, email="shared@example.test")
        me = await task_client.get("/api/v1/actors/me", headers=auth_headers())
        assert me.status_code == 200, me.text
        ids.append(me.json()["actor_profile_id"])

    async with db_session.get_session_factory()() as session, session.begin():
        await session.execute(
            update(ActorProfile)
            .where(ActorProfile.id.in_(ids))
            .values(contact_email="shared@example.test")
        )
        await session.execute(
            update(ActorIdentityLink)
            .where(ActorIdentityLink.actor_profile_id.in_(ids))
            .values(email_verified=False, email_observed_issued_at=1_700_000_000)
        )

    await _grant_flow_test_access_admin(task_client, monkeypatch)

    # Unverified email must NOT resolve on either admin or project role grants.
    unverified_admin = await task_client.post(
        "/api/v1/admin-role-grants",
        headers=auth_headers(),
        json={
            "target_actor_email": "shared@example.test",
            "role": "project_manager",
            "scope_type": "project",
            "scope_project_id": project["id"],
            "reason": "Should fail because unverified",
        },
    )
    assert unverified_admin.status_code == 404, unverified_admin.text

    unverified_proj = await task_client.post(
        f"/api/v1/projects/{project['id']}/role-grants",
        headers=auth_headers(),
        json={
            "target_actor_email": "shared@example.test",
            "role": "submitter",
            "qualification": _qualification(),
            "reason": "Should fail because unverified",
        },
    )
    assert unverified_proj.status_code == 404, unverified_proj.text

    # Mark both verified -> ambiguous email must fail closed with 409 on BOTH endpoints.
    async with db_session.get_session_factory()() as session, session.begin():
        await session.execute(
            update(ActorIdentityLink)
            .where(ActorIdentityLink.actor_profile_id.in_(ids))
            .values(email_verified=True)
        )
    ambiguous_admin = await task_client.post(
        "/api/v1/admin-role-grants",
        headers=auth_headers(),
        json={
            "target_actor_email": "shared@example.test",
            "role": "project_manager",
            "scope_type": "project",
            "scope_project_id": project["id"],
            "reason": "Should fail because ambiguous",
        },
    )
    assert ambiguous_admin.status_code == 409, ambiguous_admin.text
    assert ambiguous_admin.json()["error"]["code"] == "target_actor_email_ambiguous"

    ambiguous_proj = await task_client.post(
        f"/api/v1/projects/{project['id']}/role-grants",
        headers=auth_headers(),
        json={
            "target_actor_email": "shared@example.test",
            "role": "submitter",
            "qualification": _qualification(),
            "reason": "Should fail because ambiguous",
        },
    )
    assert ambiguous_proj.status_code == 409, ambiguous_proj.text
    assert ambiguous_proj.json()["error"]["code"] == "target_actor_email_ambiguous"
