"""Add weekly payout cadence and cutoff configuration to finance_project_execution.

Revision ID: 0015_weekly_payout_cadence
Revises: 0014_contributor_bank_accounts
Create Date: 2026-12-02
"""

from __future__ import annotations

from alembic import op

revision = "0015_weekly_payout_cadence"
down_revision = "0014_contributor_bank_accounts"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("SET LOCAL search_path = pg_catalog, public, pg_temp")
    op.execute(
        """
        ALTER TABLE public.finance_project_execution
            ADD COLUMN payout_cadence VARCHAR(16) NOT NULL DEFAULT 'weekly',
            ADD COLUMN payout_cutoff_weekday SMALLINT NOT NULL DEFAULT 3,
            ADD COLUMN payout_cutoff_hour_utc SMALLINT NOT NULL DEFAULT 23,
            ADD COLUMN payout_cutoff_minute_utc SMALLINT NOT NULL DEFAULT 59,
            ADD CONSTRAINT ck_finance_project_execution_payout_cadence
                CHECK (payout_cadence IN ('immediate', 'weekly')),
            ADD CONSTRAINT ck_finance_project_execution_cutoff_weekday
                CHECK (payout_cutoff_weekday BETWEEN 0 AND 6),
            ADD CONSTRAINT ck_finance_project_execution_cutoff_hour
                CHECK (payout_cutoff_hour_utc BETWEEN 0 AND 23),
            ADD CONSTRAINT ck_finance_project_execution_cutoff_minute
                CHECK (payout_cutoff_minute_utc BETWEEN 0 AND 59)
        """
    )


def downgrade() -> None:
    raise NotImplementedError("0015_weekly_payout_cadence is forward-only")
