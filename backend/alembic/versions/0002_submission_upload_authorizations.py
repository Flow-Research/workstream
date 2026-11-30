"""Add single-use submission upload authorizations table and intake operation bindings."""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0002_submission_upload_auth"
down_revision = "0001_v01_baseline"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create submission_upload_authorizations, bind intake operations, and extend rate-control scope."""
    op.create_table(
        "submission_upload_authorizations",
        sa.Column("id", sa.Uuid(as_uuid=False), primary_key=True, nullable=False),
        sa.Column("project_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("task_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("assignment_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("actor_profile_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("identity_link_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("idempotency_key", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("byte_count", sa.BigInteger(), nullable=False),
        sa.Column("sha256", sa.String(length=71), nullable=False),
        sa.Column("feedback", sa.String(length=4096), nullable=True),
        sa.Column("metadata_sha256", sa.String(length=71), nullable=False),
        sa.Column("token_hash", sa.String(length=71), nullable=False),
        sa.Column("generation", sa.BigInteger(), nullable=False),
        sa.Column("issuing_grant_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("issuance_decision_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("issued_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("consumed_operation_id", sa.Uuid(as_uuid=False), nullable=True),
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
            name="uq_submission_upload_auth_actor_key",
        ),
        sa.UniqueConstraint(
            "consumed_operation_id",
            name="uq_submission_upload_auth_consumed_op",
        ),
        sa.ForeignKeyConstraint(
            ["task_id", "project_id"],
            ["workstream_tasks.id", "workstream_tasks.project_id"],
            name="fk_submission_upload_auth_task",
            deferrable=True,
            initially="DEFERRED",
        ),
        sa.ForeignKeyConstraint(
            ["assignment_id", "task_id", "actor_profile_id"],
            ["task_assignments.id", "task_assignments.task_id", "task_assignments.contributor_id"],
            name="fk_submission_upload_auth_assignment",
            deferrable=True,
            initially="DEFERRED",
        ),
        sa.ForeignKeyConstraint(
            ["identity_link_id", "actor_profile_id"],
            ["actor_identity_links.id", "actor_identity_links.actor_profile_id"],
            name="fk_submission_upload_auth_identity",
            deferrable=True,
            initially="DEFERRED",
        ),
        sa.ForeignKeyConstraint(
            ["issuing_grant_id"],
            ["project_role_grants.id"],
            name="fk_submission_upload_auth_grant",
            deferrable=True,
            initially="DEFERRED",
        ),
        sa.ForeignKeyConstraint(
            ["issuance_decision_id"],
            ["audit_events.id"],
            name="fk_submission_upload_auth_decision",
            deferrable=True,
            initially="DEFERRED",
        ),
        sa.ForeignKeyConstraint(
            ["consumed_operation_id"],
            ["submission_intake_operations.id"],
            name="fk_submission_upload_auth_operation",
            deferrable=True,
            initially="DEFERRED",
        ),
        sa.CheckConstraint(
            "(get_byte(uuid_send(id), 6) >> 4) = 7 and (get_byte(uuid_send(id), 8) & 192) = 128",
            name="id_uuid7",
        ),
        sa.CheckConstraint(
            "byte_count between 1 and 524288000",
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
            "(consumed_at is null and consumed_operation_id is null) or "
            "(consumed_at is not null and consumed_operation_id is not null "
            "and consumed_at >= issued_at and consumed_at < expires_at)",
            name="consumed_shape",
        ),
        sa.CheckConstraint(
            "not (consumed_at is not null and revoked_at is not null)",
            name="not_both_consumed_and_revoked",
        ),
    )
    op.create_index(
        "ix_submission_upload_auth_assignment",
        "submission_upload_authorizations",
        ["assignment_id"],
    )

    op.add_column(
        "submission_intake_operations",
        sa.Column("upload_authorization_id", sa.Uuid(as_uuid=False), nullable=True),
    )
    op.add_column(
        "submission_intake_operations",
        sa.Column("expected_raw_byte_count", sa.BigInteger(), nullable=True),
    )
    op.add_column(
        "submission_intake_operations",
        sa.Column("expected_raw_sha256", sa.String(length=71), nullable=True),
    )
    op.create_unique_constraint(
        "uq_submission_intake_upload_authorization",
        "submission_intake_operations",
        ["upload_authorization_id"],
    )
    op.create_foreign_key(
        "fk_submission_intake_upload_authorization",
        "submission_intake_operations",
        "submission_upload_authorizations",
        ["upload_authorization_id"],
        ["id"],
        deferrable=True,
        initially="DEFERRED",
    )
    op.create_check_constraint(
        "upload_authorization_shape",
        "submission_intake_operations",
        "(upload_authorization_id is null and expected_raw_byte_count is null and expected_raw_sha256 is null) or "
        "(upload_authorization_id is not null and expected_raw_byte_count is not null "
        "and expected_raw_byte_count between 1 and maximum_raw_bytes and expected_raw_sha256 is not null "
        "and expected_raw_sha256 ~ '^sha256:[0-9a-f]{64}$')",
    )
    op.create_check_constraint(
        "eof_matches_expected",
        "submission_intake_operations",
        "raw_sha256 is null or expected_raw_sha256 is null or "
        "(raw_sha256 = expected_raw_sha256 and raw_byte_count = expected_raw_byte_count)",
    )

    op.execute(
        "ALTER TABLE api_rate_control_counters DROP CONSTRAINT ck_api_rate_control_counters_scope_token"
    )
    op.create_check_constraint(
        "scope_token",
        "api_rate_control_counters",
        "control_scope in ('first_access', 'admin_mutation', 'authorization_read', 'submission_upload_authorization')",
    )

    op.execute(
        """
        DO $audit_ext$
        DECLARE
            privacy_def text;
            action_def text;
        BEGIN
            SELECT pg_get_constraintdef(oid, false)
            INTO privacy_def
            FROM pg_constraint
            WHERE conrelid = 'public.audit_events'::regclass
              AND conname = 'ck_audit_events_authority_privacy_bounds';
            IF privacy_def IS NULL OR position('''submission_operation''' IN privacy_def) = 0 THEN
                RAISE EXCEPTION 'unexpected ck_audit_events_authority_privacy_bounds definition';
            END IF;
            privacy_def := replace(
                privacy_def,
                '(''submission_operation''::character varying)::text',
                '(''submission_operation''::character varying)::text, (''submission_upload_authorization''::character varying)::text'
            );
            IF position('submission_upload_authorization' IN privacy_def) = 0 THEN
                RAISE EXCEPTION 'failed to extend ck_audit_events_authority_privacy_bounds';
            END IF;
            EXECUTE 'ALTER TABLE public.audit_events DROP CONSTRAINT ck_audit_events_authority_privacy_bounds';
            EXECUTE 'ALTER TABLE public.audit_events ADD CONSTRAINT ck_audit_events_authority_privacy_bounds ' || privacy_def;

            SELECT pg_get_constraintdef(oid, false)
            INTO action_def
            FROM pg_constraint
            WHERE conrelid = 'public.audit_events'::regclass
              AND conname = 'ck_audit_events_authorization_action_evidence';
            IF action_def IS NULL OR position('''submission.intake.reserve''' IN action_def) = 0 THEN
                RAISE EXCEPTION 'unexpected ck_audit_events_authorization_action_evidence definition';
            END IF;
            action_def := replace(
                action_def,
                '(((action_id)::text = ''submission.intake.reserve''::text) AND ((permission_id)::text = ''submission.create''::text))',
                '(((action_id)::text = ''submission.intake.reserve''::text) AND ((permission_id)::text = ''submission.create''::text)) '
                'OR (((action_id)::text = ''submission.upload_authorize''::text) AND ((permission_id)::text = ''submission.create''::text))'
            );
            IF position('submission.upload_authorize' IN action_def) = 0 THEN
                RAISE EXCEPTION 'failed to extend ck_audit_events_authorization_action_evidence';
            END IF;
            EXECUTE 'ALTER TABLE public.audit_events DROP CONSTRAINT ck_audit_events_authorization_action_evidence';
            EXECUTE 'ALTER TABLE public.audit_events ADD CONSTRAINT ck_audit_events_authorization_action_evidence ' || action_def;
        END
        $audit_ext$;
        """
    )


def downgrade() -> None:
    """Reject destructive downgrade of submission upload authorization evidence."""
    raise RuntimeError(
        "0002_submission_upload_authorizations cannot be downgraded while retained operations may reference it"
    )
