"""Allow voluntary pre-submit contributor task skip receipts and audit evidence."""

from __future__ import annotations

from alembic import op

revision = "0004_contributor_task_skip"
down_revision = "0003_guide_doc_upload_auth"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint("task_command_action", "task_command_receipts", type_="check")
    op.create_check_constraint(
        "task_command_action",
        "task_command_receipts",
        "action_id in ('task.claim','task.skip','task.start','operations.task.start_override',"
        "'project.task.create','project.task.edit_draft','project.task.screen','project.task.release','project.task.publish')",
    )

    op.drop_constraint("task_command_state_shape", "task_command_receipts", type_="check")
    op.create_check_constraint(
        "task_command_state_shape",
        "task_command_receipts",
        "(status='pending' and assignment_id is null and contributor_id is null "
        "and locked_context_hash is null and response is null and committed_at is null) or "
        "(status='committed' and ((action_id in ('task.claim','task.skip','task.start','operations.task.start_override') "
        "and assignment_id is not null and contributor_id is not null) or "
        "(action_id in ('project.task.create','project.task.edit_draft','project.task.screen','project.task.release','project.task.publish') "
        "and assignment_id is null and contributor_id is null)) "
        "and locked_context_hash is not null and locked_context_hash ~ '^sha256:[0-9a-f]{64}$' "
        "and response is not null and jsonb_typeof(response)='object' and committed_at is not null)",
    )

    op.drop_constraint("task_command_contributor", "task_command_receipts", type_="check")
    op.create_check_constraint(
        "task_command_contributor",
        "task_command_receipts",
        "status='pending' or action_id in ('project.task.create','project.task.edit_draft','project.task.screen','project.task.release','project.task.publish') "
        "or (action_id='operations.task.start_override' and actor_profile_id<>contributor_id) "
        "or (action_id in ('task.claim','task.skip','task.start') and actor_profile_id=contributor_id)",
    )

    op.execute(
        """
        DO $audit_ext$
        DECLARE
            action_def text;
        BEGIN
            SELECT pg_get_constraintdef(oid, false)
            INTO action_def
            FROM pg_constraint
            WHERE conrelid = 'public.audit_events'::regclass
              AND conname = 'ck_audit_events_authorization_action_evidence';
            IF action_def IS NULL OR position('''task.claim''' IN action_def) = 0 THEN
                RAISE EXCEPTION 'unexpected ck_audit_events_authorization_action_evidence definition';
            END IF;
            action_def := replace(
                action_def,
                '(((action_id)::text = ''task.claim''::text) AND ((permission_id)::text = ''task.claim''::text))',
                '(((action_id)::text = ''task.claim''::text) AND ((permission_id)::text = ''task.claim''::text)) '
                'OR (((action_id)::text = ''task.skip''::text) AND ((permission_id)::text = ''task.claim''::text))'
            );
            IF position('task.skip' IN action_def) = 0 THEN
                RAISE EXCEPTION 'failed to extend ck_audit_events_authorization_action_evidence';
            END IF;
            EXECUTE 'ALTER TABLE public.audit_events DROP CONSTRAINT ck_audit_events_authorization_action_evidence';
            EXECUTE 'ALTER TABLE public.audit_events ADD CONSTRAINT ck_audit_events_authorization_action_evidence ' || action_def;
        END
        $audit_ext$;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DO $audit_ext$
        DECLARE
            action_def text;
        BEGIN
            SELECT pg_get_constraintdef(oid, false)
            INTO action_def
            FROM pg_constraint
            WHERE conrelid = 'public.audit_events'::regclass
              AND conname = 'ck_audit_events_authorization_action_evidence';
            IF action_def IS NOT NULL AND position('task.skip' IN action_def) > 0 THEN
                action_def := replace(
                    action_def,
                    ' OR (((action_id)::text = ''task.skip''::text) AND ((permission_id)::text = ''task.claim''::text))',
                    ''
                );
                EXECUTE 'ALTER TABLE public.audit_events DROP CONSTRAINT ck_audit_events_authorization_action_evidence';
                EXECUTE 'ALTER TABLE public.audit_events ADD CONSTRAINT ck_audit_events_authorization_action_evidence ' || action_def;
            END IF;
        END
        $audit_ext$;
        """
    )

    op.drop_constraint("task_command_contributor", "task_command_receipts", type_="check")
    op.create_check_constraint(
        "task_command_contributor",
        "task_command_receipts",
        "status='pending' or action_id in ('project.task.create','project.task.edit_draft','project.task.screen','project.task.release','project.task.publish') "
        "or (action_id='operations.task.start_override' and actor_profile_id<>contributor_id) "
        "or (action_id in ('task.claim','task.start') and actor_profile_id=contributor_id)",
    )

    op.drop_constraint("task_command_state_shape", "task_command_receipts", type_="check")
    op.create_check_constraint(
        "task_command_state_shape",
        "task_command_receipts",
        "(status='pending' and assignment_id is null and contributor_id is null "
        "and locked_context_hash is null and response is null and committed_at is null) or "
        "(status='committed' and ((action_id in ('task.claim','task.start','operations.task.start_override') "
        "and assignment_id is not null and contributor_id is not null) or "
        "(action_id in ('project.task.create','project.task.edit_draft','project.task.screen','project.task.release','project.task.publish') "
        "and assignment_id is null and contributor_id is null)) "
        "and locked_context_hash is not null and locked_context_hash ~ '^sha256:[0-9a-f]{64}$' "
        "and response is not null and jsonb_typeof(response)='object' and committed_at is not null)",
    )

    op.drop_constraint("task_command_action", "task_command_receipts", type_="check")
    op.create_check_constraint(
        "task_command_action",
        "task_command_receipts",
        "action_id in ('task.claim','task.start','operations.task.start_override',"
        "'project.task.create','project.task.edit_draft','project.task.screen','project.task.release','project.task.publish')",
    )
