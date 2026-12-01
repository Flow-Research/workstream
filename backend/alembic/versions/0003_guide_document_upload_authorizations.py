"""Add single-use guide document upload authorizations table."""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0003_guide_doc_upload_auth"
down_revision = "0002_submission_upload_auth"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create guide_document_upload_authorizations for streamed guide document uploads."""
    op.create_table(
        "guide_document_upload_authorizations",
        sa.Column("id", sa.Uuid(as_uuid=False), primary_key=True, nullable=False),
        sa.Column("project_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("guide_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("document_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("actor_profile_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("identity_link_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("idempotency_key", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("media_type", sa.String(length=128), nullable=False),
        sa.Column("byte_count", sa.BigInteger(), nullable=False),
        sa.Column("sha256", sa.String(length=71), nullable=False),
        sa.Column("metadata_sha256", sa.String(length=71), nullable=False),
        sa.Column("token_hash", sa.String(length=71), nullable=False),
        sa.Column("generation", sa.BigInteger(), nullable=False),
        sa.Column("issuance_decision_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("issued_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.UniqueConstraint(
            "actor_profile_id",
            "idempotency_key",
            name="uq_guide_doc_upload_auth_actor_key",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            name="fk_guide_doc_upload_auth_project",
            deferrable=True,
            initially="DEFERRED",
        ),
        sa.ForeignKeyConstraint(
            ["guide_id"],
            ["project_guides.id"],
            name="fk_guide_doc_upload_auth_guide",
            deferrable=True,
            initially="DEFERRED",
        ),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["guide_source_snapshot_items.id"],
            name="fk_guide_doc_upload_auth_document",
            deferrable=True,
            initially="DEFERRED",
        ),
        sa.ForeignKeyConstraint(
            ["identity_link_id", "actor_profile_id"],
            ["actor_identity_links.id", "actor_identity_links.actor_profile_id"],
            name="fk_guide_doc_upload_auth_identity",
            deferrable=True,
            initially="DEFERRED",
        ),
        sa.ForeignKeyConstraint(
            ["issuance_decision_id"],
            ["audit_events.id"],
            name="fk_guide_doc_upload_auth_decision",
            deferrable=True,
            initially="DEFERRED",
        ),
        sa.CheckConstraint(
            "(get_byte(uuid_send(id), 6) >> 4) = 7 and (get_byte(uuid_send(id), 8) & 192) = 128",
            name="id_uuid7",
        ),
        sa.CheckConstraint(
            "byte_count > 0",
            name="byte_count",
        ),
        sa.CheckConstraint(
            "sha256 ~ '^sha256:[0-9a-f]{64}$' and metadata_sha256 ~ '^sha256:[0-9a-f]{64}$' "
            "and token_hash ~ '^sha256:[0-9a-f]{64}$'",
            name="digests",
        ),
        sa.CheckConstraint(
            "generation > 0",
            name="generation",
        ),
        sa.CheckConstraint(
            "expires_at = issued_at + interval '10 minutes'",
            name="expiry",
        ),
        sa.CheckConstraint(
            "consumed_at is null or (consumed_at >= issued_at and consumed_at < expires_at)",
            name="consumed_shape",
        ),
        sa.CheckConstraint(
            "not (consumed_at is not null and revoked_at is not null)",
            name="not_both_consumed_and_revoked",
        ),
    )
    op.create_index(
        "ix_guide_doc_upload_auth_document",
        "guide_document_upload_authorizations",
        ["document_id"],
    )


def downgrade() -> None:
    """Drop guide_document_upload_authorizations."""
    op.drop_index("ix_guide_doc_upload_auth_document", table_name="guide_document_upload_authorizations")
    op.drop_table("guide_document_upload_authorizations")
