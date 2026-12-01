"""Nonlocking, project-exact single-snapshot observations with no false-zero recovery."""

from datetime import datetime, timedelta, timezone
import json

from app.core.hashing import canonical_json_hash
from app.core.identifiers import new_record_id

import pytest
from sqlalchemy import select, text, event as sqlalchemy_event
from sqlalchemy.exc import SQLAlchemyError

from app.adapters.outbox import outbox_delivery, outbox_family_drain
from app.modules.outbox.api import (
    DeliveryPersistenceError,
    DeliveryReceipt,
    DeliveryUnavailable,
    FinalizationCause,
    HandlerOutcome,
)
from app.modules.outbox.delivery import _encode, _outcome
from app.modules.outbox.delivery_repository import DeliveryRepository
from app.modules.outbox.models import OutboxDeliveryAttempt, OutboxEvent
from app.modules.outbox.registry import HandlerRegistry
from project_create_fixtures import seed_historical_project


async def test_drain_uses_one_snapshot_and_exact_project(delivery_harness):
    h = delivery_harness
    foreign = new_record_id()
    async with h.factory() as session, session.begin():
        await seed_historical_project(
            session,
            project_id=str(foreign),
            name="Foreign outbox",
            slug=f"foreign-{foreign}",
            status="active",
        )
    await h.append(project_id=foreign, event_type="ForeignOnly")
    pending = await h.append()
    await h.append(event_type="Unregistered")
    retry = await h.claim()
    h.result = HandlerOutcome.RETRY
    await h.delivery.invoke(retry)
    invoked = await h.claim()
    await h.delivery._begin_invocation(invoked)
    unknown = await h.claim()
    await h.delivery._begin_invocation(unknown)
    await h.delivery.finalize(unknown, FinalizationCause.UNKNOWN)
    statements = []
    async with h.factory() as blocker, blocker.begin():
        await DeliveryRepository(blocker).event(pending.event_id, h.project, lock=True)
        bind = h.factory.kw["bind"].sync_engine

        def capture(conn, cursor, statement, parameters, context, executemany):
            statements.append(statement)

        sqlalchemy_event.listen(bind, "before_cursor_execute", capture)
        try:
            observation = await h.delivery.drain(h.project)
        finally:
            sqlalchemy_event.remove(bind, "before_cursor_execute", capture)
    assert len(statements) == 1
    assert "FOR UPDATE" not in statements[0].upper()
    assert (observation.pending, observation.claimed, observation.retryable) == (2, 1, 1)
    assert (
        observation.invoked,
        observation.unresolved,
        observation.unsupported,
        observation.dead_letter,
    ) == (1, 1, 1, 1)
    assert observation.project_id == h.project
    other = await h.delivery.drain(foreign)
    assert other.pending == other.unsupported == 1
    assert other.invoked == other.unresolved == other.retryable == other.dead_letter == 0


async def test_drain_failure_never_returns_zero(delivery_harness, monkeypatch):
    from sqlalchemy.ext.asyncio import AsyncSession

    h = delivery_harness
    await h.append()

    async def failed(*args, **kwargs):
        raise SQLAlchemyError("private connection data")

    monkeypatch.setattr(AsyncSession, "execute", failed)
    with pytest.raises(DeliveryPersistenceError, match="^outbox_observation_failed$"):
        await h.delivery.drain(h.project)


