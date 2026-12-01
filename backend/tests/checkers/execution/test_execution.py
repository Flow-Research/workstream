"""Execution through real verified input, immutable results and shared outbox."""

import pytest
from sqlalchemy import select, func, text
from sqlalchemy.exc import DBAPIError

from app.modules.checkers.api.execution import CheckerExecutionUnavailable, COMPLETION_EVENT
from app.adapters.checkers import evaluation_coordinator
from app.modules.checkers.models import CheckerRun, CheckerResult
from app.modules.outbox.models import OutboxEvent
from tests.post_submit_materialization_helpers import material_fixture
from .support import ControlledSelectedExecution, live_executor, reserve, service_link_state
from tests.checkers.external.support import post_registry_spec
from app.modules.actors.api import ServiceIdentity


async def test_cancel_stops_material_work_before_inspection_rollback(monkeypatch):
    """A blocked status rollback must not leave provider work active."""
    import asyncio
    import app.modules.checkers.execution as execution

    inspection_entered = asyncio.Event()
    release_inspection = asyncio.Event()
    work_cancelled = asyncio.Event()

    class Materialization:
        async def materialize(self, _facts, _consumer):
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                work_cancelled.set()
                raise

    executor = execution.PostSubmissionExecutor(
        sessions=None, execute_authority=None, finalize_authority=None,
        materialization=Materialization(), outbox=None, review_modes=None, retry_tasks=None,
    )
    monkeypatch.setattr(execution, "ExecuteFacts", lambda **_facts: object())
    monkeypatch.setattr(executor, "_consumer", lambda _request, _lease: object())
    monkeypatch.setattr(execution, "BACKGROUND_STATUS_INSPECTION_INTERVAL_SECONDS", 0.01)
    renewals = 0

    async def renewal(_request, _lease):
        nonlocal renewals
        renewals += 1
        if renewals > 1:
            inspection_entered.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                await release_inspection.wait()
                raise

    monkeypatch.setattr(executor, "_renew_running_lease", renewal)
    running = asyncio.create_task(executor._materialize_while_owned(None, None))
    await asyncio.wait_for(inspection_entered.wait(), 1)
    running.cancel()
    try:
        await asyncio.wait_for(work_cancelled.wait(), 1)
        assert not running.done()
    finally:
        release_inspection.set()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(running, 1)


async def test_inspection_timeout_preserves_unknown_after_native_cancellation(monkeypatch):
    import asyncio
    import app.modules.checkers.execution as execution
    from app.interfaces.external_checker_execution import ExternalCheckerExecutionOutcomeUnknown

    cancelled = asyncio.Event()
    release_rollback = asyncio.Event()

    class Materialization:
        async def materialize(self, _facts, _consumer):
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                cancelled.set()
                raise ExternalCheckerExecutionOutcomeUnknown() from None

    executor = execution.PostSubmissionExecutor(
        sessions=None, execute_authority=None, finalize_authority=None,
        materialization=Materialization(), outbox=None, review_modes=None, retry_tasks=None,
    )
    monkeypatch.setattr(execution, "ExecuteFacts", lambda **_facts: object())
    monkeypatch.setattr(executor, "_consumer", lambda _request, _lease: object())
    monkeypatch.setattr(execution, "BACKGROUND_STATUS_INSPECTION_INTERVAL_SECONDS", 0.01)
    calls = 0

    async def renewal(_request, _lease):
        nonlocal calls
        calls += 1
        if calls > 1:
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                await release_rollback.wait()
                raise

    monkeypatch.setattr(executor, "_renew_running_lease", renewal)
    running = asyncio.create_task(executor._materialize_while_owned(None, None))
    try:
        await asyncio.wait_for(cancelled.wait(), 1)
        assert not running.done()
    finally:
        release_rollback.set()
    with pytest.raises(ExternalCheckerExecutionOutcomeUnknown):
        await asyncio.wait_for(running, 1)


