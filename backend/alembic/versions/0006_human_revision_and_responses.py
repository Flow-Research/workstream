"""Dual-source human-review revision custody and intake finding-response storage."""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0006_human_revision_responses"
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
            sa.Column("finding_responses_json", postgresql.JSONB(none_as_null=True), nullable=True),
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
                 AND jsonb_typeof(finding_responses_json) = 'array'
                 AND octet_length(finding_responses_json::text) <= 2097152
                 AND finding_responses_sha256 IS NOT NULL
                 AND finding_responses_sha256 ~ '^sha256:[0-9a-f]{{64}}$')
            )
            """
        )

    # Scope checker-routing INSERT triggers to source_kind='checker_routing' while keeping
    # UPDATE/DELETE immutability unconditional, and add dedicated human_review guards.
    for stmt in (
        """
        CREATE OR REPLACE FUNCTION public.guard_human_revision_preparation()
        RETURNS trigger
        LANGUAGE plpgsql
        SET search_path TO 'pg_catalog', 'public', 'pg_temp'
        AS $$
        DECLARE
            r public.reviews%ROWTYPE;
            t public.workstream_tasks%ROWTYPE;
            s public.submissions%ROWTYPE;
        BEGIN
            SELECT * INTO t FROM public.workstream_tasks WHERE id = NEW.task_id;
            SELECT * INTO s FROM public.submissions WHERE id = NEW.submission_id;
            SELECT * INTO r FROM public.reviews WHERE id = NEW.source_review_id;
            IF t.id IS NULL OR s.id IS NULL OR r.id IS NULL
               OR r.decision <> 'needs_revision'
               OR t.status <> 'needs_revision'
               OR s.attempt_status <> 'needs_revision'
               OR ROW(NEW.project_id, NEW.task_id, NEW.assignment_id, NEW.submission_id, NEW.source_submission_version)
                  IS DISTINCT FROM ROW(r.project_id, r.task_id, r.task_assignment_id, r.submission_id, r.submission_version)
               OR NEW.contributor_id IS DISTINCT FROM s.contributor_id
               OR NEW.creation_xid IS DISTINCT FROM pg_current_xact_id()::text THEN
                RAISE EXCEPTION 'human revision preparation lineage mismatch' USING ERRCODE = '23514';
            END IF;
            IF NEW.clock_observed_at IS NULL THEN
                NEW.clock_observed_at := clock_timestamp();
            END IF;
            RETURN NEW;
        END $$
        """,
        """
        CREATE OR REPLACE FUNCTION public.guard_human_revision_exhaustion()
        RETURNS trigger
        LANGUAGE plpgsql
        SET search_path TO 'pg_catalog', 'public', 'pg_temp'
        AS $$
        DECLARE
            r public.reviews%ROWTYPE;
            s public.submissions%ROWTYPE;
        BEGIN
            SELECT * INTO s FROM public.submissions WHERE id = NEW.source_submission_id;
            SELECT * INTO r FROM public.reviews WHERE id = NEW.source_review_id;
            IF s.id IS NULL OR r.id IS NULL
               OR r.decision <> 'needs_revision'
               OR ROW(NEW.project_id, NEW.task_id, NEW.assignment_id, NEW.source_submission_id)
                  IS DISTINCT FROM ROW(r.project_id, r.task_id, r.task_assignment_id, r.submission_id)
               OR NEW.contributor_id IS DISTINCT FROM s.contributor_id
               OR NEW.creation_xid IS DISTINCT FROM pg_current_xact_id()::text THEN
                RAISE EXCEPTION 'human revision exhaustion lineage mismatch' USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END $$
        """,
        "DROP TRIGGER a_revision_preparation_clock ON public.task_revision_preparations",
        "CREATE TRIGGER a_revision_preparation_clock BEFORE INSERT ON public.task_revision_preparations FOR EACH ROW WHEN (NEW.source_kind = 'checker_routing') EXECUTE FUNCTION public.project_revision_preparation_clock()",
        "DROP TRIGGER revision_preparation_immutable ON public.task_revision_preparations",
        "CREATE TRIGGER revision_preparation_immutable BEFORE UPDATE OR DELETE ON public.task_revision_preparations FOR EACH ROW EXECUTE FUNCTION public.guard_revision_preparation()",
        "CREATE TRIGGER revision_preparation_insert_checker BEFORE INSERT ON public.task_revision_preparations FOR EACH ROW WHEN (NEW.source_kind = 'checker_routing') EXECUTE FUNCTION public.guard_revision_preparation()",
        "CREATE TRIGGER revision_preparation_insert_human BEFORE INSERT ON public.task_revision_preparations FOR EACH ROW WHEN (NEW.source_kind = 'human_review') EXECUTE FUNCTION public.guard_human_revision_preparation()",
        "DROP TRIGGER revision_preparation_closure ON public.task_revision_preparations",
        "CREATE CONSTRAINT TRIGGER revision_preparation_closure AFTER INSERT ON public.task_revision_preparations DEFERRABLE INITIALLY DEFERRED FOR EACH ROW WHEN (NEW.source_kind = 'checker_routing') EXECUTE FUNCTION public.guard_revision_preparation_closure()",
        "DROP TRIGGER revision_exhaustion_guard ON public.task_revision_exhaustions",
        "CREATE TRIGGER revision_exhaustion_guard BEFORE UPDATE OR DELETE ON public.task_revision_exhaustions FOR EACH ROW EXECUTE FUNCTION public.guard_task_revision_exhaustion()",
        "CREATE TRIGGER revision_exhaustion_insert_checker BEFORE INSERT ON public.task_revision_exhaustions FOR EACH ROW WHEN (NEW.source_kind = 'checker_routing') EXECUTE FUNCTION public.guard_task_revision_exhaustion()",
        "CREATE TRIGGER revision_exhaustion_insert_human BEFORE INSERT ON public.task_revision_exhaustions FOR EACH ROW WHEN (NEW.source_kind = 'human_review') EXECUTE FUNCTION public.guard_human_revision_exhaustion()",
        "DROP TRIGGER revision_exhaustion_closure ON public.task_revision_exhaustions",
        "CREATE CONSTRAINT TRIGGER revision_exhaustion_closure AFTER INSERT ON public.task_revision_exhaustions DEFERRABLE INITIALLY DEFERRED FOR EACH ROW WHEN (NEW.source_kind = 'checker_routing') EXECUTE FUNCTION public.guard_task_revision_exhaustion_closure()",
        """
        CREATE FUNCTION public.guard_human_revision_exhaustion_closure() RETURNS trigger
            LANGUAGE plpgsql
            SET search_path TO 'pg_catalog', 'public', 'pg_temp'
            AS $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1
                FROM public.workstream_tasks t
                JOIN public.task_assignments a ON a.id = NEW.assignment_id AND a.task_id = t.id
                JOIN public.submissions s ON s.id = NEW.source_submission_id AND s.task_assignment_id = a.id
                WHERE t.id = NEW.task_id
                  AND t.status = 'ready'
                  AND t.assigned_to IS NULL
                  AND a.status = 'revision_exhausted'
                  AND a.released_at = NEW.exhausted_at
                  AND s.attempt_status = 'rejected'
                  AND s.status_reason = 'revision_limit_reached'
            ) THEN
                RAISE EXCEPTION 'human revision exhaustion closure state mismatch' USING ERRCODE = '23514';
            END IF;
            RETURN NULL;
        END $$
        """,
        "CREATE CONSTRAINT TRIGGER revision_exhaustion_closure_human AFTER INSERT ON public.task_revision_exhaustions DEFERRABLE INITIALLY DEFERRED FOR EACH ROW WHEN (NEW.source_kind = 'human_review') EXECUTE FUNCTION public.guard_human_revision_exhaustion_closure()",
    ):
        op.execute(stmt)


def downgrade() -> None:
    """Revert HR-E dual-source revision columns and intake finding-response columns."""
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM public.task_revision_preparations WHERE source_kind = 'human_review')
               OR EXISTS (SELECT 1 FROM public.task_revision_exhaustions WHERE source_kind = 'human_review')
               OR EXISTS (SELECT 1 FROM public.task_revision_expirations WHERE source_kind = 'human_review')
               OR EXISTS (SELECT 1 FROM public.submission_intake_operations WHERE finding_responses_json IS NOT NULL)
               OR EXISTS (SELECT 1 FROM public.submission_upload_authorizations WHERE finding_responses_json IS NOT NULL) THEN
                RAISE EXCEPTION 'cannot downgrade 0006_human_revision_and_responses while human-review revision or finding-response rows exist'
                    USING ERRCODE = '23514';
            END IF;
        END $$;
        """
    )
    for stmt in (
        "DROP TRIGGER revision_exhaustion_closure_human ON public.task_revision_exhaustions",
        "DROP FUNCTION public.guard_human_revision_exhaustion_closure()",
        "DROP TRIGGER revision_exhaustion_closure ON public.task_revision_exhaustions",
        "CREATE CONSTRAINT TRIGGER revision_exhaustion_closure AFTER INSERT ON public.task_revision_exhaustions DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.guard_task_revision_exhaustion_closure()",
        "DROP TRIGGER revision_exhaustion_insert_human ON public.task_revision_exhaustions",
        "DROP TRIGGER revision_exhaustion_insert_checker ON public.task_revision_exhaustions",
        "DROP TRIGGER revision_exhaustion_guard ON public.task_revision_exhaustions",
        "CREATE TRIGGER revision_exhaustion_guard BEFORE INSERT OR UPDATE OR DELETE ON public.task_revision_exhaustions FOR EACH ROW EXECUTE FUNCTION public.guard_task_revision_exhaustion()",
        "DROP TRIGGER revision_preparation_closure ON public.task_revision_preparations",
        "CREATE CONSTRAINT TRIGGER revision_preparation_closure AFTER INSERT ON public.task_revision_preparations DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.guard_revision_preparation_closure()",
        "DROP TRIGGER revision_preparation_insert_human ON public.task_revision_preparations",
        "DROP TRIGGER revision_preparation_insert_checker ON public.task_revision_preparations",
        "DROP TRIGGER revision_preparation_immutable ON public.task_revision_preparations",
        "CREATE TRIGGER revision_preparation_immutable BEFORE INSERT OR UPDATE OR DELETE ON public.task_revision_preparations FOR EACH ROW EXECUTE FUNCTION public.guard_revision_preparation()",
        "DROP TRIGGER a_revision_preparation_clock ON public.task_revision_preparations",
        "CREATE TRIGGER a_revision_preparation_clock BEFORE INSERT ON public.task_revision_preparations FOR EACH ROW EXECUTE FUNCTION public.project_revision_preparation_clock()",
        "DROP FUNCTION public.guard_human_revision_exhaustion()",
        "DROP FUNCTION public.guard_human_revision_preparation()",
    ):
        op.execute(stmt)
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
