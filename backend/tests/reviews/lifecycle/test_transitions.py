"""Real Operator authority, immutable phase history and rollback."""

import asyncio
from datetime import timedelta

import pytest
from sqlalchemy import select, text

from sqlalchemy.exc import DBAPIError

from app.db.session import get_session_factory
from app.modules.reviews.api.lifecycle import JointLifecycleUnavailable
from app.modules.reviews.lifecycle.models import JointLifecycleTransition
from app.modules.tasks.models import AuditEvent
from tests.reviews.lifecycle.transition_support import command_for, controller, snapshot, transition


async def test_operator_transitions_and_response_loss_replay(admin_access):
    access = admin_access
    grant = await access.signed.grant(access.admin, access.target)
    receipts = []
    commands = []
    for phase in ("shadow", "live", "draining", "disabled", "shadow", "disabled"):
        command = await command_for(access.target.id, phase)
        commands.append(command)
        receipt = await transition(command)
        receipts.append(receipt)
        assert receipt.generation == len(receipts)
        assert receipt.phase == phase
    before = await snapshot()
    # Replay the original generation-zero request after several transitions.
    assert await transition(commands[0]) == receipts[0]
    assert await snapshot() == before
    async with get_session_factory()() as session:
        rows = list(await session.scalars(select(JointLifecycleTransition).order_by(JointLifecycleTransition.generation)))
        assert len(rows) == 6
        for row, command in zip(rows, commands, strict=True):
            event = await session.get(AuditEvent, row.authorization_decision_event_id)
            assert event.matched_grant_id == grant
            assert event.actor_id == str(access.target.id)
            assert event.resource_id == str(command.singleton_id)
            assert event.correlation_id == str(command.operation_id)
            assert event.after_facts == {"allowed": True, "resource_context_digest": row.resource_context_digest}


async def test_current_manifest_accepts_and_unknown_manifest_denies(admin_access):
    await admin_access.signed.grant(admin_access.admin, admin_access.target)
    await transition(await command_for(admin_access.target.id, "shadow"))
    live = await command_for(admin_access.target.id, "live")
    receipt = await transition(live)
    before = await snapshot()
    invalid = await command_for(admin_access.target.id, "draining",
                                reviewed_manifest_digest="sha256:" + "0" * 64)
    with pytest.raises(JointLifecycleUnavailable, match="lifecycle transition unavailable"):
        await transition(invalid)
    assert await snapshot() == before
    await transition(await command_for(admin_access.target.id, "draining"))
    stopped = await snapshot()
    assert await transition(live) == receipt
    assert await snapshot() == stopped


async def test_invalid_edge_stale_generation_deadline_and_manifest_rollback(admin_access):
    await admin_access.signed.grant(admin_access.admin, admin_access.target)
    original = await command_for(admin_access.target.id, "shadow")
    before = await snapshot()
    for changes in (
        {"target_phase": "live"}, {"expected_generation": 1},
        {"deadline": original.deadline - timedelta(days=1)},
        {"reviewed_manifest_digest": "sha256:" + "0" * 64},
    ):
        from app.modules.reviews.api.lifecycle import JointLifecyclePhase
        if "target_phase" in changes:
            changes["target_phase"] = JointLifecyclePhase(changes["target_phase"])
        command = original.model_copy(update=changes)
        with pytest.raises(JointLifecycleUnavailable):
            await transition(command)
        assert await snapshot() == before
    assert (await transition(original)).generation == 1