@pytest.fixture
def autoflush_clock(monkeypatch):
    """Exercise a real ORM query flush at the database-clock boundary."""
    from app.modules.checkers.execution_repository import ExecutionRepository

    original = ExecutionRepository.now

    async def read_clock(repo):
        assert repo.session.autoflush
        # ORM SELECTs trigger autoflush even when the installed SQLAlchemy version
        # does not autoflush a scalar SQL-function SELECT. Keep real DB guards on.
        await repo.session.scalar(select(CheckerRun.id).limit(1))
        return await original(repo)

    monkeypatch.setattr(ExecutionRepository, "now", read_clock)


async def test_missing_checker_principal_denies_before_access(tmp_path, isolated_database_env):
    async with material_fixture(tmp_path, isolated_database_env, provision_checker=False) as h:
        await reserve(h)
        with pytest.raises(CheckerExecutionUnavailable, match="authority_unavailable"):
            await live_executor(h).evaluate_post_submission(h.request)
        assert h.store.opens == [] and not h.preparation._active


async def test_background_materialization_can_exceed_nominal_post_estimate(
    tmp_path, isolated_database_env, monkeypatch,
):
    """Useful material work must not expire at the old estimated whole-run cap."""
    import asyncio
    import app.modules.checkers.execution as execution

    async with material_fixture(tmp_path, isolated_database_env) as h:
        await reserve(h)
        materialize = h.service.materialize

        async def slower_materialization(*args, **kwargs):
            await asyncio.sleep(2.2)
            return await materialize(*args, **kwargs)

        monkeypatch.setattr(execution, "SELECTED_POST_INITIAL_WORKER_WINDOW_MS", 100)
        monkeypatch.setattr(execution, "SELECTED_POST_FINALIZATION_MARGIN_MS", 1_000)
        monkeypatch.setattr(h.service, "materialize", slower_materialization)
        result = await live_executor(h).evaluate_post_submission(h.request)
        assert result.outcome == "completed"
        async with h.factory() as session:
            run = await session.get(CheckerRun, str(result.attempt_id))
            assert run.status == "completed" and run.failure_code is None
            assert run.worker_lease_expires_at < run.completed_at
            assert run.worker_lease_live_until > run.completed_at


async def test_running_checker_cannot_null_its_renewable_live_lease(tmp_path, isolated_database_env):
    async with material_fixture(tmp_path, isolated_database_env) as h:
        await reserve(h)
        executor = live_executor(h)
        lease, replay = await executor._claim(h.request)
        assert replay is None
        with pytest.raises(DBAPIError, match="checker renewal custody is invalid"):
            async with h.factory() as session, session.begin():
                await session.execute(text("""
                    UPDATE public.checker_runs SET worker_lease_live_until=NULL WHERE id=:id
                """), {"id": str(lease.reservation.attempt_id)})
        async with h.factory() as session:
            run = await session.get(CheckerRun, str(lease.reservation.attempt_id))
            assert run.status == "running"
            assert run.worker_lease_live_until == run.worker_lease_expires_at


