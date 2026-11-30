"""Finance storage ownership, native PostgreSQL constraints, and runtime schema readiness."""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.identifiers import new_record_id
from app.db.base import Base
import app.db.models  # noqa: F401
from app.db.schema import (
    SchemaReadinessError,
    expected_schema_revision,
    verify_schema_readiness,
)

EXPECTED_FINANCE_TABLES = frozenset(
    {
        "finance_admin_operations",
        "finance_arrangement_versions",
        "finance_destination_verifications",
        "finance_fulfillment_authorizations",
        "finance_fulfillment_events",
        "finance_obligations",
        "finance_payee_destination_versions",
        "finance_payee_project_profiles",
        "finance_payees",
        "finance_point_credit_intents",
        "finance_point_credits",
        "finance_project_execution",
        "finance_provider_event_inbox",
        "finance_rule_versions",
        "finance_settlement_plans",
        "finance_source_bindings",
        "finance_source_instances",
        "finance_transfer_attempts",
        "finance_transfer_observations",
    }
)


def test_finance_models_have_no_cross_owner_foreign_keys() -> None:
    """All 19 Finance tables exist in metadata with strictly Finance-internal foreign keys."""
    actual = {name for name in Base.metadata.tables if name.startswith("finance_")}
    assert actual == EXPECTED_FINANCE_TABLES
    for table_name in sorted(actual):
        table = Base.metadata.tables[table_name]
        for fk in table.foreign_keys:
            assert fk.column.table.name.startswith("finance_"), (
                f"{table_name} has cross-owner FK to {fk.column.table.name}"
            )


def test_expected_schema_revision_derives_sole_alembic_head(monkeypatch: pytest.MonkeyPatch) -> None:
    """expected_schema_revision returns the sole head and fails closed on multi/empty heads."""
    assert expected_schema_revision() == "0075_finance_storage"

    class _FakeScript:
        def __init__(self, heads: list[str]) -> None:
            self._heads = heads

        def get_heads(self) -> list[str]:
            return self._heads

    for bad_heads in ([], ["a", "b"]):
        monkeypatch.setattr(
            "app.db.schema.ScriptDirectory.from_config",
            lambda _cfg, h=bad_heads: _FakeScript(h),
        )
        with pytest.raises(SchemaReadinessError):
            expected_schema_revision()


async def test_schema_readiness_fails_closed_on_mismatched_or_missing_version(
    isolated_database_env: str,
) -> None:
    """verify_schema_readiness passes on head and fails closed on mismatch, multi-row, or empty."""
    engine = create_async_engine(isolated_database_env)
    try:
        async with engine.connect() as conn:
            assert await verify_schema_readiness(conn) == "0075_finance_storage"

        for mutation in (
            "UPDATE public.alembic_version SET version_num = '0074_fulfillment_evidence'",
            "DELETE FROM public.alembic_version",
            "INSERT INTO public.alembic_version (version_num) VALUES ('0074_fulfillment_evidence')",
            "DROP TABLE public.alembic_version",
        ):
            async with engine.connect() as conn:
                tx = await conn.begin()
                try:
                    await conn.execute(text(mutation))
                    with pytest.raises(SchemaReadinessError):
                        await verify_schema_readiness(conn)
                finally:
                    await tx.rollback()
    finally:
        await engine.dispose()


