"""Bind bulk task drafts to the exact versioned instruction fields."""

from alembic import op

revision = "0096_task_bulk_input"
down_revision = "0095_post_infrastructure_retry"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column("task_import_batch_members", "external_task_id", nullable=True)
    name = op.f("ck_task_import_batches_format")
    op.drop_constraint(op.f("ck_task_import_batches_ck_task_import_batches_format"), "task_import_batches", type_="check")
    op.create_check_constraint(name, "task_import_batches",
        "media_type='application/json' and ((schema_version='workstream.task_import.v1' "
        "and mapping_version='workstream.task_import.draft_mapping.v1') or "
        "(schema_version='workstream.task_import.v2' and metadata_label is null "
        "and mapping_version='workstream.task_import.draft_mapping.v2'))")
    op.execute(_VALIDATE_BATCH)
    op.execute(_VALIDATE_COMMAND)
    op.execute("""
        create or replace function public.trigger_validate_task_import_command() returns trigger
        language plpgsql set search_path=pg_catalog,public,pg_temp as $$
        begin
            perform public.validate_task_import_command_custody(new.id);
            return new;
        end $$
    """)


def downgrade() -> None:
    raise RuntimeError("Bulk task input migration is forward-only")


_VALIDATE_BATCH = """
create or replace function public.validate_task_import_batch_custody(target uuid) returns void
language plpgsql set search_path=pg_catalog,public,pg_temp as $$
declare b public.task_import_batches%rowtype; cmd public.task_import_batch_command_receipts%rowtype;
        members integer; manifest jsonb; rows_valid boolean; binding_digest text;
begin
 select * into b from public.task_import_batches where id=target;
 if not found then return; end if;
 if b.status<>'committed' then raise exception 'task import batch cannot remain pending' using errcode='23514'; end if;
 select * into cmd from public.task_import_batch_command_receipts where id=b.creation_command_receipt_id;
 binding_digest:=public.task_import_binding_digest(b.source_id,b.project_id,b.sha256,b.byte_count,
  b.source_operation_identity,b.put_attempt_id,b.content_id,b.replica_id,b.verification_job_id,
  b.verification_generation,b.verification_receipt_id,b.operation_receipt_id,b.observation_receipt_id);
 if not public.task_import_binding_valid(b.source_id,b.project_id,b.sha256,b.byte_count,
      b.source_operation_identity,b.put_attempt_id,b.content_id,b.replica_id,b.verification_job_id,
      b.verification_generation,b.verification_receipt_id,b.operation_receipt_id,b.observation_receipt_id)
    or cmd.id is null or cmd.batch_id is distinct from b.id or cmd.project_id is distinct from b.project_id
    or cmd.actor_profile_id is distinct from b.actor_profile_id or cmd.identity_link_id is distinct from b.identity_link_id
    or cmd.source_id is distinct from b.source_id or cmd.response::jsonb is distinct from b.response::jsonb
    or not public.task_import_authority_valid(b.authorization_decision_id,'project.task.import',b.id,b.project_id,
      b.source_id,b.actor_profile_id,b.identity_link_id,b.sha256,b.byte_count,b.row_count,b.manifest_digest,
      binding_digest,cmd.idempotency_key,cmd.request_digest) then
  raise exception 'task import batch original custody invalid' using errcode='23514';
 end if;
 select count(*) into members from public.task_import_batch_members m where m.batch_id=b.id;
 if members<>b.row_count or exists(
  select 1 from generate_series(0,b.row_count-1) i where not exists(
   select 1 from public.task_import_batch_members m where m.batch_id=b.id and m.row_index=i)) then
  raise exception 'task import batch membership incomplete' using errcode='23514';
 end if;
 if b.response::jsonb->>'batch_id' is distinct from b.id::text
    or b.response::jsonb->>'project_id' is distinct from b.project_id::text
    or b.response::jsonb->>'source_id' is distinct from b.source_id::text
    or b.response::jsonb->>'sha256' is distinct from b.sha256
    or (b.response::jsonb->>'byte_count')::bigint is distinct from b.byte_count
    or (b.response::jsonb->>'row_count')::integer is distinct from b.row_count
    or b.response::jsonb->>'schema_version' is distinct from b.schema_version
    or b.response::jsonb->>'mapping_version' is distinct from b.mapping_version
    or (b.response::jsonb->>'created_at')::timestamptz is distinct from b.created_at
    or b.response::jsonb->'label' is distinct from coalesce(to_jsonb(b.metadata_label),'null'::jsonb)
    or pg_catalog.jsonb_array_length(b.response::jsonb->'tasks')<>b.row_count then
  raise exception 'task import batch response custody invalid' using errcode='23514';
 end if;
 if exists(select 1 from public.task_import_batch_members m
  join public.workstream_tasks t on t.id=m.task_id and t.project_id=m.project_id
  join public.task_command_receipts r on r.id=m.task_command_receipt_id
  where m.batch_id=b.id and (
   m.project_id is distinct from b.project_id or (b.schema_version='workstream.task_import.v1' and m.external_task_id is null) or m.external_task_id is distinct from t.external_task_id
   or t.source_type<>'json_import' or t.source_ref is distinct from 'task-import-source:'||b.source_id::text
   or t.source_payload_hash is distinct from b.sha256 or t.import_batch_id is distinct from b.id::text
   or t.created_by is distinct from b.actor_profile_id::text
   or r.status<>'committed' or r.action_id<>'project.task.create' or r.task_id is distinct from m.task_id
   or r.actor_profile_id is distinct from b.actor_profile_id or r.idempotency_key is distinct from m.create_idempotency_key
   or r.response is distinct from m.response or m.response::jsonb is distinct from b.response::jsonb->'tasks'->m.row_index
   or m.response::jsonb->>'id' is distinct from m.task_id::text
   or m.response::jsonb->>'project_id' is distinct from b.project_id::text
   or m.response::jsonb->>'external_task_id' is distinct from m.external_task_id
   or m.response::jsonb->>'source_type'<>'json_import'
   or m.response::jsonb->>'source_ref' is distinct from 'task-import-source:'||b.source_id::text
   or m.response::jsonb->>'source_payload_hash' is distinct from b.sha256
   or m.response::jsonb->>'import_batch_id' is distinct from b.id::text
   or m.response::jsonb->>'created_by' is distinct from b.actor_profile_id::text
   or not exists(select 1 from public.audit_events e where e.id=m.authorization_decision_id
     and e.event_domain='authority' and e.event_type='SensitiveAuthorizationAllowed'
     and e.action_id='project.task.create' and e.permission_id='project.task.manage'
     and e.actor_id=b.actor_profile_id::text and e.project_id=b.project_id)
   or not exists(select 1 from public.audit_events e where e.event_type='TaskCreated'
     and e.entity_id=m.task_id and e.event_payload::jsonb#>>'{references,authorization_decision_id}'=m.authorization_decision_id::text)
  )) then raise exception 'task import batch member custody invalid' using errcode='23514'; end if;
 select jsonb_build_object('tasks', jsonb_agg(i.instructions order by m.row_index)),
        bool_and(m.row_digest = public.external_checker_registry_digest(i.instructions))
 into manifest, rows_valid
 from public.task_import_batch_members m
 cross join lateral (
   select jsonb_build_object(
     'external_task_id',m.response->'external_task_id','title',m.response->'title',
     'description',m.response->'description','task_type',m.response->'task_type',
     'difficulty',m.response->'difficulty','skill_tags',m.response->'skill_tags',
     'estimated_time_minutes',m.response->'estimated_time_minutes',
     'acceptance_criteria',m.response->'acceptance_criteria','rejection_criteria',m.response->'rejection_criteria'
   ) || case when b.schema_version='workstream.task_import.v2'
        then jsonb_build_object('deadline_at', m.response->'deadline_at') else '{}'::jsonb end as instructions
 ) i where m.batch_id=b.id;
 if b.schema_version='workstream.task_import.v1' then
   manifest := manifest || jsonb_build_object('schema_version',b.schema_version,'metadata',jsonb_build_object('label',b.metadata_label));
 end if;
 if rows_valid is distinct from true or public.external_checker_registry_digest(manifest) is distinct from b.manifest_digest then
   raise exception 'task import batch manifest custody invalid' using errcode='23514';
 end if;
end
$$
"""