@pytest.mark.parametrize("provider", ["local", "minio"])
async def test_verified_material_execution_and_replay(
    tmp_path, isolated_database_env, provider, autoflush_clock, monkeypatch
):
    if provider == "minio":
        from tests.test_s3_artifact_store import provision_minio_bucket

        await provision_minio_bucket.__wrapped__()
    async with material_fixture(tmp_path, isolated_database_env, provider=provider) as h:
        reservation = await reserve(h)
        receipts = []
        material_errors = []
        materialize = h.service.materialize

        async def observe_receipt(*args, **kwargs):
            try:
                value = await materialize(*args, **kwargs)
            except Exception:
                import traceback
                material_errors.append(traceback.format_exc())
                raise
            receipts.append(value.input_materialization_evidence_id)
            return value

        monkeypatch.setattr(h.service, "materialize", observe_receipt)
        executor = live_executor(h)
        result = await executor.evaluate_post_submission(h.request)
        assert result.outcome == "completed", "\n".join(material_errors) or result
        assert (
            result.attempt_id == reservation.attempt_id
            and result.result_id == reservation.result_id
        )
        result.validate_request(h.request)
        opened = len(h.store.opens)
        assert opened == 1
        assert await executor.evaluate_post_submission(h.request) == result
        assert len(h.store.opens) == opened
        async with h.factory() as session, session.begin():
            current = await evaluation_coordinator(session).read_current_result(h.request)
            assert current.result == result
            run = await session.get(CheckerRun, str(result.attempt_id))
            assert [str(receipt) for receipt in receipts] == [run.input_materialization_evidence_id]
            assert run.input_materialization_evidence_id is not None
            assert (
                len(
                    {
                        run.input_materialization_evidence_id,
                        run.execute_evidence_id,
                        run.finalize_evidence_id,
                    }
                )
                == 3
            )
            assert run.material_custody == {
                "submission_id": str(h.created.submission_id),
                "submission_version": h.created.submission_version,
                "admission_id": str(h.created.admission_id),
                "binding_id": str(h.created.artifact_binding_id),
                "content_id": str(h.created.artifact_content_id),
                "replica_id": str(h.replica_id),
                "content_sha256": h.request.content_sha256,
                "byte_count": len(h.data),
                "semantic_manifest_sha256": h.manifest.sha256,
            }
            assert current.routing_recommendation in {"allow_review", "needs_revision"}
            rows = list(
                await session.scalars(
                    select(CheckerResult)
                    .where(CheckerResult.checker_run_id == str(result.attempt_id))
                    .order_by(CheckerResult.member_order)
                )
            )
            assert tuple(row.checker_name for row in rows) == tuple(
                m.requirement_id for m in result.execution.external_members
            )
            assert len(rows) == len(h.request.policy.entries) == 1
            event = await session.scalar(
                select(OutboxEvent).where(OutboxEvent.event_type == COMPLETION_EVENT)
            )
            assert event.payload["reference"]["result_digest"] == result.result_digest
            assert event.payload["output_binding_ids"] == []
            assert await session.scalar(select(func.count()).select_from(CheckerRun)) == 1
        assert not h.preparation._active
        assert list((h.scratch / "workspaces").iterdir()) == []


async def test_unsupported_request_envelope_never_reaches_execution(monkeypatch):
    """Raw obsolete or arbitrary envelopes cannot claim, materialize or publish."""
    import app.modules.checkers.execution as owner

    async def forbidden_claim(request):
        pytest.fail("unsupported request reached execution lease or authority")

    executor = owner.PostSubmissionExecutor(
        sessions=None, execute_authority=None, finalize_authority=None,
        materialization=None, outbox=None, review_modes=None,
        retry_tasks=lambda _: pytest.fail("unsupported request reached retry reservation"),
    )
    monkeypatch.setattr(executor, "_claim", forbidden_claim)
    for schema in ("post_submit_evaluation_request", "arbitrary_request.v1"):
        with pytest.raises(ValueError):
            await executor.evaluate_post_submission({"schema_version": schema})


@pytest.mark.parametrize("substitution", ["prepared", "receipt"])
async def test_action_authority_is_not_interchangeable(
    tmp_path, isolated_database_env, substitution
):
    from contextlib import asynccontextmanager
    from app.modules.checkers.api.execution import execution_authority_digest
    from app.core.identifiers import new_record_id
    from app.modules.checkers.api.execution import (
        PreparedExecution,
        PreparedFinalization,
        ExecuteEvidence,
        FinalizeEvidence,
    )
    from .test_concurrency import final_facts
    from app.modules.authorization.post_submit_authorization import PostSubmitExecutionAuthorization

    async with material_fixture(tmp_path, isolated_database_env) as h:
        await reserve(h)
        executor = live_executor(h)
        lease, _ = await executor._claim(h.request)
        facts = await final_facts(h, lease)

        # Hold the other boundary valid so each type guard is independently exercised.
        class WrongPrepared(
            PreparedExecution if substitution == "prepared" else PreparedFinalization
        ):
            async def validate_replay(self, facts, evidence_id):
                pytest.fail("wrong-phase receipt reached replay")

            async def consume(self, value):
                receipt = FinalizeEvidence if substitution == "prepared" else ExecuteEvidence
                return receipt(
                    evidence_id=new_record_id(),
                    facts_digest=execution_authority_digest(value),
                )

        class WrongAuthority(PostSubmitExecutionAuthorization):
            @asynccontextmanager
            async def prepare_finalization(self, request):
                yield WrongPrepared()

        original_authority = executor._finalize_authority
        executor._finalize_authority = WrongAuthority
        with pytest.raises(
            CheckerExecutionUnavailable, match="authority_unavailable|action_evidence_unavailable"
        ):
            await executor.finalize(facts)
        async with h.factory() as session:
            run = await session.get(CheckerRun, str(lease.reservation.attempt_id))
            assert run.status == "running" and run.result_json is None
            assert await session.scalar(select(func.count()).select_from(CheckerResult)) == 0
        executor._finalize_authority = original_authority
        assert await executor.finalize(facts) == facts.result


