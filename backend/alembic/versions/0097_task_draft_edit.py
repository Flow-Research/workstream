"""Bind draft edits to current manager authority and immutable command evidence."""

from alembic import op
from sqlalchemy import text

revision = "0097_task_draft_edit"
down_revision = "0096_task_bulk_input"
branch_labels = None
depends_on = None


def _replace(definition, old, new, count=1):
    if definition.count(old) != count:
        raise RuntimeError("Unexpected predecessor definition for task draft editing")
    return definition.replace(old, new)


def upgrade() -> None:
    db = op.get_bind()
    for table, name, count in (
        ("audit_events", "ck_audit_events_authorization_action_evidence", 2),
        ("task_command_receipts", "ck_task_command_receipts_task_command_action", 1),
        ("task_command_receipts", "ck_task_command_receipts_task_command_state_shape", 1),
        ("task_command_receipts", "ck_task_command_receipts_task_command_contributor", 1),
    ):
        definition = db.execute(text(
            "SELECT pg_catalog.pg_get_constraintdef(oid) FROM pg_catalog.pg_constraint "
            "WHERE conrelid=CAST(:relation AS regclass) AND conname=:name"
        ), {"relation": "public." + table, "name": name}).scalar_one()
        if table == "audit_events":
            old = "(((action_id)::text = 'project.task.create'::text) AND ((permission_id)::text = 'project.task.manage'::text))"
            new = old + " OR " + old.replace("project.task.create", "project.task.edit_draft")
        else:
            old = "('project.task.create'::character varying)::text"
            new = old + ", " + old.replace("project.task.create", "project.task.edit_draft")
        definition = _replace(definition, old, new, count)
        op.execute(f"ALTER TABLE public.{table} DROP CONSTRAINT {name}")
        op.execute(f"ALTER TABLE public.{table} ADD CONSTRAINT {name} {definition}")

    guard = db.execute(text(
        "SELECT pg_catalog.pg_get_functiondef('public.guard_task_management_audit()'::regprocedure)"
    )).scalar_one()
    guard = _replace(guard, "('TaskCreated','TaskScreened','TaskReleased')",
                     "('TaskCreated','TaskDraftEdited','TaskScreened','TaskReleased')")
    guard = _replace(guard, "when 'TaskScreened' then",
                     "when 'TaskDraftEdited' then 'project.task.edit_draft' when 'TaskScreened' then")
    guard = _replace(guard, "t.status=new.to_status",
                     "t.status=case when new.event_type='TaskDraftEdited' then 'draft' else new.to_status end")
    guard = _replace(guard, "case when new.event_type='TaskCreated' then null",
                     "case when new.event_type='TaskDraftEdited' then 'lifecycle_fact_recorded' "
                     "when new.event_type='TaskCreated' then null")
    guard = _replace(guard, "or (new.event_type in ('TaskScreened','TaskReleased')",
                     """or (new.event_type='TaskDraftEdited' and new.from_status is null and new.to_status is null
                         and facts->'reason'='null'::jsonb and payload=jsonb_build_object('references',refs,
                         'manager_authority_facts',facts,'authorization_resource_digest',digest))
                        or (new.event_type in ('TaskScreened','TaskReleased')""")
    op.execute(guard)


def downgrade() -> None:
    raise RuntimeError("Draft edit authority migration is forward-only")
