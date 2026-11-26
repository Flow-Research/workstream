"""Publish drafts atomically while preserving already locked tasks and original receipts."""

from alembic import op
from sqlalchemy import text

revision = "0098_task_publication"
down_revision = "0097_task_draft_edit"
branch_labels = None
depends_on = None


def _replace(value, old, new, expected=1):
    if value.count(old) != expected:
        raise RuntimeError("Unexpected predecessor definition for task publication")
    return value.replace(old, new)


def _function(signature, replacements):
    definition = op.get_bind().execute(text(
        "SELECT pg_catalog.pg_get_functiondef(CAST(:signature AS regprocedure))"
    ), {"signature": signature}).scalar_one()
    for old, new in replacements:
        definition = _replace(definition, old, new)
    op.execute(definition)


def _admit_publication(table, name, *, audit=False):
    definition = op.get_bind().execute(text(
        "SELECT pg_catalog.pg_get_constraintdef(oid) FROM pg_catalog.pg_constraint "
        "WHERE conrelid=CAST(:table AS regclass) AND conname=:name"
    ), {"table": "public." + table, "name": name}).scalar_one()
    if audit:
        screen = "(((action_id)::text = 'project.task.screen'::text) AND ((permission_id)::text = 'project.task.manage'::text))"
        updated = _replace(definition, screen, screen + " OR " + screen.replace("task.screen", "task.publish"), 2)
    else:
        screen = "('project.task.screen'::character varying)::text"
        updated = _replace(definition, screen, screen + ", " + screen.replace("task.screen", "task.publish"))
    op.execute(f"ALTER TABLE public.{table} DROP CONSTRAINT {name}")
    op.execute(f"ALTER TABLE public.{table} ADD CONSTRAINT {name} {updated}")


def upgrade() -> None:
    # Previously screened tasks keep every policy stamp. A manager must still publish them.
    op.execute("UPDATE public.workstream_tasks SET status='draft' WHERE status='screening'")
    op.execute("SET CONSTRAINTS ALL IMMEDIATE")
    op.execute("ALTER TABLE public.workstream_tasks DROP CONSTRAINT ck_workstream_tasks_status")
    op.execute("ALTER TABLE public.workstream_tasks ADD CONSTRAINT ck_workstream_tasks_status "
               "CHECK(status IN ('draft','ready','in_progress','submitted','evaluation_pending',"
               "'review_pending','needs_revision','accepted'))")

    _function("public.protect_task_contribution_stamp()", (
        ("AND NEW.status='screening'", "AND NEW.status='ready'"),
        ("requires initial screening", "requires publication"),
    ))
    _function("public.guard_revision_task_lineage_update()", (
        ("IF OLD.status IN ('draft','screening') THEN RETURN NEW; END IF;",
         "IF OLD.status='draft' AND OLD.locked_guide_version IS NULL AND NEW.status='ready' THEN RETURN NEW; END IF;"),
    ))
    _admit_publication("audit_events", "ck_audit_events_authorization_action_evidence", audit=True)
    for name in ("ck_task_command_receipts_task_command_action", "ck_task_command_receipts_task_command_contributor",
                 "ck_task_command_receipts_task_command_state_shape"):
        _admit_publication("task_command_receipts", name)
    batch_actions = "action_id IN ('project.task.screen','project.task.release','project.task.publish')"
    for table, name, check in (
        ("task_command_receipts", "ck_task_command_receipts_ck_task_command_receipts_task__e841",
         "batch_transition_receipt_id IS NULL OR " + batch_actions),
        ("task_batch_transition_receipts", "ck_task_batch_transition_receipts_ck_task_batch_transit_bcd1",
         batch_actions),
    ):
        op.execute(f"ALTER TABLE public.{table} DROP CONSTRAINT {name}")
        op.execute(f"ALTER TABLE public.{table} ADD CONSTRAINT {name} CHECK ({check})")

    _function("public.guard_task_management_audit()", (
        ("'TaskDraftEdited','TaskScreened','TaskReleased'", "'TaskDraftEdited','TaskScreened','TaskReleased','TaskPublished'"),
        ("when 'TaskScreened' then 'project.task.screen'", "when 'TaskPublished' then 'project.task.publish' "
         "when 'TaskScreened' then 'project.task.screen'"),
        ("new.event_type in ('TaskScreened','TaskReleased')", "new.event_type in ('TaskScreened','TaskReleased','TaskPublished')"),
        ("and ((new.event_type='TaskScreened'", "and ((new.event_type='TaskPublished' and new.from_status='draft' "
         "and new.to_status='ready') or (new.event_type='TaskScreened'"),
    ))
    _function("public.validate_task_batch_transition_custody(uuid)", (
        ("when 'project.task.screen' then 'TaskScreened'", "when 'project.task.publish' then 'TaskPublished' "
         "when 'project.task.screen' then 'TaskScreened'"),
        ("when 'project.task.screen' then 'draft'", "when 'project.task.publish' then 'draft' "
         "when 'project.task.screen' then 'draft'"),
        ("(b.action_id='project.task.screen' or", "(b.action_id in ('project.task.screen','project.task.publish') or"),
        ("when 'project.task.screen' then 'screen'", "when 'project.task.publish' then 'publish' "
         "when 'project.task.screen' then 'screen'"),
    ))


def downgrade() -> None:
    raise RuntimeError("Task publication migration is forward-only")