async def test_zero_output_finalization(tmp_path, isolated_database_env):
    from pydantic import ValidationError
    from app.core.identifiers import new_record_id
    from .test_concurrency import final_facts

    async with material_fixture(tmp_path, isolated_database_env) as h:
        await reserve(h)
        executor = live_executor(h)
        lease, _ = await executor._claim(h.request)
        facts = await final_facts(h, lease)
        assert facts.output_binding_ids == ()
        with pytest.raises(ValidationError):
            await executor.finalize(
                facts.model_copy(update={"output_binding_ids": (new_record_id(),)})
            )
        assert await executor.finalize(facts) == facts.result
        async with h.factory() as session:
            from app.modules.artifacts.models import ArtifactBinding

            assert (
                await session.scalar(
                    select(func.count())
                    .select_from(ArtifactBinding)
                    .where(ArtifactBinding.resource_type == "checker_run")
                )
                == 0
            )


async def test_finalization_outbox_failure_rolls_back(tmp_path, isolated_database_env):
    from sqlalchemy import event, text
    from app.adapters.outbox import outbox_append
    from app.modules.outbox.api import OutboxPersistenceError
    from .test_concurrency import final_facts

    async with material_fixture(tmp_path, isolated_database_env) as h:
        await reserve(h)
        executor = live_executor(h)
        lease, _ = await executor._claim(h.request)
        facts = await final_facts(h, lease)
        from tests.authorization.post_submit.test_receipt_custody import snapshot
        from app.modules.tasks.models import AuditEvent

        before = await snapshot(h)
        async with h.factory() as session, session.begin():
            await session.execute(
                text("""create function test_checker_outbox_failure() returns trigger language plpgsql as $$
              begin if NEW.event_type='PostSubmissionEvaluationCompleted' then
                raise exception 'controlled checker completion insert failure' using errcode='23514';
              end if; return NEW; end $$""")
            )
            await session.execute(
                text(
                    "create trigger test_checker_outbox_failure before insert on outbox_events for each row execute function test_checker_outbox_failure()"
                )
            )
        observations = []

        def failed_insert(context):
            if "controlled checker completion insert failure" in str(context.original_exception):
                observations.append(
                    context.statement.lower().startswith("insert into outbox_events")
                )

        event.listen(h.engine.sync_engine, "handle_error", failed_insert)

        class ObservingAppend:
            def __init__(self, session):
                self.session = session

            async def append(self, value):
                assert await self.session.scalar(
                    select(func.count()).select_from(CheckerResult)
                ) == len(h.request.policy.entries)
                assert (
                    await self.session.scalar(select(func.count()).select_from(AuditEvent))
                    == before[1] + 1
                )
                assert (
                    await self.session.scalar(
                        select(AuditEvent.action_id).where(
                            AuditEvent.action_id == "checker.post_submit.finalize",
                            AuditEvent.resource_id == str(lease.reservation.attempt_id),
                        )
                    )
                    == "checker.post_submit.finalize"
                )
                return await outbox_append(self.session).append(value)

        executor._outbox = ObservingAppend
        try:
            with pytest.raises(OutboxPersistenceError):
                await executor.finalize(facts)
            assert observations == [True]
            assert await snapshot(h) == before
            async with h.factory() as session:
                run = await session.get(CheckerRun, str(lease.reservation.attempt_id))
                assert (
                    run.status == "running"
                    and run.result_json is None
                    and run.completion_event_id is None
                )
                assert await session.scalar(select(func.count()).select_from(CheckerResult)) == 0
                assert (
                    await session.scalar(
                        select(func.count())
                        .select_from(OutboxEvent)
                        .where(OutboxEvent.event_type == COMPLETION_EVENT)
                    )
                    == 0
                )
        finally:
            event.remove(h.engine.sync_engine, "handle_error", failed_insert)
            async with h.factory() as session, session.begin():
                await session.execute(
                    text("drop trigger test_checker_outbox_failure on outbox_events")
                )
                await session.execute(text("drop function test_checker_outbox_failure()"))
        executor._outbox = outbox_append
        assert await executor.finalize(facts) == facts.result