@pytest.mark.parametrize("target_phase", ["shadow", "live"])
async def test_caller_rollback_removes_authority_history_and_phase(admin_access, target_phase):
    grant = await admin_access.signed.grant(admin_access.admin, admin_access.target)
    if target_phase == "live":
        await transition(await command_for(admin_access.target.id, "shadow"))
    command = await command_for(admin_access.target.id, target_phase)
    before = await snapshot()
    async with get_session_factory()() as session:
        await session.begin()
        await controller(session, command).transition(command)
        if target_phase == "live":
            assert await session.scalar(text("SELECT fulfillment_source_instance_id "
                "FROM public.joint_lifecycle_release_control")) is not None
        # The lifecycle-only NO KEY UPDATE lock still excludes suspension,
        # identity unlinking and grant revocation until the caller finishes.
        for table, identifier in (
            ("actor_profiles", command.actor_profile_id),
            ("actor_identity_links", command.identity_link_id),
            ("admin_role_grants", grant),
        ):
            async with get_session_factory()() as contender:
                with pytest.raises(DBAPIError, match="could not obtain lock"):
                    await contender.execute(text(
                        f"SELECT id FROM public.{table} WHERE id=:id FOR UPDATE NOWAIT"
                    ), {"id": identifier})
        await session.rollback()
    assert await snapshot() == before
    async with get_session_factory()() as session:
        assert await session.scalar(text("SELECT fulfillment_source_instance_id "
            "FROM public.joint_lifecycle_release_control")) is None
    assert (await transition(command)).generation == command.expected_generation + 1


async def test_no_operator_revoked_operator_and_operation_collision(admin_access):
    from app.modules.authorization.runtime import PreparedAuthorizationUnsupported

    command = await command_for(admin_access.target.id, "shadow")
    before = await snapshot()
    with pytest.raises(PreparedAuthorizationUnsupported):
        await transition(command)
    assert await snapshot() == before
    grant = await admin_access.signed.grant(admin_access.admin, admin_access.target)
    receipt = await transition(command)
    before = await snapshot()
    with pytest.raises(JointLifecycleUnavailable, match="conflicts"):
        await transition(command.model_copy(update={"reason": "different request"}))
    assert await snapshot() == before
    assert await transition(command) == receipt
    response = await admin_access.signed.revoke(admin_access.admin, grant)
    assert response.status_code == 200, response.text
    before = await snapshot()
    with pytest.raises(PreparedAuthorizationUnsupported):
        await transition(command)
    assert await snapshot() == before
    replacement = await admin_access.signed.grant(admin_access.admin, admin_access.target)
    assert replacement != grant
    # Fresh authority permits replay; the original revoked grant remains part
    # of the immutable historical receipt, not rewritten to today's grant.
    assert await transition(command) == receipt
    assert await snapshot() == before


async def test_transition_replay_does_not_issue_sql_writes(admin_access):
    from sqlalchemy import event

    await admin_access.signed.grant(admin_access.admin, admin_access.target)
    command = await command_for(admin_access.target.id, "shadow")
    async with get_session_factory()() as clock:
        now = await clock.scalar(text("SELECT pg_catalog.clock_timestamp()"))
    command = command.model_copy(update={"deadline": now + timedelta(seconds=5)})
    original = await transition(command)
    async with get_session_factory()() as clock:
        now = await clock.scalar(text("SELECT pg_catalog.clock_timestamp()"))
    await asyncio.sleep(max(0, (command.deadline - now).total_seconds()) + 0.05)
    engine = get_session_factory().kw["bind"].sync_engine
    writes = []

    def observe(_connection, _cursor, statement, _parameters, _context, _many):
        if statement.lstrip().split(None, 1)[0].upper() in {"INSERT", "UPDATE", "DELETE"}:
            writes.append(statement)

    event.listen(engine, "before_cursor_execute", observe)
    try:
        assert await transition(command) == original
    finally:
        event.remove(engine, "before_cursor_execute", observe)
    assert writes == []


async def test_shared_reset_restores_activated_controller(admin_access, isolated_database_env):
    from tests.conftest import _reset_test_database_state

    before = (await snapshot())["control"][0]
    await admin_access.signed.grant(admin_access.admin, admin_access.target)
    await transition(await command_for(admin_access.target.id, "shadow"))
    await transition(await command_for(admin_access.target.id, "live"))
    activated = await snapshot()
    assert len(activated["history"]) == 2
    for _ in range(2):
        await _reset_test_database_state(isolated_database_env)
        after = await snapshot()
        assert after["control"] == [before]
        assert after["history"] == after["events"] == []
        async with get_session_factory()() as session:
            assert await session.scalar(text("""
                SELECT count(*) FROM pg_catalog.pg_trigger
                WHERE tgrelid IN ('public.joint_lifecycle_release_control'::regclass,
                    'public.joint_lifecycle_transitions'::regclass, 'public.audit_events'::regclass)
                  AND tgenabled <> 'O'
            """)) == 0
            with pytest.raises(DBAPIError, match="transition custody invalid"):
                await session.execute(text(
                    "UPDATE public.joint_lifecycle_release_control SET phase='live',generation=1"
                ))


