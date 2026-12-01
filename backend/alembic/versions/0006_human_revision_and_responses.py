"""Dual-source human-review revision custody and intake finding-response storage."""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0006_human_revision_and_responses"
down_revision = "0005_coverage_hold_and_retry"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Extend revision tables with closed source_kind XOR source_review_id and intake finding_responses."""
    for table in (
        "task_revision_preparations",
        "task_revision_expirations",
        "task_revision_exhaustions",
    ):
        op.add_column(
            table,
            sa.Column(
                "source_kind",
                sa.String(length=32),
                nullable=False,
                server_default="checker_routing",
            ),
        )
        op.add_column(
            table,
            sa.Column("source_review_id", sa.Uuid(), nullable=True),
        )
        op.alter_column(
            table,
            "routing_manifest_id",
            existing_type=sa.Uuid(),
            nullable=True,
        )
        op.create_foreign_key(
            f"fk_{table}_source_review",
            table,
            "reviews",
            ["source_review_id"],
            ["id"],
            ondelete="RESTRICT",
        )
        op.execute(
            f"""
            ALTER TABLE public.{table}
            ADD CONSTRAINT ck_{table}_source_xor CHECK (
                (source_kind = 'checker_routing'
                 AND routing_manifest_id IS NOT NULL
                 AND source_review_id IS NULL)
                OR
                (source_kind = 'human_review'
                 AND source_review_id IS NOT NULL
                 AND routing_manifest_id IS NULL)
            )
            """
        )

    op.create_index(
        "uq_revision_preparation_human_root",
        "task_revision_preparations",
        ["source_review_id"],
        unique=True,
        postgresql_where=sa.text("predecessor_id IS NULL AND source_review_id IS NOT NULL"),
    )
    op.create_index(
        "uq_revision_exhaustion_human_source",
        "task_revision_exhaustions",
        ["source_review_id"],
        unique=True,
        postgresql_where=sa.text("source_review_id IS NOT NULL"),
    )
    op.create_index(
        "uq_revision_expiration_human_source",
        "task_revision_expirations",
        ["source_review_id"],
        unique=True,
        postgresql_where=sa.text("source_review_id IS NOT NULL"),
    )

    # Bounded finding_responses custody on single-request intake & upload authorizations.
    for intake_table in ("submission_upload_authorizations", "submission_intake_operations"):
        op.add_column(
            intake_table,
            sa.Column("finding_responses_json", sa.Text(), nullable=True),
        )
        op.add_column(
            intake_table,
            sa.Column("finding_responses_sha256", sa.String(length=71), nullable=True),
        )
        op.execute(
            f"""
            ALTER TABLE public.{intake_table}
            ADD CONSTRAINT ck_{intake_table}_finding_responses CHECK (
                (finding_responses_json IS NULL AND finding_responses_sha256 IS NULL)
                OR
                (finding_responses_json IS NOT NULL
                 AND octet_length(finding_responses_json) <= 2097152
                 AND finding_responses_sha256 ~ '^sha256:[0-9a-f]{{64}}$')
            )
            """
        )


def downgrade() -> None:
    """Revert HR-E dual-source revision columns and intake finding-response columns."""
    for intake_table in ("submission_intake_operations", "submission_upload_authorizations"):
        op.execute(
            f"ALTER TABLE public.{intake_table} "
            f"DROP CONSTRAINT ck_{intake_table}_finding_responses"
        )
        op.drop_column(intake_table, "finding_responses_sha256")
        op.drop_column(intake_table, "finding_responses_json")

    op.drop_index("uq_revision_expiration_human_source", table_name="task_revision_expirations")
    op.drop_index("uq_revision_exhaustion_human_source", table_name="task_revision_exhaustions")
    op.drop_index("uq_revision_preparation_human_root", table_name="task_revision_preparations")

    for table in (
        "task_revision_exhaustions",
        "task_revision_expirations",
        "task_revision_preparations",
    ):
        op.execute(f"ALTER TABLE public.{table} DROP CONSTRAINT ck_{table}_source_xor")
        op.drop_constraint(f"fk_{table}_source_review", table, type_="foreignkey")
        op.alter_column(
            table,
            "routing_manifest_id",
            existing_type=sa.Uuid(),
            nullable=False,
        )
        op.drop_column(table, "source_review_id")
        op.drop_column(table, "source_kind")
