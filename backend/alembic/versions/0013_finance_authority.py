"""Admit Finance and Compensation fulfillment executor service identities on actor_profiles."""

from alembic import op
import sqlalchemy as sa

revision = "0013_finance_authority"
down_revision = "0012_finance_storage"
branch_labels = None
depends_on = None

_NEW_IDENTITIES = (
    "workstream.compensation.fulfillment_executor",
    "workstream.finance.fulfillment_executor",
)


def upgrade() -> None:
    """Extend ck_actor_profiles_kind_service_identity with the two new fulfillment executors."""
    op.execute("SET LOCAL search_path=pg_catalog,public,pg_temp")
    op.execute("LOCK TABLE public.actor_profiles IN ACCESS EXCLUSIVE MODE")
    anchor = "('workstream.compensation.adapter'::character varying)::text"
    definition = op.get_bind().execute(
        sa.text(
            "SELECT pg_catalog.pg_get_constraintdef(oid) FROM pg_catalog.pg_constraint "
            "WHERE conrelid='public.actor_profiles'::regclass "
            "AND conname='ck_actor_profiles_kind_service_identity'"
        )
    ).scalar_one()
    if definition.count(anchor) != 1 or any(name in definition for name in _NEW_IDENTITIES):
        raise RuntimeError("actor_profiles service identity constraint shape changed")
    addition = "".join(f", ('{name}'::character varying)::text" for name in _NEW_IDENTITIES)
    op.execute("ALTER TABLE public.actor_profiles DROP CONSTRAINT ck_actor_profiles_kind_service_identity")
    op.execute(
        "ALTER TABLE public.actor_profiles ADD CONSTRAINT ck_actor_profiles_kind_service_identity "
        + definition.replace(anchor, anchor + addition)
    )


def downgrade() -> None:
    """Service identity registrations cannot be downgraded in place."""
    raise RuntimeError("Workstream v0.1 migrations cannot be downgraded; recreate the database")