async def test_transition_refreshes_controller_cached_before_another_commit(admin_access):
    from app.modules.reviews.lifecycle.models import JointLifecycleReleaseControl

    await admin_access.signed.grant(admin_access.admin, admin_access.target)
    async with get_session_factory()() as session:
        cached = await session.scalar(select(JointLifecycleReleaseControl))
        assert (cached.phase, cached.generation) == ("disabled", 0)
        await session.commit()
        advanced = await transition(await command_for(admin_access.target.id, "shadow"))
        assert advanced.generation == 1
        command = await command_for(admin_access.target.id, "disabled")
        assert (cached.phase, cached.generation) == ("disabled", 0)
        async with session.begin():
            receipt = await controller(session, command).transition(command)
        assert (cached.phase, cached.generation) == ("disabled", 2)
    async with get_session_factory()() as session:
        stored = await session.get(JointLifecycleReleaseControl, command.singleton_id)
        history = await session.scalar(select(JointLifecycleTransition).where(
            JointLifecycleTransition.operation_id == command.operation_id,
        ))
        assert (stored.phase, stored.generation, stored.transition_id) == ("disabled", 2, history.id)
        assert (history.previous_phase, history.phase) == ("shadow", "disabled")
        assert history.authorization_decision_event_id == str(receipt.authorization_decision_event_id)


async def test_public_review_lifecycle_api_denies_unauthenticated_and_non_system_operators(
    admin_access,
):
    from uuid import uuid4
    from tests.authorization.admin_access.support import authority_events, create_project

    access = admin_access
    client = access.signed.client
    project_manager = await access.signed.actor("project-manager", roles=("viewer",))
    project_id = await create_project("project-scope-manager")
    await access.signed.grant(
        access.admin,
        project_manager,
        role="project_manager",
        project_id=project_id,
    )
    revoked_operator = await access.signed.actor("revoked-operator", roles=("viewer",))
    op_grant_id = await access.signed.grant(access.admin, revoked_operator, role="operator")
    assert (await access.signed.revoke(access.admin, op_grant_id)).status_code == 200

    body = {
        "expected_generation": 0,
        "current_phase": "disabled",
        "target_phase": "shadow",
        "reason": "Unauthorized transition attempt",
    }
    assert (await client.get("/api/v1/operations/review-lifecycle")).status_code == 401
    assert (
        await client.post(
            "/api/v1/operations/review-lifecycle/transition",
            headers={"Idempotency-Key": str(uuid4())},
            json=body,
        )
    ).status_code == 401

    for denied_actor in (access.admin, project_manager, revoked_operator):
        assert (
            await client.get("/api/v1/operations/review-lifecycle", headers=denied_actor.headers)
        ).status_code == 403
        denied_post = await client.post(
            "/api/v1/operations/review-lifecycle/transition",
            headers=denied_actor.headers | {"Idempotency-Key": str(uuid4())},
            json=body,
        )
        assert denied_post.status_code == 403
        assert denied_post.json()["error"]["code"] == "forbidden"

    denied_events = await authority_events(
        action="review.lifecycle.activation.manage",
        event_type="SensitiveAuthorizationDenied",
    )
    assert len(denied_events) == 6
    assert {e.actor_id for e in denied_events} == {
        str(access.admin.id),
        str(project_manager.id),
        str(revoked_operator.id),
    }