@pytest.mark.parametrize("damage", ["missing", "corrupt"])
async def test_unreadable_stored_bytes_terminalize_and_replay(
    tmp_path, isolated_database_env, monkeypatch, damage
):
    from app.modules.artifacts.models import SubmissionBundleAdmission

    async with material_fixture(
        tmp_path, isolated_database_env, post_submit_registry_spec=post_registry_spec(),
    ) as h:
        assert len(h.request.policy.entries) == 1
        reservation = await reserve(h)
        async with h.factory() as session:
            admission = await session.get(SubmissionBundleAdmission, str(h.created.admission_id))
            assert admission.source_operation_id is not None
            events_before = dict((await session.execute(select(OutboxEvent.event_id, OutboxEvent.event_type))).all())
        assert sorted(events_before.values()) == ["PostSubmissionEvaluationRequested", "SubmissionFinalizationRequested"]
        assert events_before[h.created.evaluation_event_id] == "PostSubmissionEvaluationRequested"
        path = (h.settings.artifact_local_root / "objects" / "submission-source" / "v1"
                / admission.source_operation_id / "bundle.zip")
        assert path.read_bytes() == h.data
        if damage == "missing":
            path.unlink()
        else:
            path.chmod(0o600)
            path.write_bytes(bytes([h.data[0] ^ 1]) + h.data[1:])
            path.chmod(0o400)
        selected_execution = ControlledSelectedExecution()
        executor = live_executor(h, selected_execution=selected_execution)

        async def forbidden_checker(*args, **kwargs):
            pytest.fail("unverified stored bytes reached a checker")

        monkeypatch.setattr(selected_execution, "execute", forbidden_checker)
        # The byte failure cannot bypass the separate finalization authority.
        pending = []
        finalize = executor.finalize

        async def retain_finalization(facts):
            pending.append(facts)
            await service_link_state(h.factory, ServiceIdentity.CHECKER_POST_SUBMIT, active=False)
            return await finalize(facts)

        monkeypatch.setattr(executor, "finalize", retain_finalization)
        with pytest.raises(CheckerExecutionUnavailable, match="authority_unavailable"):
            await executor.evaluate_post_submission(h.request)
        async with h.factory() as session:
            run = await session.get(CheckerRun, str(reservation.attempt_id))
            assert run.status == "running" and run.result_json is None
            assert run.finalize_evidence_id is None and run.completion_event_id is None
        await service_link_state(h.factory, ServiceIdentity.CHECKER_POST_SUBMIT, active=True)
        monkeypatch.setattr(executor, "finalize", finalize)
        assert len(pending) == 1
        from tests.checkers.execution.support import final_post_attempt

        with final_post_attempt(monkeypatch):
            result = await finalize(pending[0])
        assert result.outcome == "infrastructure_failed"
        assert result.infrastructure_failure_code == "material_unavailable"
        assert result.execution is None
        assert not h.preparation._active
        assert list((h.scratch / "workspaces").iterdir()) == []
        opened = len(h.store.opens)
        assert opened == 1
        assert await executor.evaluate_post_submission(h.request) == result
        assert len(h.store.opens) == opened
        async with h.factory() as session, session.begin():
            run = await session.get(CheckerRun, str(reservation.attempt_id))
            assert (
                run.status == "infrastructure_failed" and run.failure_code == "material_unavailable"
            )
            assert run.material_custody is None and run.completion_event_id is None
            assert run.finalize_evidence_id is not None
            assert run.routing_recommendation == "not_evaluated"
            assert await session.scalar(select(func.count()).select_from(CheckerResult)) == 0
            assert dict((await session.execute(select(OutboxEvent.event_id, OutboxEvent.event_type))).all()) == events_before
            with pytest.raises(CheckerExecutionUnavailable, match="current_result"):
                await evaluation_coordinator(session).read_current_result(h.request)


