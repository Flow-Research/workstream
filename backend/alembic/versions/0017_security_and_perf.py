"""Add hot-path composite and partial indexes for tasks, finance, assignments, reviews, and revisions.

Revision ID: 0017_security_and_perf
Revises: 0016_human_rev_intake_expiry
Create Date: 2026-12-03
"""

from __future__ import annotations

from alembic import op

revision = "0017_security_and_perf"
down_revision = "0016_human_rev_intake_expiry"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("SET LOCAL search_path = pg_catalog, public, pg_temp")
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
    # 8. Periodic human-review revision deadline expiry scan (every 60s)
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS ix_task_revision_preparations_human_deadline
            ON public.task_revision_preparations (deadline_at, id)
            WHERE source_kind = 'human_review' AND deadline_at IS NOT NULL;
        """
    )
    # 9. Revision preparation lookups by source submission (feedback & task context)
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS ix_task_revision_preparations_submission
            ON public.task_revision_preparations (submission_id);
        """
    )


def downgrade() -> None:
    raise NotImplementedError("0017_security_and_perf is forward-only")