_VALIDATE_COMMAND = """
create or replace function public.validate_task_import_command_custody(target uuid) returns void
language plpgsql set search_path=pg_catalog,public,pg_temp as $$
declare c public.task_import_batch_command_receipts%rowtype; b public.task_import_batches%rowtype; binding_digest text;
begin
 select * into c from public.task_import_batch_command_receipts where id=target;
 if not found then raise exception 'task import command missing' using errcode='23514'; end if;
 if c.status='pending' then
    if c.batch_id is not null or c.put_attempt_id is not null or c.content_id is not null
       or c.replica_id is not null or c.verification_job_id is not null or c.verification_generation is not null
       or c.verification_receipt_id is not null or c.operation_receipt_id is not null or c.observation_receipt_id is not null
       or not exists (select 1 from public.artifact_task_import_sources s where s.id=c.source_id
          and s.project_id=c.project_id and s.actor_profile_id=c.actor_profile_id
          and s.identity_link_id=c.identity_link_id and s.operation_identity=c.source_operation_identity
          and s.sha256=c.sha256 and s.byte_count=c.byte_count and s.media_type=c.media_type) then
       raise exception 'task import reservation lacks exact authorized source' using errcode='23514';
    end if;
    return;
 end if;
 select * into b from public.task_import_batches where id=c.batch_id;
 binding_digest:=public.task_import_binding_digest(c.source_id,c.project_id,c.sha256,c.byte_count,
  c.source_operation_identity,c.put_attempt_id,c.content_id,c.replica_id,c.verification_job_id,
  c.verification_generation,c.verification_receipt_id,c.operation_receipt_id,c.observation_receipt_id);
 if b.id is null or c.response::jsonb is distinct from b.response::jsonb
    or c.sha256 is distinct from b.sha256 or c.byte_count is distinct from b.byte_count
    or not public.task_import_binding_valid(c.source_id,c.project_id,c.sha256,c.byte_count,
      c.source_operation_identity,c.put_attempt_id,c.content_id,c.replica_id,c.verification_job_id,
      c.verification_generation,c.verification_receipt_id,c.operation_receipt_id,c.observation_receipt_id)
    or not public.task_import_authority_valid(c.authorization_decision_id,'project.task.import',b.id,c.project_id,
      c.source_id,c.actor_profile_id,c.identity_link_id,c.sha256,c.byte_count,b.row_count,b.manifest_digest,
      binding_digest,c.idempotency_key,c.request_digest) then
  raise exception 'task import command custody invalid' using errcode='23514';
 end if;
end
$$
"""
