"""Shared isolated PostgreSQL substrate for MODEL-USAGE owner tests."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.core.hashing import canonical_json_hash
from app.core.identifiers import new_record_id
from scripts.schema_baseline_sql import split_sql_statements

_MODEL_USAGE_TABLES = (
    "model_usage_profiles",
    "model_usage_budget_accounts",
    "model_usage_budget_configurations",
    "checker_model_usage_envelopes",
    "checker_model_usage_slots",
    "setup_model_usage_envelopes",
    "setup_model_usage_slots",
    "model_usage_effects",
    "checker_model_usage_recoveries",
    "checker_model_invocation_grants",
    "checker_model_invocation_grant_calls",
)
_MODEL_USAGE_FUNCTION_MARKERS = (
    "model_usage",
    "model_invocation",
    "model_call",
    "model_recovery",
)


def _sha(label: str) -> str:
    return canonical_json_hash({"label": label})


def _model_usage_baseline_statements() -> tuple[str, ...]:
    baseline = Path(__file__).resolve().parents[2] / "alembic/baseline/v01_schema.sql"
    statements = split_sql_statements(baseline.read_text(encoding="utf-8"))
    selected: list[str] = []
    for statement in statements:
        header = statement.splitlines()[0]
        if header.startswith("CREATE FUNCTION public.") and any(
            marker in header for marker in _MODEL_USAGE_FUNCTION_MARKERS
        ):
            selected.append(statement)
            continue
        if any(
            header.startswith(prefix)
            for table in _MODEL_USAGE_TABLES
            for prefix in (
                f"CREATE TABLE public.{table} ",
                f"ALTER TABLE ONLY public.{table}",
                f"CREATE INDEX ",
                f"CREATE UNIQUE INDEX ",
                f"CREATE TRIGGER ",
                f"CREATE CONSTRAINT TRIGGER ",
            )
            if (
                header.startswith((f"CREATE TABLE public.{table} ", f"ALTER TABLE ONLY public.{table}"))
                or f" ON public.{table} " in header
            )
        ):
            selected.append(statement)
    return tuple(selected)


@dataclass(frozen=True)
class DatabaseFacts:
    """Stable owner identities and engine for one isolated MODEL schema."""

    engine: AsyncEngine
    project_id: UUID
    task_id: UUID
    assignment_id: UUID
    submission_id: UUID
    registry_entry_id: UUID
    registry_entry_digest: str


@pytest.fixture
async def model_database(postgres_database_url: str):
    """Install head MODEL-USAGE schema against the minimal real owner tables."""
    schema = f"model_calls_{uuid4().hex}"
    engine = create_async_engine(
        postgres_database_url,
        connect_args={"server_settings": {"search_path": schema}},
    )
    project_id = new_record_id()
    task_id = new_record_id()
    assignment_id = new_record_id()
    submission_id = new_record_id()
    registry_entry_id = new_record_id()
    registry_entry_digest = _sha("registry")
    baseline_statements = _model_usage_baseline_statements()

    def isolated(statement: str) -> str:
        return (
            statement.replace("public.", f'"{schema}".')
            .replace("'pg_catalog', 'public', 'pg_temp'", f"'pg_catalog', '{schema}', 'pg_temp'")
            .replace("pg_catalog,public,pg_temp", f'pg_catalog,"{schema}",pg_temp')
        )

    async with engine.begin() as connection:
        await connection.execute(text(f'create schema "{schema}"'))
        await connection.execute(text("set local check_function_bodies = false"))
        for statement in (
            "create table projects(id uuid primary key)",
            "create table workstream_tasks(id uuid primary key, project_id uuid not null, unique(id,project_id))",
            "create table task_assignments(id uuid primary key, task_id uuid not null, project_id uuid not null)",
            "create table submissions(id uuid primary key, task_id uuid not null, version integer not null, unique(id,task_id,version))",
            "create table external_checker_registry_entries(id uuid primary key,entry_digest text not null,phase text not null)",
            "create table checker_runs(id uuid primary key,task_id uuid,submission_id uuid,submission_version integer,project_id uuid,evaluation_request_id uuid,phase text,evaluation_generation integer,request_json text,worker_lease_id uuid,worker_lease_generation integer,worker_lease_expires_at timestamptz,status text,selected_post_submit_policy_sha256 text,selected_post_submit_policy_body jsonb,locked_post_submit_checker_policy_hash text,worker_lease_live_until timestamptz generated always as (worker_lease_expires_at) stored)",
            "create table actor_profiles(id uuid primary key,actor_kind text default 'human',status text default 'active',service_identity text)",
            "create table audit_events(id uuid primary key, event_domain text, event_type text, actor_ref_kind text, actor_id text, action_id text, permission_id text, project_id uuid, resource_type text, resource_id text, matched_grant_id uuid, denial_code text, after_facts json)",
            "create table artifact_bindings(id uuid primary key)",
            "create table artifact_contents(id uuid primary key)",
            "create table artifact_put_attempts(id uuid primary key)",
            "create table artifact_verification_receipts(id uuid primary key)",
            "create table project_guide_compilation_attempts(id uuid primary key,project_id uuid not null,guide_id uuid not null,source_snapshot_id uuid not null,setup_run_id uuid not null,setup_generation bigint not null,runtime_configuration jsonb,runtime_configuration_hash text,status text,unique(id,project_id,guide_id,source_snapshot_id,setup_run_id,setup_generation,runtime_configuration_hash))",
        ):
            await connection.execute(text(statement))
        triggers = tuple(
            s for s in baseline_statements if s.startswith(("CREATE TRIGGER ", "CREATE CONSTRAINT TRIGGER "))
        )
        for statement in baseline_statements:
            if statement not in triggers:
                await connection.execute(text(isolated(statement)))
        for statement in triggers:
            await connection.execute(text(isolated(statement)))
        await connection.execute(text("insert into projects(id) values (:id)"), {"id": project_id})
        await connection.execute(
            text("insert into workstream_tasks(id,project_id) values (:id,:project)"),
            {"id": task_id, "project": project_id},
        )
        await connection.execute(
            text("insert into task_assignments(id,task_id,project_id) values (:id,:task,:project)"),
            {"id": assignment_id, "task": task_id, "project": project_id},
        )
        await connection.execute(
            text("insert into submissions(id,task_id,version) values (:id,:task,1)"),
            {"id": submission_id, "task": task_id},
        )
        await connection.execute(
            text(
                "insert into external_checker_registry_entries(id,entry_digest,phase) "
                "values (:id,:digest,'post_submit')"
            ),
            {"id": registry_entry_id, "digest": registry_entry_digest},
        )
    try:
        yield DatabaseFacts(
            engine,
            project_id,
            task_id,
            assignment_id,
            submission_id,
            registry_entry_id,
            registry_entry_digest,
        )
    finally:
        try:
            async with engine.begin() as connection:
                await connection.execute(text("set local search_path = pg_catalog"))
                await connection.execute(text(f'drop schema if exists "{schema}" cascade'))
        finally:
            await engine.dispose()