async def test_public_review_lifecycle_api_denies_suspended_operator_with_audit(admin_access):
    from uuid import uuid4
    from tests.authorization.admin_access.support import authority_events

    access = admin_access
    client = access.signed.client
    await access.signed.grant(access.admin, access.target, role="operator")
    suspend = await client.post(
        f"/api/v1/actors/{access.target.id}/suspend",
        headers=access.admin.headers | {"Idempotency-Key": str(uuid4())},
        json={"reason": "Suspended operator lifecycle test"},
    )
    assert suspend.status_code == 200, suspend.text
    assert (
        await client.get("/api/v1/operations/review-lifecycle", headers=access.target.headers)
    ).status_code == 403
    denied_post = await client.post(
        "/api/v1/operations/review-lifecycle/transition",
        headers=access.target.headers | {"Idempotency-Key": str(uuid4())},
        json={
            "expected_generation": 0,
            "current_phase": "disabled",
            "target_phase": "shadow",
            "reason": "Suspended operator attempt",
        },
    )
    assert denied_post.status_code == 403
    events = await authority_events(
        action="review.lifecycle.activation.manage",
        event_type="SensitiveAuthorizationDenied",
    )
    assert len(events) == 2
    assert all(e.denial_code == "actor_suspended" for e in events)


async def test_public_review_lifecycle_api_denies_service_revoked_link_and_deactivated_with_audit(
    admin_access,
):
    from uuid import uuid4
    from app.modules.actors.api import ServiceIdentity
    from tests.authentication.support import issue_asymmetric_token
    from tests.authorization.admin_access.support import authority_events

    access = admin_access
    client = access.signed.client
    svc_sub = f"lifecycle-denied-svc-{uuid4().hex}"
    svc_resp = await client.post(
        "/api/v1/service-actors",
        headers=access.admin.headers | {"Idempotency-Key": str(uuid4())},
        json={
            "service_identity": ServiceIdentity.REVIEW_PROJECTION.value,
            "subject": svc_sub,
            "reason": "Negative lifecycle service test",
        },
    )
    assert svc_resp.status_code == 201, svc_resp.text
    svc_headers = {
        "Authorization": "Bearer "
        + issue_asymmetric_token(
            access.signed.private_key,
            scope="workstream:service",
            claims={"sub": svc_sub, "subject_kind": "service", "roles": ["operator"]},
        )
    }

    unlinked = await access.signed.actor("revoked-link-op", roles=("viewer",))
    await access.signed.grant(access.admin, unlinked, role="operator")
    async with get_session_factory()() as session:
        link_id = await session.scalar(
            text("SELECT id FROM public.actor_identity_links WHERE actor_profile_id = :aid"),
            {"aid": str(unlinked.id)},
        )
    assert (
        await client.post(
            f"/api/v1/actor-identity-links/{link_id}/revoke",
            headers=access.admin.headers | {"Idempotency-Key": str(uuid4())},
            json={"reason": "Revoked link lifecycle test"},
        )
    ).status_code == 200

    deactivated = await access.signed.actor("deactivated-op", roles=("viewer",))
    await access.signed.grant(access.admin, deactivated, role="operator")
    assert (
        await client.post(
            f"/api/v1/actors/{deactivated.id}/deactivate",
            headers=access.admin.headers | {"Idempotency-Key": str(uuid4())},
            json={"reason": "Deactivated operator lifecycle test"},
        )
    ).status_code == 200

    body = {
        "expected_generation": 0,
        "current_phase": "disabled",
        "target_phase": "shadow",
        "reason": "Denied principal lifecycle attempt",
    }
    for headers in (svc_headers, unlinked.headers, deactivated.headers):
        assert (await client.get("/api/v1/operations/review-lifecycle", headers=headers)).status_code == 403
        assert (
            await client.post(
                "/api/v1/operations/review-lifecycle/transition",
                headers=headers | {"Idempotency-Key": str(uuid4())},
                json=body,
            )
        ).status_code == 403

    events = await authority_events(
        action="review.lifecycle.activation.manage",
        event_type="SensitiveAuthorizationDenied",
    )
    assert len(events) == 6
    assert sorted(e.denial_code for e in events) == [
        "actor_deactivated",
        "actor_deactivated",
        "identity_link_revoked",
        "identity_link_revoked",
        "permission_not_granted",
        "permission_not_granted",
    ]