async def test_candidates_are_bounded_nonlocking_selectors_with_expired_recovery(delivery_harness):
    from app.modules.outbox.registry import HandlerRegistry
    h = delivery_harness
    pending = [await h.append() for _ in range(3)]
    await h.append(event_type="Unsupported")
    expired = await h.claim()
    async with h.factory() as session:
        await session.execute(text("select pg_sleep(3.05)"))
    statements = []
    bind = h.factory.kw["bind"].sync_engine

    def capture(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    sqlalchemy_event.listen(bind, "before_cursor_execute", capture)
    try:
        first = await h.delivery.candidates(limit=2)
        second = await h.delivery.candidates(limit=2, after=first.next_after)
    finally:
        sqlalchemy_event.remove(bind, "before_cursor_execute", capture)
    expected = sorted([event.event_id for event in pending] + [expired.event_id])
    assert [item.event_id for item in first.items + second.items] == expected
    assert first.next_after == expected[1] and second.next_after is None
    assert {item.project_id for item in first.items + second.items} == {h.project}
    assert len(statements) == 2
    for statement in statements:
        selected = statement.split("FROM")[0].lower()
        assert "payload" not in selected and "claim_owner" not in selected
        assert "FOR UPDATE" not in statement
    # Empty registry discovers nothing and refuses recovery; registered owner recovers.
    empty = h.build(HandlerRegistry([]))
    assert (await empty.candidates()).items == ()
    assert await empty.recover(expired.event_id, h.project) is None
    assert await empty.deliver(expired.event_id, h.project, "recovery") is None
    with pytest.raises(DeliveryUnavailable):
        await empty.finalize(expired, FinalizationCause.EXPIRED)
    assert h.handled == []
    recovered = await h.delivery.deliver(expired.event_id, h.project, "owner-recovery")
    assert recovered is not None
    assert json.loads(recovered.outcome_json)["error_code"] == "LEASE_EXPIRED_BEFORE_INVOKE"
    assert h.handled == []


@pytest.mark.parametrize("kwargs", [{"limit": 0}, {"limit": 501}, {"limit": True}, {"after": "bad"}])
async def test_candidate_bounds_reject_before_database(delivery_harness, monkeypatch, kwargs):
    h = delivery_harness
    def forbidden():
        pytest.fail("invalid selector opened a session")
    monkeypatch.setattr(h.delivery, "_sessions", forbidden)
    with pytest.raises(DeliveryUnavailable):
        await h.delivery.candidates(**kwargs)


async def _custody_snapshot(factory, event_id):
    """Capture exact event and attempt rows to prove foreign-registry non-mutation."""
    async with factory() as session:
        event = await session.get(OutboxEvent, event_id)
        attempts = (
            await session.scalars(
                select(OutboxDeliveryAttempt)
                .where(OutboxDeliveryAttempt.event_id == event_id)
                .order_by(OutboxDeliveryAttempt.claim_generation)
            )
        ).all()
        return (
            (event.delivery_state, event.claim_generation, event.last_error_code, event.finalized_at),
            [(a.claim_generation, a.stage, a.outcome_digest, a.finalize_decision_event_id) for a in attempts],
        )


def _valid_expired_receipt(claim, invoked_at, options):
    """Build an independently valid receipt to prove _finalize's locked registry guard."""
    completed_at = claim.claim_expires_at + timedelta(milliseconds=100)
    value = _outcome(claim, invoked_at, FinalizationCause.EXPIRED, completed_at, options, False)
    return DeliveryReceipt(
        claim=claim,
        outcome_json=_encode(value),
        outcome_digest=canonical_json_hash(value),
    )


@pytest.mark.parametrize("invoked", [False, True])
async def test_two_registry_partition_blocks_foreign_recovery_and_direct_finalize(
    delivery_harness, invoked: bool
):
    """Foreign, wrong-version, empty and excluded registries cannot mutate another's claims."""
    from tests.outbox.conftest import TracedPort

    h = delivery_harness
    other_calls = []

    async def other_handler(envelope):
        other_calls.append(envelope)
        return HandlerOutcome.ACKNOWLEDGE

    foreign = h.build(HandlerRegistry([("OtherFamily", 1, other_handler)]))
    wrong_version = h.build(HandlerRegistry([("ContributionRecorded", 2, other_handler)]))
    empty = h.build(HandlerRegistry([]))
    excluded = outbox_delivery(
        h.factory,
        authorization_factory=lambda session: TracedPort(h, session),
        registry=HandlerRegistry([("ContributionRecorded", 1, other_handler)]),
        options=h.options,
        excluded_events=frozenset({("ContributionRecorded", 1)}),
    )
    intruders = (foreign, wrong_version, empty, excluded)

    # Live (unexpired) claim with a 30s lease: non-owning registries cannot invoke.
    long_options = h.options.model_copy(update={"lease_seconds": 30, "handler_timeout_seconds": 2})
    long_owner = outbox_delivery(
        h.factory,
        authorization_factory=lambda session: TracedPort(h, session),
        registry=HandlerRegistry([("ContributionRecorded", 1, h.handle)]),
        options=long_options,
    )
    live_event = await h.append()
    live_claim = await long_owner.claim(live_event.event_id, h.project, "live-owner")
    assert live_claim is not None
    before_live_custody = await _custody_snapshot(h.factory, live_claim.event_id)
    before_live_consumed = len(h.consumed)
    for intruder in intruders:
        assert await intruder._begin_invocation(live_claim) is None
        assert await intruder.invoke(live_claim) is None
    assert await _custody_snapshot(h.factory, live_claim.event_id) == before_live_custody
    assert len(h.consumed) == before_live_consumed
    async with h.factory() as session:
        assert await session.scalar(text("select clock_timestamp()")) < live_claim.claim_expires_at

    due = await h.append()
    unsupported_ver = await h.append(event_type="ContributionRecorded", event_version=2)
    claim = await h.claim()

    invoked_at = None
    if invoked:
        assert await h.delivery._begin_invocation(claim) is not None
        async with h.factory() as session:
            attempt = await DeliveryRepository(session).attempt(claim)
            invoked_at = attempt.invoked_at
        assert invoked_at is not None

    async with h.factory() as session:
        await session.execute(text("select pg_sleep(3.05)"))

    assert [item.event_id for item in (await foreign.candidates()).items] == []
    assert [item.event_id for item in (await empty.candidates()).items] == []
    assert [item.event_id for item in (await excluded.candidates()).items] == []
    assert [item.event_id for item in (await wrong_version.candidates()).items] == [unsupported_ver.event_id]
    assert {item.event_id for item in (await h.delivery.candidates()).items} == {due.event_id, claim.event_id}

    before_custody = await _custody_snapshot(h.factory, claim.event_id)
    before_consumed = len(h.consumed)
    for intruder in intruders:
        assert await intruder.recover(claim.event_id, h.project) is None
        assert await intruder.deliver(claim.event_id, h.project, "intruder") is None
        with pytest.raises(DeliveryUnavailable):
            await intruder.finalize(claim, FinalizationCause.EXPIRED)
        forged_valid = _valid_expired_receipt(claim, invoked_at, h.options)
        with pytest.raises(DeliveryUnavailable):
            await intruder._finalize(forged_valid, FinalizationCause.EXPIRED)

    assert await _custody_snapshot(h.factory, claim.event_id) == before_custody
    assert len(h.consumed) == before_consumed
    assert other_calls == []
    assert h.handled == []

    # Original registered owner recovers with existing unknown-effect semantics.
    receipt = await h.delivery.recover(claim.event_id, h.project)
    assert receipt is not None
    outcome = json.loads(receipt.outcome_json)
    assert outcome["error_code"] == (
        "INVOKE_OUTCOME_UNKNOWN" if invoked else "LEASE_EXPIRED_BEFORE_INVOKE"
    )
    assert outcome["delivery_state"] == ("dead_letter" if invoked else "retryable")

    # Non-owning registries cannot replay completed finalization either; owner can.
    completed_consumed = len(h.consumed)
    for intruder in intruders:
        with pytest.raises(DeliveryUnavailable):
            await intruder.finalize(claim, FinalizationCause.EXPIRED)
        with pytest.raises(DeliveryUnavailable):
            await intruder._finalize(receipt, FinalizationCause.EXPIRED)
    assert len(h.consumed) == completed_consumed
    replayed = await h.delivery.finalize(claim, FinalizationCause.EXPIRED)
    assert replayed == receipt


async def test_family_drain_observes_selected_families_and_terminal_unsupported(delivery_harness):
    """Same-transaction family observer excludes foreign rows and counts terminal unsupported versions."""
    h = delivery_harness
    foreign_project = new_record_id()
    async with h.factory() as session, session.begin():
        await seed_historical_project(
            session,
            project_id=str(foreign_project),
            name="Foreign family project",
            slug=f"foreign-family-{foreign_project}",
            status="active",
        )
    # Foreign project & prefix-colliding name must be excluded.
    await h.append(project_id=foreign_project, event_type="ContributionRecorded")
    await h.append(event_type="ContributionRecordedExtra")

    # Selected family: pending v1, retryable v1, invoked v1, unknown dead_letter v1,
    # pending unsupported v2, and terminal acknowledged unsupported v2.
    pending = await h.append(event_type="ContributionRecorded", event_version=1)
    retry = await h.claim(event_type="ContributionRecorded", event_version=1)
    h.result = HandlerOutcome.RETRY
    await h.delivery.invoke(retry)
    invoked = await h.claim(event_type="ContributionRecorded", event_version=1)
    await h.delivery._begin_invocation(invoked)
    unknown = await h.claim(event_type="ContributionRecorded", event_version=1)
    await h.delivery._begin_invocation(unknown)
    await h.delivery.finalize(unknown, FinalizationCause.UNKNOWN)
    await h.append(event_type="ContributionRecorded", event_version=2)

    # Create a terminal acknowledged v2 event using a v2 registry, then observe with v1-only registry.
    v2_delivery = h.build(HandlerRegistry([("ContributionRecorded", 2, h.handle)]))
    h.result = HandlerOutcome.ACKNOWLEDGE
    v2_terminal = await h.append(event_type="ContributionRecorded", event_version=2)
    v2_claim = await v2_delivery.claim(v2_terminal.event_id, h.project, "v2-worker")
    assert v2_claim is not None
    await v2_delivery.invoke(v2_claim)

    v1_registry = HandlerRegistry([("ContributionRecorded", 1, h.handle)])
    statements = []
    async with h.factory() as blocker, blocker.begin():
        await DeliveryRepository(blocker).event(pending.event_id, h.project, lock=True)
        async with h.factory() as caller, caller.begin():
            observer = outbox_family_drain(caller, registry=v1_registry)
            bind = h.factory.kw["bind"].sync_engine

            def capture(conn, cursor, statement, parameters, context, executemany):
                statements.append(statement)

            sqlalchemy_event.listen(bind, "before_cursor_execute", capture)
            try:
                obs = await observer.observe_family_drain(
                    h.project, ("OtherSelected", "ContributionRecorded")
                )
            finally:
                sqlalchemy_event.remove(bind, "before_cursor_execute", capture)

    assert len(statements) == 1
    assert "FOR UPDATE" not in statements[0].upper()
    assert obs.project_id == h.project
    assert obs.event_types == ("ContributionRecorded", "OtherSelected")
    assert (obs.pending, obs.claimed, obs.retryable) == (2, 1, 1)
    assert (obs.invoked, obs.unresolved, obs.unsupported, obs.dead_letter) == (1, 1, 2, 1)


async def test_family_drain_missing_custody_and_sql_failure_preserve_native_guards(
    delivery_harness, monkeypatch
):
    """Missing custody raises DeliveryPersistenceError in-root without weakening deferred guards."""
    from sqlalchemy.ext.asyncio import AsyncSession

    h = delivery_harness
    event = await h.append(event_type="ContributionRecorded", event_version=1)
    registry = HandlerRegistry([("ContributionRecorded", 1, h.handle)])
    now = datetime.now(timezone.utc)

    # Stage claimed event without its attempt inside one caller root; deferred guard stays intact.
    async with h.factory() as session:
        tx = await session.begin()
        try:
            await session.execute(
                text(
                    "UPDATE outbox_events SET delivery_state='claimed', claim_generation=1, "
                    "attempt_count=1, claim_owner='staged', claimed_at=:now, "
                    "claim_expires_at=:exp, claim_live_until=:exp, last_attempt_at=:now, next_attempt_at=NULL "
                    "WHERE event_id=:event_id"
                ),
                {"now": now, "exp": now + timedelta(seconds=60), "event_id": event.event_id},
            )
            observer = outbox_family_drain(session, registry=registry)
            with pytest.raises(DeliveryPersistenceError, match="^outbox_observation_failed$"):
                await observer.observe_family_drain(h.project, ("ContributionRecorded",))
            # Nested transaction refusal before SQL.
            async with session.begin_nested():
                with pytest.raises(DeliveryUnavailable):
                    await observer.observe_family_drain(h.project, ("ContributionRecorded",))
        finally:
            await tx.rollback()

    # Real AsyncSession without an active root transaction refuses before SQL.
    async with h.factory() as no_tx_session:
        with pytest.raises(DeliveryUnavailable):
            await outbox_family_drain(no_tx_session, registry=registry).observe_family_drain(
                h.project, ("ContributionRecorded",)
            )

    # Normal observation succeeds after rollback.
    async with h.factory() as session, session.begin():
        obs = await outbox_family_drain(session, registry=registry).observe_family_drain(
            h.project, ("ContributionRecorded",)
        )
        assert (obs.pending, obs.claimed, obs.unsupported) == (1, 0, 0)

    # SQL failure remains DeliveryPersistenceError, never empty/zero.
    async def failed(*args, **kwargs):
        raise SQLAlchemyError("private database failure")

    async with h.factory() as session, session.begin():
        monkeypatch.setattr(AsyncSession, "execute", failed)
        with pytest.raises(DeliveryPersistenceError, match="^outbox_observation_failed$"):
            await outbox_family_drain(session, registry=registry).observe_family_drain(
                h.project, ("ContributionRecorded",)
            )
