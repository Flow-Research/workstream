"""Add fulfillment ordinal sequence and hot-path composite/partial indexes.

Revision ID: 0016_security_and_perf
Revises: 0015_weekly_payout_cadence
Create Date: 2026-12-03
"""

from __future__ import annotations

from alembic import op

revision = "0016_security_and_perf"
down_revision = "0015_weekly_payout_cadence"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("SET LOCAL search_path = pg_catalog, public, pg_temp")
    # Sequence backing concurrent CompensationFulfillmentRoot.ordinal allocation
    op.execute(
        """
        CREATE SEQUENCE IF NOT EXISTS public.compensation_fulfillment_roots_ordinal_seq
            AS BIGINT
            START WITH 1
            INCREMENT BY 1
            MINVALUE 1
            NO MAXVALUE
            CACHE 1
        """
    )
    op.execute(
        """
        SELECT setval(
            'public.compensation_fulfillment_roots_ordinal_seq',
            GREATEST(COALESCE((SELECT MAX(ordinal) FROM public.compensation_fulfillment_roots), 0), 1),
            (SELECT MAX(ordinal) IS NOT NULL FROM public.compensation_fulfillment_roots)
        )
        """
    )
    # 1. Task queue & project task listings
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS ix_workstream_tasks_project_status_created_id
            ON public.workstream_tasks (project_id, status, created_at, id);
        """
    )
    # 2. Claimable ready-queue partial index
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS ix_workstream_tasks_project_ready_unassigned
            ON public.workstream_tasks (project_id, created_at, id)
            WHERE status = 'ready' AND assigned_to IS NULL;
        """
    )
    # 3. Contributor finance earnings lookup
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS ix_finance_obligations_source_contributor
            ON public.finance_obligations (source_instance_id, contributor_id);
        """
    )
    # 4. Finance admin obligation listings & batch release scan
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS ix_finance_obligations_source_project_status_admitted
            ON public.finance_obligations (
                source_instance_id, project_id, operational_status, admitted_at DESC, id DESC
            );
        """
    )
    # 5. Project assignment queue & status scans
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS ix_task_assignments_project_status_updated_id
            ON public.task_assignments (project_id, status, updated_at, id);
        """
    )
    # 6. Review chain cursor & task review history lookups
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS ix_reviews_project_task_completed_id
            ON public.reviews (project_id, task_id, completed_at, id);
        """
    )
    # 7. Latest revision preparation per assignment
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS ix_task_revision_preparations_assignment_created
            ON public.task_revision_preparations (assignment_id, created_at DESC);
        """
    )


def downgrade() -> None:
    raise NotImplementedError("0016_security_and_perf is forward-only")