async def test_public_review_lifecycle_api_allows_status_read_and_concurrent_replay(admin_access):
    from uuid import uuid4
    from tests.authorization.admin_access.support import authority_events

    access = admin_access
    client = access.signed.client
    await access.signed.grant(access.admin, access.target, role="operator")
    op = access.target

    status_resp = await client.get("/api/v1/operations/review-lifecycle", headers=op.headers)
    assert status_resp.status_code == 200, status_resp.text
    assert status_resp.json()["phase"] == "disabled"
    assert (
        await authority_events(
            action="review.lifecycle.activation.manage",
            event_type="SensitiveAuthorizationAllowed",
        )
        == []
    )

    op_key = str(uuid4())
    body = {
        "expected_generation": 0,
        "current_phase": "disabled",
        "target_phase": "shadow",
        "reason": "Concurrent replay drill",
    }
    r_a, r_b = await asyncio.gather(
        client.post(
            "/api/v1/operations/review-lifecycle/transition",
            headers=op.headers | {"Idempotency-Key": op_key},
            json=body,
        ),
        client.post(
            "/api/v1/operations/review-lifecycle/transition",
            headers=op.headers | {"Idempotency-Key": op_key},
            json=body,
        ),
    )
    assert {r_a.status_code, r_b.status_code} == {200, 201}, (r_a.text, r_b.text)
    ja, jb = r_a.json(), r_b.json()
    assert {ja["replayed"], jb["replayed"]} == {False, True}
    assert ja["authorization_decision_event_id"] == jb["authorization_decision_event_id"]


async def test_public_review_lifecycle_api_validation_revocation_and_cross_operator_conflict(
    admin_access,
):
    from uuid import uuid4
    from tests.authorization.admin_access.support import authority_events

    access = admin_access
    client = access.signed.client
    grant_1 = await access.signed.grant(access.admin, access.target, role="operator")
    op_2 = await access.signed.actor("second-operator", roles=("viewer",))
    await access.signed.grant(access.admin, op_2, role="operator")

    for invalid_body in (
        {"expected_generation": 0, "current_phase": "disabled", "target_phase": "disabled", "reason": "x"},
        {"expected_generation": 0, "current_phase": "shadow", "target_phase": "live", "reason": "x"},
        {"expected_generation": 0, "current_phase": "disabled", "target_phase": "shadow", "reason": "   "},
        {"expected_generation": 0, "current_phase": "disabled", "target_phase": "shadow", "reason": "stop\x00now"},
        {"expected_generation": 0, "current_phase": "disabled", "target_phase": "shadow", "reason": "a" * 513},
    ):
        resp = await client.post(
            "/api/v1/operations/review-lifecycle/transition",
            headers=access.target.headers | {"Idempotency-Key": str(uuid4())},
            json=invalid_body,
        )
        assert resp.status_code == 422

    op_key = str(uuid4())
    valid_body = {
        "expected_generation": 0,
        "current_phase": "disabled",
        "target_phase": "shadow",
        "reason": "Cross-operator and post-revocation test",
    }
    first = await client.post(
        "/api/v1/operations/review-lifecycle/transition",
        headers=access.target.headers | {"Idempotency-Key": op_key},
        json=valid_body,
    )
    assert first.status_code == 201

    cross_op = await client.post(
        "/api/v1/operations/review-lifecycle/transition",
        headers=op_2.headers | {"Idempotency-Key": op_key},
        json=valid_body,
    )
    assert cross_op.status_code == 409
    assert cross_op.json()["error"]["code"] == "lifecycle_transition_conflict"

    assert (await access.signed.revoke(access.admin, grant_1)).status_code == 200
    after_revoke = await client.post(
        "/api/v1/operations/review-lifecycle/transition",
        headers=access.target.headers | {"Idempotency-Key": op_key},
        json=valid_body,
    )
    assert after_revoke.status_code == 403
    denied = await authority_events(
        action="review.lifecycle.activation.manage",
        event_type="SensitiveAuthorizationDenied",
    )
    assert len(denied) == 1
    assert denied[0].actor_id == str(access.target.id)