@pytest.mark.parametrize("failure", ["authority", "cancel", "unexpected", "scratch", "cleanup"])
async def test_nonrecordable_material_failure_leaves_attempt_recoverable(
    tmp_path, isolated_database_env, monkeypatch, failure
):
    import asyncio
    from app.modules.artifacts.preparation import ArtifactScratchIntegrityError
    from app.modules.checkers.api.materialization import (
        PostSubmissionMaterializationUnavailable,
        PostSubmissionMaterializationFailure,
    )

    async with material_fixture(tmp_path, isolated_database_env) as h:
        reservation = await reserve(h)
        async with h.factory() as session:
            events_before = dict((await session.execute(select(OutboxEvent.event_id, OutboxEvent.event_type))).all())
        assert sorted(events_before.values()) == ["PostSubmissionEvaluationRequested", "SubmissionFinalizationRequested"]
        assert events_before[h.created.evaluation_event_id] == "PostSubmissionEvaluationRequested"
        executor = live_executor(h)
        if failure == "authority":
            await service_link_state(h.factory, ServiceIdentity.ARTIFACT_MATERIALIZER, active=False)
            from tests.checkers.execution.support import provision_post_submit_service

            # Reusing fixture setup must not reactivate a revoked service link.
            await provision_post_submit_service(h.factory, ServiceIdentity.ARTIFACT_MATERIALIZER)
            expected = PostSubmissionMaterializationUnavailable
        elif failure == "cleanup":
            from app.modules.artifacts.sources import PreparedArtifact

            expected = ArtifactScratchIntegrityError
            original_close, stages = PreparedArtifact.close, []

            async def fail_close(prepared):
                stages.append("close")
                await original_close(prepared)
                raise ArtifactScratchIntegrityError("controlled close failure")

            async def fail_inspect(prepared, inspector, *, on_cancel=None):
                assert callable(on_cancel)
                stages.append("inspection_failure")
                raise PostSubmissionMaterializationFailure("post_submit_material_manifest_mismatch")

            monkeypatch.setattr(PreparedArtifact, "inspect", fail_inspect)
            monkeypatch.setattr(PreparedArtifact, "close", fail_close)
        else:
            expected = {
                "cancel": asyncio.CancelledError,
                "unexpected": RuntimeError,
                "scratch": ArtifactScratchIntegrityError,
            }[failure]

            async def fail_prepare(*args, **kwargs):
                raise expected("controlled nonrecordable failure")

            monkeypatch.setattr(h.preparation, "prepare", fail_prepare)
        with pytest.raises(expected):
            await executor.evaluate_post_submission(h.request)
        if failure == "cleanup":
            # Cancellation-resistant cleanup runs in its own task; the relevant
            # guarantee is that cleanup failure overrides a failed inspection.
            assert stages == ["inspection_failure", "close"]
        assert len(h.store.opens) == (0 if failure == "authority" else 1)
        assert not h.preparation._active
        async with h.factory() as session:
            run = await session.get(CheckerRun, str(reservation.attempt_id))
            assert run.status == "running" and run.result_json is None
            assert run.finalize_evidence_id is None and run.completion_event_id is None
            assert await session.scalar(select(func.count()).select_from(CheckerResult)) == 0
            assert dict((await session.execute(select(OutboxEvent.event_id, OutboxEvent.event_type))).all()) == events_before