async def test_finance_storage_native_singleton_attempt_and_event_guards(
    isolated_database_env: str,
) -> None:
    """PostgreSQL enforces singleton source, single unresolved attempt, no-dispatch cancel, and single fulfilled event."""
    source_id = new_record_id()
    binding_id = new_record_id()
    project_id = new_record_id()
    obligation_id = new_record_id()
    plan_id = new_record_id()
    auth1_id, auth2_id, auth3_id = new_record_id(), new_record_id(), new_record_id()
    digest = "sha256:" + "a" * 64
    now = datetime.now(timezone.utc)

    engine = create_async_engine(isolated_database_env)
    try:
        async with engine.connect() as conn:
            tx = await conn.begin()
            try:
                # 1. Singleton source_instances: first succeeds, second fails.
                await conn.execute(
                    text(
                        "INSERT INTO public.finance_source_instances "
                        "(id, singleton, source_instance_id, workstream_origin, sender_actor_id, reporter_actor_id) "
                        "VALUES (:id, true, :sid, 'https://workstream.local', :sender, :reporter)"
                    ),
                    {"id": new_record_id(), "sid": source_id, "sender": uuid4(), "reporter": uuid4()},
                )
                with pytest.raises(IntegrityError):
                    async with conn.begin_nested():
                        await conn.execute(
                            text(
                                "INSERT INTO public.finance_source_instances "
                                "(id, singleton, source_instance_id, workstream_origin, sender_actor_id, reporter_actor_id) "
                                "VALUES (:id, true, :sid, 'https://other.local', :sender, :reporter)"
                            ),
                            {"id": new_record_id(), "sid": new_record_id(), "sender": uuid4(), "reporter": uuid4()},
                        )

                # Seed binding -> obligation -> plan -> 3 authorizations.
                await conn.execute(
                    text(
                        "INSERT INTO public.finance_source_bindings "
                        "(id, source_instance_id, canonical_binding_id, project_id, route_key, instrument, unit_code, adapter_actor_id) "
                        "VALUES (:id, :sid, :cb, :pid, 'paystack_ngn', 'money', 'USD', :actor)"
                    ),
                    {"id": binding_id, "sid": source_id, "cb": uuid4(), "pid": project_id, "actor": uuid4()},
                )
                await conn.execute(
                    text(
                        "INSERT INTO public.finance_obligations "
                        "(id, source_instance_id, source_binding_id, canonical_binding_id, project_id, award_id, "
                        "fulfillment_root_id, contributor_id, instrument, unit_code, route_key, source_award_digest, "
                        "obligation_digest, envelope_body) "
                        "VALUES (:id, :sid, :bid, :cb, :pid, :aw, :root, :contrib, 'money', 'USD', 'paystack_ngn', :d, :d, '{}'::jsonb)"
                    ),
                    {
                        "id": obligation_id, "sid": source_id, "bid": binding_id, "cb": uuid4(),
                        "pid": project_id, "aw": uuid4(), "root": uuid4(), "contrib": uuid4(), "d": digest,
                    },
                )
                await conn.execute(
                    text(
                        "INSERT INTO public.finance_settlement_plans "
                        "(id, source_instance_id, project_id, obligation_id, plan_version, plan_hash, plan_inputs, status) "
                        "VALUES (:id, :sid, :pid, :oid, 1, :d, '{}'::jsonb, 'ready')"
                    ),
                    {"id": plan_id, "sid": source_id, "pid": project_id, "oid": obligation_id, "d": digest},
                )
                for aid in (auth1_id, auth2_id, auth3_id):
                    await conn.execute(
                        text(
                            "INSERT INTO public.finance_fulfillment_authorizations "
                            "(id, obligation_id, plan_id, plan_hash, authorizer_actor_id, authorizer_identity_link_id, "
                            "authorizer_grant_id, authorization_decision_id, source_evidence_digest, "
                            "agreement_attested, prior_fulfillment_attested) "
                            "VALUES (:id, :oid, :pid, :d, :a, :l, :g, :dec, :d, true, true)"
                        ),
                        {"id": aid, "oid": obligation_id, "pid": plan_id, "d": digest, "a": uuid4(), "l": uuid4(), "g": uuid4(), "dec": uuid4()},
                    )

                # 2. Single unresolved transfer attempt per obligation; canceled_before_dispatch excluded.
                attempt1_id = new_record_id()
                await conn.execute(
                    text(
                        "INSERT INTO public.finance_transfer_attempts "
                        "(id, obligation_id, plan_id, authorization_id, destination_version_id, attempt_ordinal, "
                        "provider_account_key, provider_reference, amount_minor_units, status) "
                        "VALUES (:id, :oid, :pid, :aid, :dest, 1, 'acct_1', 'ref_1', 10000, 'pending_dispatch')"
                    ),
                    {"id": attempt1_id, "oid": obligation_id, "pid": plan_id, "aid": auth1_id, "dest": uuid4()},
                )
                with pytest.raises(IntegrityError):
                    async with conn.begin_nested():
                        await conn.execute(
                            text(
                                "INSERT INTO public.finance_transfer_attempts "
                                "(id, obligation_id, plan_id, authorization_id, destination_version_id, attempt_ordinal, "
                                "provider_account_key, provider_reference, amount_minor_units, status) "
                                "VALUES (:id, :oid, :pid, :aid, :dest, 2, 'acct_1', 'ref_2', 10000, 'pending_dispatch')"
                            ),
                            {"id": new_record_id(), "oid": obligation_id, "pid": plan_id, "aid": auth2_id, "dest": uuid4()},
                        )

                # Cancel attempt1 without dispatch_started_at succeeds; cancel WITH dispatch_started_at fails.
                with pytest.raises(IntegrityError):
                    async with conn.begin_nested():
                        await conn.execute(
                            text(
                                "UPDATE public.finance_transfer_attempts "
                                "SET status='canceled_before_dispatch', dispatch_started_at=:now WHERE id=:id"
                            ),
                            {"now": now, "id": attempt1_id},
                        )
                await conn.execute(
                    text("UPDATE public.finance_transfer_attempts SET status='canceled_before_dispatch', canceled_at=:now WHERE id=:id"),
                    {"now": now, "id": attempt1_id},
                )
                await conn.execute(
                    text(
                        "INSERT INTO public.finance_transfer_attempts "
                        "(id, obligation_id, plan_id, authorization_id, destination_version_id, attempt_ordinal, "
                        "provider_account_key, provider_reference, amount_minor_units, status) "
                        "VALUES (:id, :oid, :pid, :aid, :dest, 2, 'acct_1', 'ref_2', 10000, 'pending_dispatch')"
                    ),
                    {"id": new_record_id(), "oid": obligation_id, "pid": plan_id, "aid": auth2_id, "dest": uuid4()},
                )

                # 3. Single fulfilled event per obligation and exception prerequisite check.
                ev1_id = new_record_id()
                await conn.execute(
                    text(
                        "INSERT INTO public.finance_fulfillment_events "
                        "(id, obligation_id, event_kind, reported_status, event_body, event_digest) "
                        "VALUES (:id, :oid, 'fulfillment_report', 'fulfilled', '{}'::jsonb, :d)"
                    ),
                    {"id": ev1_id, "oid": obligation_id, "d": digest},
                )
                with pytest.raises(IntegrityError):
                    async with conn.begin_nested():
                        await conn.execute(
                            text(
                                "INSERT INTO public.finance_fulfillment_events "
                                "(id, obligation_id, event_kind, reported_status, event_body, event_digest) "
                                "VALUES (:id, :oid, 'fulfillment_report', 'fulfilled', '{}'::jsonb, :d)"
                            ),
                            {"id": new_record_id(), "oid": obligation_id, "d": digest},
                        )
                with pytest.raises(IntegrityError):
                    async with conn.begin_nested():
                        await conn.execute(
                            text(
                                "INSERT INTO public.finance_fulfillment_events "
                                "(id, obligation_id, event_kind, exception_kind, event_body, event_digest) "
                                "VALUES (:id, :oid, 'fulfillment_exception', 'provider_reversal', '{}'::jsonb, :d)"
                            ),
                            {"id": new_record_id(), "oid": obligation_id, "d": digest},
                        )
            finally:
                await tx.rollback()
    finally:
        await engine.dispose()