async def test_public_review_lifecycle_api_replay_conflict_and_stale_generation(admin_access):
    from uuid import uuid4

    access = admin_access
    client = access.signed.client
    grant_id = await access.signed.grant(access.admin, access.target)
    op = access.target

    s0 = (await client.get("/api/v1/operations/review-lifecycle", headers=op.headers)).json()
    assert (s0["phase"], s0["generation"], s0["new_effects_enabled"]) == ("disabled", 0, False)
    assert s0["allowed_next_phases"] == ["shadow"]

    invalid_edge = await client.post(
        "/api/v1/operations/review-lifecycle/transition",
        headers=op.headers | {"Idempotency-Key": str(uuid4())},
        json={
            "expected_generation": 0,
            "current_phase": "disabled",
            "target_phase": "live",
            "reason": "Invalid jump straight to live",
        },
    )
    assert invalid_edge.status_code == 409
    assert invalid_edge.json()["error"]["code"] == "lifecycle_transition_unavailable"

    op_key = str(uuid4())
    shadow_body = {
        "expected_generation": 0,
        "current_phase": "disabled",
        "target_phase": "shadow",
        "reason": "Enter shadow mode via public API",
    }
    t1 = await client.post(
        "/api/v1/operations/review-lifecycle/transition",
        headers=op.headers | {"Idempotency-Key": op_key},
        json=shadow_body,
    )
    assert t1.status_code == 201, t1.text
    r1 = t1.json()
    assert (r1["operation_id"], r1["phase"], r1["generation"], r1["replayed"]) == (
        op_key,
        "shadow",
        1,
        False,
    )

    t1_replay = await client.post(
        "/api/v1/operations/review-lifecycle/transition",
        headers=op.headers | {"Idempotency-Key": op_key},
        json=shadow_body,
    )
    assert t1_replay.status_code == 200, t1_replay.text
    r1_rep = t1_replay.json()
    assert r1_rep["replayed"] is True
    assert r1_rep["authorization_decision_event_id"] == r1["authorization_decision_event_id"]

    t1_conflict = await client.post(
        "/api/v1/operations/review-lifecycle/transition",
        headers=op.headers | {"Idempotency-Key": op_key},
        json=shadow_body | {"reason": "Different reason on same key"},
    )
    assert t1_conflict.status_code == 409
    assert t1_conflict.json()["error"]["code"] == "lifecycle_transition_conflict"

    stale_gen = await client.post(
        "/api/v1/operations/review-lifecycle/transition",
        headers=op.headers | {"Idempotency-Key": str(uuid4())},
        json=shadow_body,
    )
    assert stale_gen.status_code == 409
    assert stale_gen.json()["error"]["code"] == "lifecycle_transition_unavailable"

    async with get_session_factory()() as session:
        event = await session.get(AuditEvent, r1["authorization_decision_event_id"])
        assert event is not None
        assert event.matched_grant_id == grant_id
        assert event.action_id == "review.lifecycle.activation.manage"


async def test_public_review_lifecycle_api_walks_full_phase_graph_with_status(admin_access):
    from uuid import uuid4

    access = admin_access
    client = access.signed.client
    await access.signed.grant(access.admin, access.target)
    op = access.target

    walk = [
        (0, "disabled", "shadow", False, ["live", "disabled"]),
        (1, "shadow", "live", True, ["draining"]),
        (2, "live", "draining", False, ["disabled"]),
        (3, "draining", "disabled", False, ["shadow"]),
    ]
    for exp_gen, cur_phase, tgt_phase, effects_on, expected_next in walk:
        key = str(uuid4())
        resp = await client.post(
            "/api/v1/operations/review-lifecycle/transition",
            headers=op.headers | {"Idempotency-Key": key},
            json={
                "expected_generation": exp_gen,
                "current_phase": cur_phase,
                "target_phase": tgt_phase,
                "reason": f"Transition {cur_phase} -> {tgt_phase}",
            },
        )
        assert resp.status_code == 201, resp.text
        body = resp.json()
        assert (body["phase"], body["generation"], body["new_effects_enabled"]) == (
            tgt_phase,
            exp_gen + 1,
            effects_on,
        )
        cur_status = await client.get("/api/v1/operations/review-lifecycle", headers=op.headers)
        assert cur_status.status_code == 200
        st = cur_status.json()
        assert (st["phase"], st["generation"], st["new_effects_enabled"]) == (
            tgt_phase,
            exp_gen + 1,
            effects_on,
        )
        assert st["allowed_next_phases"] == expected_next
        assert st["last_transition_operation_id"] == key
