from __future__ import annotations

import asyncio
from logging.config import fileConfig

from alembic import context
from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_engine_from_config

from app.core.config import get_settings
from app.db.base import Base
from app.db import models  # noqa: F401

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata

_BASELINE_REVISION = "0001_uuid7_v01"
_CURRENT_HEAD_REVISION = "0098_task_publication"
_RECREATE_GUIDANCE = (
    "Workstream v0.1 requires a fresh database; recreate this database before "
    "running the 0001_uuid7_v01 migration"
)


def get_database_url() -> str:
    database_url = get_settings().database_url
    if not database_url:
        raise RuntimeError("WORKSTREAM_DATABASE_URL must be set before running migrations")
    return database_url


def run_migrations_offline() -> None:
    raise RuntimeError(
        "offline migration generation is disabled because the v0.1 fresh-database "
        "preflight requires a live PostgreSQL target"
    )


def do_run_migrations(connection: Connection) -> None:
    """Validate the supported database starting state and run configured migrations."""
    version_table_exists = bool(
        connection.scalar(text("select to_regclass('public.alembic_version') is not null"))
    )
    if version_table_exists:
        revisions = tuple(
            connection.execute(text("select version_num from public.alembic_version"))
            .scalars()
            .all()
        )
        if revisions not in (
            (),
            (_BASELINE_REVISION,),
            ("0002_task_queue_authority",),
            ("0003_task_read_authority",),
            ("0004_task_context_authority",),
            ("0005_task_evidence_authority",),
            ("0006_history_read_authority",),
            ("0007_checker_output_custody",),
            ("0008_checker_execution",),
            ("0009_checker_material_lineage",),
            ("0010_post_submit_authority",),
            ("0011_task_routing_source",),
            ("0012_review_packet",),
            ("0013_review_source",),
            ("0014_final_acceptance",),
            ("0015_contribution_awards",),
            ("0016_review_lifecycle_fence",),
            ("0017_acceptance_source_contracts",),
            ("0018_task_routing_request",),
            ("0019_submitter_awards",),
            ("0020_review_admission_lock_order",),
            ("0021_submission_manifest",),
            ("0022_submission_packet_custody",),
            ("0023_remove_task_payment_policy",),
            ("0024_require_second_review_false",),
            ("0025_submission_dispatch",),
            ("0026_task_guide_read",),
            ("0027_markdown_guide_media",),
            ("0028_lifecycle_transitions",),
            ("0029_external_checker_registry",),
            ("0030_routing_outcomes",),
            ("0031_task_import_source",),
            ("0032_checker_remediation",),
            ("0033_contribution_reads",),
            ("0034_checker_replacement",),
            ("0035_checker_retry",),
            ("0036_selected_checker_flow",),
            ("0037_task_import_batches",),
            ("0038_task_batch_transitions",),
            ("0039_false_guide_activation",),
            ("0040_contribution_export_page",),
            ("0041_checker_revision_cap",),
            ("0042_revision_lineage",),
            ("0043_revision_preparation",),
            ("0044_outbox_not_before",),
            ("0045_task_revision_expiry",),
            ("0046_revision_expiry_retry",),
            ("0047_revision_recovery",),
            ("0048_revision_exhaustion",),
            ("0049_attempt_outcome_findings",),
            ("0050_contributor_reads",),
            ("0051_operational_read_audit",),
            ("0052_artifact_provider_proof",),
            ("0053_project_reads",),
            ("0054_artifact_proof_timing",),
            ("0055_delivery_reconciliation",),
            ("0056_manager_authored_runtime",),
            ("0057_roles_anywhere_custody",),
            ("0058_compensation_unit_create",),
            ("0059_neutral_guide_runtime",),
            ("0060_audit_restore_path",),
            ("0061_project_catalogue_read",),
            ("0062_model_usage",),
            ("0063_checker_revision_input",),
            ("0064_checker_trial_evidence",),
            ("0065_claim_starts_work",),
            ("0066_guide_check_specification",),
            ("0067_canonical_json_restore_path",),
            ("0068_issuer_profile_email",),
            ("0069_submission_intake_custody",),
            ("0070_submission_intake_authority",),
            ("0071_source_first_pre",),
            ("0072_pre_invocation_receipts",),
            ("0073_submission_acceptance",),
            ("0074_submission_finalization",),
            ("0075_source_post_custody",),
            ("0076_submission_delivery_retry",),
            ("0077_submission_recovery",),
            ("0078_submission_cleanup",),
            ("0079_cleanup_authority",),
            ("0080_cleanup_decisions",),
            ("0081_operation_read_authority",),
            ("0082_policy_phase_cardinality",),
            ("0083_accepted_revision",),
            ("0084_submission_source_binding",),
            ("0085_revision_deadline_error",),
            ("0086_pending_checker_custody",),
            ("0087_source_cleanup_candidates",),
            ("0088_unsealed_source_cleanup",),
            ("0089_observed_upload_cleanup",),
            ("0069_remove_artifact_proof",),
            ("0090_merge_direct_storage",),
            ("0091_qualified_aws_source",),
            ("0092_submission_feedback",),
            ("0093_verified_email_observation",),
            ("0094_project_archive_limits",),
            ("0095_post_infrastructure_retry",),
            ("0096_post_renewable_lifetimes",),
            ("0096_task_bulk_input",),
            ("0097_task_draft_edit",),
            (_CURRENT_HEAD_REVISION,),
        ):
            raise RuntimeError(_RECREATE_GUIDANCE)
    # The read-only preflight autobegins a SQLAlchemy transaction. End that
    # transaction before Alembic establishes the migration transaction;
    # otherwise connection disposal would roll back a successful migration.
    connection.commit()
    context.configure(connection=connection, target_metadata=target_metadata)

    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    section = config.get_section(config.config_ini_section, {})
    section["sqlalchemy.url"] = get_database_url()
    connectable = async_engine_from_config(
        section,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)

    await connectable.dispose()


def run_migrations_online() -> None:
    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
