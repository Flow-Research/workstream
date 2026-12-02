"""Unlock human-review resubmission intake, released-assignment re-claim, and deadline expiry."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0007_human_rev_intake_expiry"
down_revision = "0006_human_revision_responses"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Extend SQL intake/dispatch/evaluation guards and add human-review revision expiry."""
    # Allow periodic sweep expirations on source_kind='human_review' without a per-manifest timer event.
    op.alter_column(
        "task_revision_expirations",
        "delivery_event_id",
        existing_type=sa.Uuid(),
        nullable=True,
    )
    op.execute(
        """
        ALTER TABLE public.task_revision_expirations
            ADD CONSTRAINT ck_task_revision_expirations_delivery_source
            CHECK (
                (source_kind = 'checker_routing' AND delivery_event_id IS NOT NULL)
                OR (source_kind = 'human_review' AND delivery_event_id IS NULL)
            )
        """
    )

    # 1. Human-review revision expiration triggers (mirroring 0006 exhaustion triggers).
    for stmt in (
        """
        CREATE FUNCTION public.guard_human_revision_expiration() RETURNS trigger
            LANGUAGE plpgsql
            SET search_path TO 'pg_catalog', 'public', 'pg_temp'
            AS $$
        DECLARE
            r public.reviews%ROWTYPE;
            s public.submissions%ROWTYPE;
            p public.task_revision_preparations%ROWTYPE;
            t public.workstream_tasks%ROWTYPE;
            a public.task_assignments%ROWTYPE;
        BEGIN
            IF NEW.source_kind IS DISTINCT FROM 'human_review'
               OR NEW.source_review_id IS NULL
               OR NEW.routing_manifest_id IS NOT NULL
               OR NEW.delivery_event_id IS NOT NULL THEN
                RAISE EXCEPTION 'human revision expiration source mismatch' USING ERRCODE = '23514';
            END IF;
            SELECT * INTO r FROM public.reviews WHERE id = NEW.source_review_id;
            SELECT * INTO s FROM public.submissions WHERE id = NEW.source_submission_id;
            SELECT * INTO p FROM public.task_revision_preparations WHERE id = NEW.root_preparation_id;
            SELECT * INTO t FROM public.workstream_tasks WHERE id = NEW.task_id;
            SELECT * INTO a FROM public.task_assignments WHERE id = NEW.assignment_id;
            IF r.id IS NULL OR s.id IS NULL OR p.id IS NULL OR t.id IS NULL OR a.id IS NULL
               OR r.decision IS DISTINCT FROM 'needs_revision'
               OR p.source_kind IS DISTINCT FROM 'human_review'
               OR p.source_review_id IS DISTINCT FROM r.id
               OR p.outcome NOT IN ('kept', 'rebased')
               OR p.blocked_reason IS NOT NULL
               OR p.preparation_sha256 IS DISTINCT FROM NEW.root_preparation_sha256
               OR NEW.head_preparation_id IS DISTINCT FROM NEW.root_preparation_id
               OR NEW.head_preparation_sha256 IS DISTINCT FROM NEW.root_preparation_sha256
               OR NEW.project_id IS DISTINCT FROM r.project_id
               OR NEW.task_id IS DISTINCT FROM r.task_id
               OR NEW.assignment_id IS DISTINCT FROM r.task_assignment_id
               OR NEW.source_submission_id IS DISTINCT FROM r.submission_id
               OR NEW.contributor_id IS DISTINCT FROM s.contributor_id
               OR NEW.deadline_at IS DISTINCT FROM p.deadline_at
               OR NEW.expired_at < NEW.deadline_at
               OR NEW.expired_at > clock_timestamp()
               OR t.status IS DISTINCT FROM 'needs_revision'
               OR t.assigned_to IS DISTINCT FROM NEW.contributor_id
               OR a.task_id IS DISTINCT FROM NEW.task_id
               OR a.contributor_id IS DISTINCT FROM NEW.contributor_id
               OR a.status IS DISTINCT FROM 'active'
               OR a.released_at IS NOT NULL
               OR EXISTS (
                   SELECT 1 FROM public.submissions later
                   WHERE later.task_id = s.task_id AND later.version > s.version
               )
               OR NEW.creation_xid IS DISTINCT FROM pg_current_xact_id()::text THEN
                RAISE EXCEPTION 'human revision expiration lineage mismatch' USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END $$
        """,
        """
        CREATE FUNCTION public.guard_human_revision_expiration_closure() RETURNS trigger
            LANGUAGE plpgsql
            SET search_path TO 'pg_catalog', 'public', 'pg_temp'
            AS $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1
                FROM public.workstream_tasks t
                JOIN public.task_assignments a ON a.id = NEW.assignment_id AND a.task_id = t.id
                JOIN public.submissions s ON s.id = NEW.source_submission_id AND s.task_assignment_id = a.id
                WHERE t.id = NEW.task_id
                  AND t.status = 'ready'
                  AND t.assigned_to IS NULL
                  AND a.status = 'revision_expired'
                  AND a.released_at = NEW.expired_at
                  AND s.attempt_status = 'rejected'
                  AND s.status_reason = 'revision_deadline_expired'
            ) THEN
                RAISE EXCEPTION 'human revision expiration closure state mismatch' USING ERRCODE = '23514';
            END IF;
            RETURN NULL;
        END $$
        """,
        "DROP TRIGGER revision_expiration_guard ON public.task_revision_expirations",
        "CREATE TRIGGER revision_expiration_guard BEFORE UPDATE OR DELETE ON public.task_revision_expirations FOR EACH ROW EXECUTE FUNCTION public.guard_task_revision_expiration()",
        "CREATE TRIGGER revision_expiration_insert_checker BEFORE INSERT ON public.task_revision_expirations FOR EACH ROW WHEN (NEW.source_kind = 'checker_routing') EXECUTE FUNCTION public.guard_task_revision_expiration()",
        "CREATE TRIGGER revision_expiration_insert_human BEFORE INSERT ON public.task_revision_expirations FOR EACH ROW WHEN (NEW.source_kind = 'human_review') EXECUTE FUNCTION public.guard_human_revision_expiration()",
        "DROP TRIGGER revision_expiration_closure ON public.task_revision_expirations",
        "CREATE CONSTRAINT TRIGGER revision_expiration_closure AFTER INSERT ON public.task_revision_expirations DEFERRABLE INITIALLY DEFERRED FOR EACH ROW WHEN (NEW.source_kind = 'checker_routing') EXECUTE FUNCTION public.guard_task_revision_expiration_closure()",
        "CREATE CONSTRAINT TRIGGER revision_expiration_closure_human AFTER INSERT ON public.task_revision_expirations DEFERRABLE INITIALLY DEFERRED FOR EACH ROW WHEN (NEW.source_kind = 'human_review') EXECUTE FUNCTION public.guard_human_revision_expiration_closure()",
    ):
        op.execute(stmt)

    # 2. Unlock next-contributor submission after human reject, cap exhaustion, or deadline expiry.
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.task_revision_released_assignment_current(
            prior_assignment uuid,
            latest_submission uuid
        ) RETURNS boolean
            LANGUAGE sql STABLE
            SET search_path TO 'pg_catalog', 'public', 'pg_temp'
            AS $$
         SELECT public.task_revision_expired_assignment_current(prior_assignment,latest_submission)
         OR EXISTS(SELECT 1 FROM public.task_revision_exhaustions e
           JOIN public.task_assignments a ON a.id=e.assignment_id
           JOIN public.submissions s ON s.id=e.source_submission_id
           JOIN public.task_post_submit_routing_manifests m ON m.id=e.routing_manifest_id
           WHERE e.source_kind='checker_routing'
            AND e.assignment_id=prior_assignment AND e.source_submission_id=latest_submission
            AND a.status='revision_exhausted' AND a.released_at=e.exhausted_at
            AND a.task_id=e.task_id AND a.contributor_id=e.contributor_id
            AND s.task_id=e.task_id AND s.task_assignment_id=a.id AND s.contributor_id=e.contributor_id
            AND m.task_id=e.task_id AND m.assignment_id=a.id AND m.submission_id=s.id
            AND public.task_revision_exhaustion_complete(e.id)
            AND public.task_routing_context_valid(m)
            AND NOT EXISTS(SELECT 1 FROM public.submissions newer WHERE newer.task_id=s.task_id
              AND newer.version>s.version))
         OR EXISTS(SELECT 1 FROM public.task_revision_exhaustions e
           JOIN public.task_assignments a ON a.id=e.assignment_id
           JOIN public.submissions s ON s.id=e.source_submission_id
           JOIN public.reviews r ON r.id=e.source_review_id
           WHERE e.source_kind='human_review'
            AND e.assignment_id=prior_assignment AND e.source_submission_id=latest_submission
            AND a.status='revision_exhausted' AND a.released_at=e.exhausted_at
            AND a.task_id=e.task_id AND a.contributor_id=e.contributor_id
            AND s.task_id=e.task_id AND s.task_assignment_id=a.id AND s.contributor_id=e.contributor_id
            AND r.task_assignment_id=a.id AND r.submission_id=s.id AND r.decision='needs_revision'
            AND NOT EXISTS(SELECT 1 FROM public.submissions newer WHERE newer.task_id=s.task_id
              AND newer.version>s.version))
         OR EXISTS(SELECT 1 FROM public.task_revision_expirations e
           JOIN public.task_assignments a ON a.id=e.assignment_id
           JOIN public.submissions s ON s.id=e.source_submission_id
           JOIN public.reviews r ON r.id=e.source_review_id
           WHERE e.source_kind='human_review'
            AND e.assignment_id=prior_assignment AND e.source_submission_id=latest_submission
            AND a.status='revision_expired' AND a.released_at=e.expired_at
            AND a.task_id=e.task_id AND a.contributor_id=e.contributor_id
            AND s.task_id=e.task_id AND s.task_assignment_id=a.id AND s.contributor_id=e.contributor_id
            AND r.task_assignment_id=a.id AND r.submission_id=s.id AND r.decision='needs_revision'
            AND NOT EXISTS(SELECT 1 FROM public.submissions newer WHERE newer.task_id=s.task_id
              AND newer.version>s.version))
         OR EXISTS(SELECT 1 FROM public.task_assignments a
           JOIN public.submissions s ON s.task_assignment_id=a.id
           JOIN public.reviews r ON r.task_assignment_id=a.id AND r.submission_id=s.id
           WHERE a.id=prior_assignment AND s.id=latest_submission
            AND a.status='review_rejected' AND a.released_at IS NOT NULL
            AND r.decision='reject' AND r.completed_at=a.released_at
            AND NOT EXISTS(SELECT 1 FROM public.submissions newer WHERE newer.task_id=s.task_id
              AND newer.version>s.version))
        $$;
        """
    )

    # 3. Allow selected PRE reservation for human_review-rooted needs_revision resubmissions.
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.guard_selected_pre_submit_run_insert() RETURNS trigger
            LANGUAGE plpgsql
            SET search_path TO 'pg_catalog', 'public', 'pg_temp'
            AS $$
        declare lineage jsonb; predecessor_id uuid; predecessor_version integer;
                remediation_id uuid;
        begin
         lineage := new.request_json->'admission_lineage';
         if new.status is distinct from 'queued'
            or new.id is distinct from (new.request_json->>'attempt_id')::uuid
            or new.actor_profile_id is distinct from (new.request_json->>'actor_profile_id')::uuid
            or new.identity_link_id is distinct from (new.request_json->>'identity_link_id')::uuid
            or new.project_id is distinct from (new.request_json->>'project_id')::uuid
            or new.task_id is distinct from (new.request_json->>'task_id')::uuid
            or new.assignment_id is distinct from (new.request_json->>'assignment_id')::uuid
            or new.idempotency_key is distinct from (new.request_json->>'idempotency_key')::uuid
            or new.prepared_generation_id is not null
            or new.source_operation_id is null
            or new.policy_sha256 is distinct from new.request_json->'policy'->>'policy_sha256'
            or new.default_behavior_sha256 is distinct from
               new.request_json->'policy'->'workstream_default'->>'behavior_sha256'
            or new.default_input_sha256 is not null
            or new.archive_sha256 is distinct from new.request_json->'source'->>'raw_sha256'
            or new.archive_byte_count is distinct from
               (new.request_json->'source'->>'raw_byte_count')::bigint
            or new.semantic_manifest_sha256 is not null
            or new.execution_budget_ms is distinct from
               (new.request_json->'runtime_profile'->>'aggregate_deadline_ms')::integer
            or new.request_json->>'schema_version' is distinct from
               'workstream.selected_pre_submit_reservation.v2'
            or jsonb_typeof(lineage) is distinct from 'object'
            or not new.request_json ?& ARRAY['schema_version','actor_profile_id','identity_link_id',
               'project_id','task_id','assignment_id','attempt_id','idempotency_key','foreground_lease_id',
               'source','source_sha256','metadata_sha256','locked_context_sha256',
               'foreground_lease_generation','pre_deadline_at','policy','default_context',
               'runtime_profile','admission_lineage']
            or new.request_json-ARRAY['schema_version','actor_profile_id','identity_link_id',
               'project_id','task_id','assignment_id','attempt_id','idempotency_key','foreground_lease_id',
               'source','source_sha256','metadata_sha256','locked_context_sha256',
               'foreground_lease_generation','pre_deadline_at','policy','default_context',
               'runtime_profile','admission_lineage'] <> '{}'::jsonb
            or new.request_digest is distinct from public.external_checker_registry_digest(new.request_json)
         then raise exception 'selected PRE reservation lineage mismatch' using errcode='23514'; end if;

         predecessor_id := nullif(lineage->>'predecessor_submission_id','')::uuid;
         predecessor_version := (lineage->>'predecessor_submission_version')::integer;
         remediation_id := nullif(lineage->>'checker_remediation_manifest_id','')::uuid;

         perform 1 from public.workstream_tasks t
         join public.project_guides g
           on g.project_id=t.project_id and g.version=t.locked_guide_version
         where t.id=new.task_id and t.project_id=new.project_id
           and t.assigned_to=new.actor_profile_id
           and t.status=case when predecessor_id is null then 'in_progress' else 'needs_revision' end
           and g.id=(lineage->>'guide_id')::uuid
           and t.locked_guide_version=lineage->>'guide_version'
           and t.locked_guide_source_snapshot_id=(lineage->>'source_snapshot_id')::uuid
           and t.locked_guide_source_snapshot_hash=lineage->>'source_snapshot_sha256'
           and t.locked_effective_project_submission_artifact_policy_id=
               (lineage->>'effective_policy_id')::uuid
           and t.locked_effective_project_submission_artifact_policy_hash=
               lineage->>'effective_policy_sha256'
           and t.locked_pre_submit_checker_policy_id=(lineage->>'pre_submit_policy_id')::uuid
           and t.locked_pre_submit_checker_bundle_hash=lineage->>'pre_submit_policy_sha256'
         for update of t;
         if not found then
          raise exception 'selected PRE reservation lineage mismatch' using errcode='23514';
         end if;

         perform 1 from public.task_assignments a
         where a.id=new.assignment_id and a.task_id=new.task_id
           and a.project_id=new.project_id and a.contributor_id=new.actor_profile_id
           and a.status='active' and a.released_at is null
           and (predecessor_id is null or a.accepted_at is not null)
         for update;
         if not found then
          raise exception 'selected PRE reservation lineage mismatch' using errcode='23514';
         end if;

         if predecessor_id is null then
          if predecessor_version is not null or remediation_id is not null
             or exists(select 1 from public.submissions s
               where s.task_assignment_id=new.assignment_id)
             or (exists(select 1 from public.submissions s where s.task_id=new.task_id)
               and not exists(select 1 from public.submissions prior
                 where prior.task_id=new.task_id
                   and prior.task_assignment_id<>new.assignment_id
                   and not exists(select 1 from public.submissions later
                     where later.task_id=prior.task_id and later.version>prior.version)
                   and public.task_revision_released_assignment_current(
                     prior.task_assignment_id,prior.id)))
          then raise exception 'selected PRE reservation lineage mismatch' using errcode='23514'; end if;
         else
          if predecessor_version is null or remediation_id is null then
           raise exception 'selected PRE reservation lineage mismatch' using errcode='23514';
          end if;
          perform 1 from public.submissions s
           where s.id=predecessor_id and s.task_id=new.task_id
             and s.contributor_id=new.actor_profile_id and s.task_assignment_id=new.assignment_id
             and s.version=predecessor_version
             and not exists(select 1 from public.submissions successor
               where successor.task_id=s.task_id and successor.version>s.version)
           for update;
          if not found then
           raise exception 'selected PRE reservation routed cause is not current' using errcode='23514';
          end if;

          if not exists(
           select 1 from public.task_post_submit_routing_manifests m
           where m.id=remediation_id and m.project_id=new.project_id and m.task_id=new.task_id
             and m.assignment_id=new.assignment_id and m.contributor_id=new.actor_profile_id
             and m.submission_id=predecessor_id and m.submission_version=predecessor_version
             and (
               m.routing_recommendation='needs_revision'
               or (
                 m.routing_recommendation='allow_review'
                 and m.human_review_required is true
                 and exists(
                   select 1 from public.task_revision_preparations p
                   where p.source_kind='human_review'
                     and p.submission_id=predecessor_id
                     and p.assignment_id=new.assignment_id
                     and p.outcome in ('kept','rebased')
                     and p.blocked_reason is null
                     and not exists(select 1 from public.task_revision_preparations child
                       where child.predecessor_id=p.id)
                 )
               )
             )
          ) then
           raise exception 'selected PRE reservation routed cause is foreign' using errcode='23514';
          end if;

          perform 1 from public.checker_submission_fences f
          join public.task_post_submit_routing_manifests m
            on m.submission_id=f.submission_id and m.checker_run_id=f.current_run_id
          where m.id=remediation_id and f.submission_id=predecessor_id
            and (
              (m.routing_recommendation='needs_revision' and public.task_routing_outcome_complete(m))
              or (m.routing_recommendation='allow_review' and m.human_review_required is true and public.task_routing_context_valid(m))
            )
          for update of f;
          if not found then
           raise exception 'selected PRE reservation routed cause is not current' using errcode='23514';
          end if;
         end if;
         perform public.require_selected_pre_source(new);
         return new;
        end $$;
        """
    )

    # 4. Allow submission_dispatch_valid for human_review-rooted needs_revision resubmissions.
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.submission_dispatch_valid(
            d public.submission_dispatches
        ) RETURNS boolean
            LANGUAGE sql STABLE
            SET search_path TO 'pg_catalog', 'public', 'pg_temp'
            AS $$
         SELECT coalesce(EXISTS (
         SELECT 1 FROM public.submissions s
         JOIN public.workstream_tasks t ON t.id=s.task_id
         JOIN public.task_assignments assignment ON assignment.id=s.task_assignment_id
         JOIN public.submission_bundle_admissions a ON a.id=s.submission_bundle_admission_id
         LEFT JOIN public.task_post_submit_routing_manifests cause ON cause.id=d.checker_remediation_manifest_id
         JOIN public.artifact_bindings b ON b.id=s.artifact_binding_id
         JOIN public.submission_binding_receipts br ON br.admission_id=a.id AND br.binding_id=b.id
         JOIN public.checker_runs r ON r.id=d.evaluation_attempt_id
         JOIN public.outbox_events e ON e.event_id=d.evaluation_event_id
         WHERE s.id=d.submission_id AND s.version=d.submission_version AND s.task_id=d.task_id AND t.project_id=d.project_id
          AND s.task_assignment_id=d.assignment_id AND s.contributor_id=d.contributor_id
          AND assignment.task_id=s.task_id AND assignment.project_id=t.project_id AND assignment.contributor_id=s.contributor_id
          AND a.id=d.admission_id AND a.status='consumed' AND a.consumed_by_submission_id=s.id AND a.consumed_by_submission_version=s.version
          AND a.project_id=d.project_id AND a.task_id=d.task_id AND a.assignment_id=d.assignment_id AND a.actor_profile_id=d.contributor_id
          AND a.predecessor_submission_id IS NOT DISTINCT FROM s.supersedes_submission_id
          AND br.decision_id=d.binding_decision_id AND s.artifact_content_id=d.artifact_content_id
          AND b.id=d.artifact_binding_id AND b.project_id=d.project_id AND b.content_id=d.artifact_content_id
          AND b.resource_type='submission' AND b.resource_id=s.id::text AND b.logical_role='submission_bundle_original' AND b.scope_version=1
          AND a.selected_pre_submit_run_id IS NOT NULL
          AND d.checker_remediation_manifest_id IS NOT DISTINCT FROM a.checker_remediation_manifest_id
          AND (d.checker_remediation_manifest_id IS NULL OR (
            cause.project_id=d.project_id AND cause.task_id=d.task_id
            AND cause.assignment_id=d.assignment_id AND cause.contributor_id=d.contributor_id
            AND cause.submission_id=s.supersedes_submission_id
            AND cause.submission_version=a.predecessor_submission_version
            AND (
              cause.routing_recommendation='needs_revision'
              OR (
                cause.routing_recommendation='allow_review'
                AND cause.human_review_required IS TRUE
                AND EXISTS (
                  SELECT 1 FROM public.task_revision_preparations hp
                  WHERE hp.id=a.revision_preparation_id
                    AND hp.source_kind='human_review'
                    AND hp.submission_id=s.supersedes_submission_id
                    AND hp.assignment_id=d.assignment_id
                    AND hp.outcome IN ('kept','rebased')
                    AND hp.blocked_reason IS NULL
                )
              )
            )
            AND public.task_routing_context_valid(cause)
            AND EXISTS (SELECT 1 FROM public.audit_events routed WHERE routed.id=cause.audit_event_id
              AND routed.entity_type='task' AND routed.entity_id=d.task_id
              AND routed.event_type='TaskPostSubmitRouted'
              AND routed.from_status='evaluation_pending'
              AND routed.to_status=CASE WHEN cause.routing_recommendation='allow_review' AND cause.human_review_required IS TRUE THEN 'review_pending' ELSE 'needs_revision' END
              AND routed.actor_id=cause.router_actor_id::text AND routed.auth_source='local_lifecycle'
              AND routed.event_payload::jsonb=pg_catalog.jsonb_build_object('references',pg_catalog.jsonb_build_object(
                'project_id',cause.project_id::text,'task_id',cause.task_id::text,
                'submission_id',cause.submission_id::text,'assignment_id',cause.assignment_id::text,
                'authorization_decision_id',cause.authorization_decision_id::text,
                'routing_manifest_id',cause.id::text)))
            AND EXISTS (SELECT 1 FROM public.outbox_events notice WHERE notice.event_id=cause.outcome_event_id
              AND notice.event_type='TaskPostSubmitRouted' AND notice.event_version=1
              AND notice.aggregate_type='task' AND notice.aggregate_id=d.task_id
              AND notice.project_id=d.project_id AND notice.causation_event_id=cause.completion_event_id
              AND notice.correlation_id=cause.authority_context#>>'{request,route_operation_id}'
              AND notice.idempotency_key='task-routed:' || cause.id::text
              AND notice.payload::jsonb=pg_catalog.jsonb_build_object(
                'routing_manifest_id',cause.id::text,'task_id',cause.task_id::text,
                'submission_id',cause.submission_id::text,
                'authorization_decision_id',cause.authorization_decision_id::text,
                'human_review_required',cause.human_review_required,
                'final_acceptance_id',cause.final_acceptance_id::text))
          ))
          AND d.creation_kind=CASE WHEN s.supersedes_submission_id IS NULL THEN 'initial' ELSE 'checker_remediation' END
          AND d.creation_status=CASE WHEN s.supersedes_submission_id IS NULL THEN 'in_progress' ELSE 'needs_revision' END
          AND d.request_digest='sha256:' || pg_catalog.encode(pg_catalog.sha256(pg_catalog.convert_to(
            public.project_guide_projection_canonical_json(pg_catalog.jsonb_build_object(
              'domain','workstream.submission.creation','request',pg_catalog.jsonb_build_object(
               'admission_id',a.id,'task_id',s.task_id,'assignment_id',s.task_assignment_id,'contributor_id',s.contributor_id,
               'predecessor_submission_id',s.supersedes_submission_id) || CASE WHEN s.summary IS NULL
               THEN pg_catalog.jsonb_build_object('feedback',s.feedback)
               ELSE pg_catalog.jsonb_build_object('summary',s.summary,'contributor_attestation',s.worker_attestation) END)), 'UTF8')), 'hex')
          AND (CASE WHEN a.source_operation_id IS NULL THEN public.submission_authority_receipt_valid(d.creation_decision_id,public.submission_creation_resource(s.id),true) ELSE EXISTS (SELECT 1 FROM public.submission_intake_operations o WHERE o.id=a.source_operation_id AND o.state='finalized' AND o.finalized_submission_id=s.id AND o.finalized_admission_id=a.id AND o.acceptance_decision_id=d.creation_decision_id) END)
          AND public.submission_authority_receipt_valid(d.binding_decision_id,public.submission_binding_resource(a.id),false)
          AND r.project_id=d.project_id AND r.task_id=d.task_id AND r.submission_id=s.id AND r.submission_version=s.version
          AND r.phase='post_submission' AND r.evaluation_generation=1 AND r.evaluation_request_id=d.evaluation_request_id
          AND r.request_digest=d.evaluation_request_digest AND r.result_id=d.evaluation_result_id
          AND (r.request_json::jsonb->>'assignment_id')=d.assignment_id::text
          AND (r.request_json::jsonb->>'content_id')=d.artifact_content_id::text
          AND (r.request_json::jsonb->>'binding_id')=d.artifact_binding_id::text
          AND (r.request_json::jsonb->>'content_sha256')=a.archive_sha256
          AND (r.request_json::jsonb->'byte_count')=pg_catalog.to_jsonb(a.archive_byte_count)
          AND r.request_json::jsonb->>'schema_version' IS NOT DISTINCT FROM
            'workstream.selected_post_submit_request.v1'
            AND r.selected_post_submit_policy_sha256=s.selected_post_submit_policy_sha256
            AND r.selected_post_submit_policy_body::jsonb=s.selected_post_submit_policy_body::jsonb
            AND r.request_json::jsonb->'policy'=s.selected_post_submit_policy_body::jsonb
          AND e.event_type='PostSubmissionEvaluationRequested' AND e.event_version=1 AND e.producer='workstream'
          AND e.aggregate_type='submission' AND e.aggregate_id=s.id AND e.project_id=d.project_id
          AND e.correlation_id=d.evaluation_request_id::text AND e.causation_event_id IS NULL
          AND e.idempotency_key='submission-evaluation:' || s.id::text
          AND e.payload::jsonb=pg_catalog.jsonb_build_object(
           'project_id',d.project_id,'task_id',d.task_id,'submission_id',s.id,'submission_version',s.version,
           'request_id',d.evaluation_request_id,'request_digest',d.evaluation_request_digest,'evaluation_generation',1,
           'attempt_id',d.evaluation_attempt_id,'result_id',d.evaluation_result_id,
           'creation_decision_id',d.creation_decision_id,'binding_decision_id',d.binding_decision_id)
         ),false)
        $$;
        """
    )

    # 5. Allow checker_input_context_valid for human_review-rooted needs_revision resubmissions.
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.checker_input_context_valid(
            r public.checker_runs
        ) RETURNS boolean
            LANGUAGE plpgsql STABLE
            SET search_path TO 'pg_catalog', 'public', 'pg_temp'
            AS $$
        DECLARE
          entry jsonb;
          configuration jsonb;
          roles jsonb;
          selected boolean := false;
          wants_feedback boolean := false;
          wants_archive boolean := false;
          custody jsonb := r.input_context_custody;
          context jsonb;
          source jsonb;
          evaluation jsonb;
          predecessor jsonb;
          feedback jsonb;
          prior_custody jsonb;
          current_submission public.submissions%ROWTYPE;
          prior_submission public.submissions%ROWTYPE;
          current_admission public.submission_bundle_admissions%ROWTYPE;
          prior_admission public.submission_bundle_admissions%ROWTYPE;
          dispatch public.submission_dispatches%ROWTYPE;
          preparation public.task_revision_preparations%ROWTYPE;
          manifest public.task_post_submit_routing_manifests%ROWTYPE;
          prior_run public.checker_runs%ROWTYPE;
          expected_evaluation jsonb;
          expected_source jsonb;
          expected_predecessor jsonb;
          expected_feedback_source jsonb;
          expected_feedback_members jsonb;
        BEGIN
          IF pg_catalog.jsonb_typeof(r.request_json::jsonb#>'{policy,entries}') IS DISTINCT FROM 'array'
          THEN RETURN false; END IF;
          FOR entry IN SELECT value FROM pg_catalog.jsonb_array_elements(
            r.request_json::jsonb#>'{policy,entries}')
          LOOP
            configuration := entry->'configuration';
            IF pg_catalog.jsonb_typeof(configuration) IS DISTINCT FROM 'object' THEN
              RETURN false;
            END IF;
            IF configuration ? 'workstream_evaluation_context_version'
               OR configuration ? 'workstream_evaluation_context_roles' THEN
              IF NOT (configuration ? 'workstream_evaluation_context_version')
                 OR NOT (configuration ? 'workstream_evaluation_context_roles')
                 OR configuration->>'workstream_evaluation_context_version' IS DISTINCT FROM 'v1'
              THEN RETURN false; END IF;
              roles := configuration->'workstream_evaluation_context_roles';
              IF roles IS DISTINCT FROM '[]'::jsonb
                 AND roles IS DISTINCT FROM '["predecessor_findings"]'::jsonb
                 AND roles IS DISTINCT FROM '["predecessor_submission_archive"]'::jsonb
                 AND roles IS DISTINCT FROM
                   '["predecessor_findings","predecessor_submission_archive"]'::jsonb
              THEN RETURN false; END IF;
              selected := true;
              wants_feedback := wants_feedback OR roles @> '["predecessor_findings"]'::jsonb;
              wants_archive := wants_archive OR roles @> '["predecessor_submission_archive"]'::jsonb;
            END IF;
          END LOOP;

          IF (custody IS NOT NULL) IS DISTINCT FROM
             (selected AND r.material_custody IS NOT NULL) THEN
            RETURN false;
          END IF;
          IF custody IS NULL THEN RETURN true; END IF;
          IF custody - ARRAY['evaluation_context','predecessor'] <> '{}'::jsonb
             OR pg_catalog.jsonb_typeof(custody->'evaluation_context') IS DISTINCT FROM 'object'
             OR NOT custody ? 'predecessor' THEN
            RETURN false;
          END IF;
          context := custody->'evaluation_context';
          prior_custody := custody->'predecessor';
          IF context - ARRAY['schema_version','kind','source','predecessor','feedback'] <> '{}'::jsonb
             OR context->>'schema_version' IS DISTINCT FROM
                'workstream.post_submit_evaluation_context.v1'
             OR NOT context ?& ARRAY['source','predecessor','feedback'] THEN
            RETURN false;
          END IF;

          SELECT * INTO current_submission FROM public.submissions s
           WHERE s.id=r.submission_id AND s.task_id=r.task_id AND s.version=r.submission_version
             AND s.task_assignment_id=(r.request_json::jsonb->>'assignment_id')::uuid;
          SELECT * INTO current_admission FROM public.submission_bundle_admissions a
           WHERE a.id=(r.material_custody::jsonb->>'admission_id')::uuid
             AND a.status='consumed' AND a.consumed_by_submission_id=r.submission_id
             AND a.consumed_by_submission_version=r.submission_version
             AND a.project_id=r.project_id AND a.task_id=r.task_id
             AND a.assignment_id=current_submission.task_assignment_id;
          SELECT * INTO dispatch FROM public.submission_dispatches d
           WHERE d.submission_id=r.submission_id AND d.submission_version=r.submission_version
             AND d.project_id=r.project_id AND d.task_id=r.task_id
             AND d.assignment_id=current_submission.task_assignment_id
             AND d.admission_id=current_admission.id;
          IF current_submission.id IS NULL OR current_admission.id IS NULL OR dispatch.submission_id IS NULL
          THEN RETURN false; END IF;

          IF context->>'kind'='initial' THEN
            RETURN context=jsonb_build_object(
              'schema_version','workstream.post_submit_evaluation_context.v1',
              'kind','initial','source',NULL,'predecessor',NULL,'feedback',NULL)
              AND prior_custody='null'::jsonb
              AND dispatch.creation_kind='initial' AND dispatch.creation_status='in_progress'
              AND dispatch.checker_remediation_manifest_id IS NULL
              AND current_submission.supersedes_submission_id IS NULL
              AND current_admission.revision_preparation_id IS NULL
              AND current_admission.revision_preparation_sha256 IS NULL;
          END IF;
          IF context->>'kind' IS DISTINCT FROM 'checker_remediation' THEN RETURN false; END IF;
          source := context->'source';
          evaluation := source->'evaluation';
          predecessor := context->'predecessor';
          feedback := context->'feedback';
          IF pg_catalog.jsonb_typeof(source) IS DISTINCT FROM 'object'
             OR source - ARRAY['preparation_id','preparation_sha256','routing_manifest_id',
                               'revision_round','evaluation'] <> '{}'::jsonb
             OR pg_catalog.jsonb_typeof(evaluation) IS DISTINCT FROM 'object'
             OR pg_catalog.jsonb_typeof(predecessor) IS DISTINCT FROM 'object'
             OR (feedback IS NOT NULL AND feedback<>'null'::jsonb AND
                 pg_catalog.jsonb_typeof(feedback) IS DISTINCT FROM 'object')
          THEN RETURN false; END IF;

          SELECT * INTO prior_submission FROM public.submissions s
           WHERE s.id=current_submission.supersedes_submission_id AND s.task_id=r.task_id
             AND s.task_assignment_id=current_submission.task_assignment_id
             AND s.contributor_id=current_submission.contributor_id
             AND s.version=r.submission_version-1;
          SELECT * INTO preparation FROM public.task_revision_preparations p
           WHERE p.id=(source->>'preparation_id')::uuid
             AND p.preparation_sha256=source->>'preparation_sha256'
             AND p.project_id=r.project_id AND p.task_id=r.task_id
             AND p.assignment_id=current_submission.task_assignment_id
             AND p.contributor_id=current_submission.contributor_id
             AND p.submission_id=prior_submission.id
             AND p.source_submission_version=prior_submission.version
             AND (
               (p.source_kind='checker_routing' AND p.routing_manifest_id=(source->>'routing_manifest_id')::uuid)
               OR (p.source_kind='human_review' AND p.routing_manifest_id IS NULL)
             )
             AND p.next_revision_round=(source->>'revision_round')::integer
             AND p.next_revision_round<=p.max_revision_rounds
             AND p.outcome IN ('kept','rebased') AND p.blocked_reason IS NULL;
          SELECT * INTO manifest FROM public.task_post_submit_routing_manifests m
           WHERE m.id=(source->>'routing_manifest_id')::uuid AND m.project_id=r.project_id
             AND m.task_id=r.task_id AND m.assignment_id=current_submission.task_assignment_id
             AND m.contributor_id=current_submission.contributor_id
             AND m.submission_id=prior_submission.id
             AND m.submission_version=prior_submission.version
             AND (
               (preparation.source_kind='checker_routing' AND m.routing_recommendation='needs_revision')
               OR (preparation.source_kind='human_review' AND m.routing_recommendation='allow_review' AND m.human_review_required IS TRUE)
             );
          SELECT * INTO prior_admission FROM public.submission_bundle_admissions a
           WHERE a.id=prior_submission.submission_bundle_admission_id
             AND a.status='consumed'
             AND a.consumed_by_submission_id=prior_submission.id
             AND a.consumed_by_submission_version=prior_submission.version
             AND a.project_id=r.project_id AND a.task_id=r.task_id
             AND a.assignment_id=current_submission.task_assignment_id;
          IF prior_submission.id IS NULL OR prior_admission.id IS NULL
             OR preparation.id IS NULL OR manifest.id IS NULL
             OR dispatch.creation_kind<>'checker_remediation'
             OR dispatch.creation_status<>'needs_revision'
             OR dispatch.checker_remediation_manifest_id IS DISTINCT FROM manifest.id
             OR current_admission.revision_preparation_id IS DISTINCT FROM preparation.id
             OR current_admission.revision_preparation_sha256 IS DISTINCT FROM preparation.preparation_sha256
          THEN RETURN false; END IF;

          expected_evaluation := jsonb_build_object(
            'project_id',manifest.project_id,'task_id',manifest.task_id,
            'submission_id',manifest.submission_id,'submission_version',manifest.submission_version,
            'checker_run_id',manifest.checker_run_id,
            'evaluation_request_id',manifest.evaluation_request_id,
            'evaluation_request_digest',manifest.request_digest,
            'evaluation_generation',manifest.evaluation_generation,
            'result_id',manifest.result_id,'result_digest',manifest.result_digest,
            'completion_event_id',manifest.completion_event_id,
            'routing_recommendation',manifest.routing_recommendation);
          expected_source := jsonb_build_object(
            'preparation_id',preparation.id,'preparation_sha256',preparation.preparation_sha256,
            'routing_manifest_id',manifest.id,'revision_round',preparation.next_revision_round,
            'evaluation',expected_evaluation);
          IF source IS DISTINCT FROM expected_source THEN RETURN false; END IF;

          SELECT * INTO prior_run FROM public.checker_runs cr
           WHERE cr.id=manifest.checker_run_id AND cr.project_id=manifest.project_id
             AND cr.task_id=manifest.task_id AND cr.submission_id=manifest.submission_id
             AND cr.submission_version=manifest.submission_version
             AND cr.evaluation_request_id=manifest.evaluation_request_id
             AND cr.request_digest=manifest.request_digest
             AND cr.evaluation_generation=manifest.evaluation_generation
             AND cr.result_id=manifest.result_id AND cr.result_digest=manifest.result_digest
             AND cr.completion_event_id=manifest.completion_event_id
             AND cr.status='completed' AND cr.routing_recommendation=manifest.routing_recommendation;
          IF prior_run.id IS NULL OR prior_run.request_json::jsonb->>'assignment_id'
             IS DISTINCT FROM current_submission.task_assignment_id::text THEN
            RETURN false;
          END IF;

          expected_predecessor := jsonb_build_object(
            'submission_id',prior_submission.id,'submission_version',prior_submission.version,
            'content_sha256',prior_admission.archive_sha256,
            'byte_count',prior_admission.archive_byte_count,
            'semantic_manifest_sha256',prior_admission.semantic_manifest_sha256);
          IF predecessor IS DISTINCT FROM expected_predecessor THEN RETURN false; END IF;

          IF wants_feedback THEN
            IF pg_catalog.jsonb_typeof(prior_run.request_json::jsonb#>'{policy,entries}')
                 IS DISTINCT FROM 'array'
               OR pg_catalog.jsonb_typeof(prior_run.result_json::jsonb#>'{execution,external_members}')
                 IS DISTINCT FROM 'array'
               OR pg_catalog.jsonb_array_length(prior_run.request_json::jsonb#>'{policy,entries}')
                 IS DISTINCT FROM pg_catalog.jsonb_array_length(
                   prior_run.result_json::jsonb#>'{execution,external_members}')
            THEN RETURN false; END IF;
            SELECT coalesce(pg_catalog.jsonb_agg(pg_catalog.jsonb_build_object(
              'order',(result_member.value->>'order')::integer,
              'requirement_id',result_member.value->>'requirement_id',
              'registry_entry_id',result_member.value->'registry_entry_id',
              'registry_entry_digest',result_member.value->'registry_entry_digest',
              'configuration_sha256',request_member.value->'configuration_sha256',
              'request_digest',result_member.value->'request_digest',
              'result_digest',result_member.value#>'{result,result_digest}',
              'verdict',result_member.value#>'{result,verdict}',
              'findings',result_member.value#>'{result,findings}'
            ) ORDER BY result_member.ordinality),'[]'::jsonb)
            INTO expected_feedback_members
            FROM pg_catalog.jsonb_array_elements(
              prior_run.result_json::jsonb#>'{execution,external_members}') WITH ORDINALITY
              AS result_member(value,ordinality)
            JOIN pg_catalog.jsonb_array_elements(
              prior_run.request_json::jsonb#>'{policy,entries}') WITH ORDINALITY
              AS request_member(value,ordinality)
              ON request_member.ordinality=result_member.ordinality;
            expected_feedback_source := jsonb_build_object(
              'project_id',manifest.project_id,'task_id',manifest.task_id,
              'assignment_id',manifest.assignment_id,'submission_id',manifest.submission_id,
              'submission_version',manifest.submission_version,
              'completion_event_id',manifest.completion_event_id,
              'result',jsonb_build_object(
                'schema_version','post_submit_current_result_reference',
                'attempt_id',manifest.checker_run_id,'request_id',manifest.evaluation_request_id,
                'request_digest',manifest.request_digest,
                'evaluation_generation',manifest.evaluation_generation,
                'result_id',manifest.result_id,'result_digest',manifest.result_digest));
            IF pg_catalog.jsonb_typeof(feedback) IS DISTINCT FROM 'object'
               OR feedback - ARRAY['source','policy_sha256','members'] <> '{}'::jsonb
               OR feedback->'source' IS DISTINCT FROM expected_feedback_source
               OR feedback->>'policy_sha256' IS DISTINCT FROM prior_run.selected_post_submit_policy_sha256
               OR feedback->'members' IS DISTINCT FROM expected_feedback_members
            THEN RETURN false; END IF;
          ELSIF feedback<>'null'::jsonb THEN
            RETURN false;
          END IF;

          IF wants_archive THEN
            IF pg_catalog.jsonb_typeof(prior_custody) IS DISTINCT FROM 'object'
               OR prior_custody - ARRAY[
                 'submission_id','submission_version','content_sha256','byte_count',
                 'semantic_manifest_sha256','admission_id','binding_id','content_id','replica_id',
                 'evidence_id','verification_receipt_id','verification_job_id',
                 'verification_generation','source_operation_id','accepted_source_sha256','acceptance_receipt_sha256','namespace_fingerprint','semantic_manifest_id'] <> '{}'::jsonb
               OR prior_custody->'submission_id' IS DISTINCT FROM predecessor->'submission_id'
               OR prior_custody->'submission_version' IS DISTINCT FROM predecessor->'submission_version'
               OR prior_custody->'content_sha256' IS DISTINCT FROM predecessor->'content_sha256'
               OR prior_custody->'byte_count' IS DISTINCT FROM predecessor->'byte_count'
               OR prior_custody->'semantic_manifest_sha256' IS DISTINCT FROM
                  predecessor->'semantic_manifest_sha256'
               OR public.art_submission_material_matches(
                 r.project_id,r.task_id,prior_submission.id,prior_submission.version,
                 prior_custody - ARRAY['evidence_id','verification_receipt_id','verification_job_id',
                                       'verification_generation','source_operation_id','accepted_source_sha256','acceptance_receipt_sha256','namespace_fingerprint',
                                       'semantic_manifest_id']) IS NOT TRUE
               OR NOT public.post_submission_material_custody_valid(prior_custody)
            THEN RETURN false; END IF;
          ELSIF prior_custody<>'null'::jsonb THEN
            RETURN false;
          END IF;
          RETURN true;
        EXCEPTION WHEN data_exception THEN
          RETURN false;
        END $$;
        """
    )

    # 6. Allow require_submission_acceptance_current for human_review-rooted resubmissions.
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.require_submission_acceptance_current(
            o public.submission_intake_operations
        ) RETURNS void
            LANGUAGE plpgsql
            SET search_path TO 'pg_catalog', 'public', 'pg_temp'
            AS $$
        DECLARE p public.task_revision_preparations%ROWTYPE;
        BEGIN
         IF o.command_metadata ? 'feedback' AND NOT EXISTS (
           SELECT 1 FROM public.workstream_tasks t WHERE t.id=o.task_id
             AND public.submission_intake_task_snapshot(t)=o.locked_task_context
         ) THEN RAISE EXCEPTION 'accepted task context changed' USING ERRCODE='23514'; END IF;
         IF o.eligible_task_status='in_progress' THEN
           IF o.accepted_context->'predecessor_submission_id' IS DISTINCT FROM 'null'::jsonb
              OR o.accepted_context->'predecessor_submission_version' IS DISTINCT FROM 'null'::jsonb
              OR o.accepted_context->'checker_remediation_manifest_id' IS DISTINCT FROM 'null'::jsonb
              OR EXISTS(SELECT 1 FROM public.submissions WHERE task_assignment_id=o.assignment_id) THEN
             RAISE EXCEPTION 'initial acceptance predecessor mismatch' USING ERRCODE='23514';
           END IF;
         ELSE
           SELECT * INTO p FROM public.task_revision_preparations
             WHERE id=(o.command_metadata->>'revision_preparation_id')::uuid;
           IF p.id IS NULL OR p.task_id IS DISTINCT FROM o.task_id OR p.assignment_id IS DISTINCT FROM o.assignment_id
              OR p.contributor_id IS DISTINCT FROM o.actor_profile_id
              OR p.preparation_sha256 IS DISTINCT FROM o.command_metadata->>'revision_preparation_sha256'
              OR p.submission_id::text IS DISTINCT FROM o.accepted_context->>'predecessor_submission_id'
              OR to_jsonb(p.source_submission_version) IS DISTINCT FROM o.accepted_context->'predecessor_submission_version'
              OR p.project_id IS DISTINCT FROM o.project_id
              OR p.packet#>'{candidate,target,lineage}' IS DISTINCT FROM
                 (SELECT public.revision_task_lineage(to_jsonb(t)) FROM public.workstream_tasks t WHERE t.id=o.task_id)
              OR (
                (p.source_kind='checker_routing' AND (
                  p.routing_manifest_id::text IS DISTINCT FROM o.accepted_context->>'checker_remediation_manifest_id'
                  OR NOT EXISTS (SELECT 1 FROM public.task_post_submit_routing_manifests m
                     JOIN public.checker_submission_fences f ON f.submission_id=m.submission_id
                     WHERE m.id=p.routing_manifest_id AND f.current_run_id=m.checker_run_id)
                ))
                OR (p.source_kind='human_review' AND (
                  p.routing_manifest_id IS NOT NULL
                  OR (o.accepted_context->>'checker_remediation_manifest_id') IS NULL
                  OR NOT EXISTS (SELECT 1 FROM public.task_post_submit_routing_manifests m
                     JOIN public.checker_submission_fences f ON f.submission_id=m.submission_id
                     WHERE m.id::text=o.accepted_context->>'checker_remediation_manifest_id'
                       AND m.project_id=p.project_id
                       AND m.task_id=p.task_id
                       AND m.assignment_id=p.assignment_id
                       AND m.contributor_id=p.contributor_id
                       AND m.submission_id=p.submission_id
                       AND m.submission_version=p.source_submission_version
                       AND m.routing_recommendation='allow_review'
                       AND m.human_review_required IS TRUE
                       AND f.current_run_id=m.checker_run_id)
                ))
              )
              OR p.blocked_reason IS NOT NULL OR p.outcome NOT IN ('kept','rebased')
              OR p.deadline_at IS NULL
              OR p.next_revision_round>p.max_revision_rounds
              OR EXISTS(SELECT 1 FROM public.task_revision_preparations WHERE predecessor_id=p.id)
              OR EXISTS(SELECT 1 FROM public.submissions WHERE task_id=o.task_id AND version>p.source_submission_version) THEN
             RAISE EXCEPTION 'revision acceptance is no longer eligible' USING ERRCODE='23514';
           END IF;
           IF p.deadline_at<=clock_timestamp() THEN
             RAISE EXCEPTION 'revision acceptance deadline expired'
               USING ERRCODE='23514', CONSTRAINT='ck_submission_revision_acceptance_deadline';
           END IF;
         END IF;
        END $$;
        """
    )

    # 7. Allow revision_preparation_source_current for human_review preparations.
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.revision_preparation_source_current(
            p public.task_revision_preparations
        ) RETURNS boolean
            LANGUAGE sql STABLE
            SET search_path TO 'pg_catalog', 'public', 'pg_temp'
            AS $$
         SELECT (
           p.source_kind='checker_routing'
           AND EXISTS (
             SELECT 1 FROM public.task_post_submit_routing_manifests m
             JOIN public.checker_submission_fences f ON f.submission_id=m.submission_id
             JOIN public.submissions s ON s.id=m.submission_id
             WHERE m.id=p.routing_manifest_id AND m.project_id=p.project_id
               AND m.task_id=p.task_id AND m.assignment_id=p.assignment_id
               AND m.contributor_id=p.contributor_id AND m.submission_id=p.submission_id
               AND m.submission_version=p.source_submission_version
               AND m.routing_recommendation='needs_revision'
               AND f.current_run_id=m.checker_run_id
               AND s.task_id=p.task_id AND s.version=p.source_submission_version
               AND NOT EXISTS (SELECT 1 FROM public.submissions later
                 WHERE later.task_id=p.task_id AND later.version>s.version)
               AND NOT EXISTS (SELECT 1 FROM public.task_revision_preparations child
                 WHERE child.predecessor_id=p.id)
           )
         ) OR (
           p.source_kind='human_review'
           AND p.routing_manifest_id IS NULL
           AND EXISTS (
             SELECT 1 FROM public.reviews r
             JOIN public.task_post_submit_routing_manifests m ON m.submission_id=r.submission_id
             JOIN public.checker_submission_fences f ON f.submission_id=m.submission_id
             JOIN public.submissions s ON s.id=r.submission_id
             WHERE r.id=p.source_review_id
               AND r.decision='needs_revision'
               AND m.project_id=p.project_id
               AND m.task_id=p.task_id AND m.assignment_id=p.assignment_id
               AND m.contributor_id=p.contributor_id AND m.submission_id=p.submission_id
               AND m.submission_version=p.source_submission_version
               AND m.routing_recommendation='allow_review'
               AND m.human_review_required IS TRUE
               AND f.current_run_id=m.checker_run_id
               AND s.task_id=p.task_id AND s.version=p.source_submission_version
               AND NOT EXISTS (SELECT 1 FROM public.submissions later
                 WHERE later.task_id=p.task_id AND later.version>s.version)
               AND NOT EXISTS (SELECT 1 FROM public.task_revision_preparations child
                 WHERE child.predecessor_id=p.id)
           )
         );
        $$;
        """
    )


def downgrade() -> None:
    """Revert HR02 SQL guards and human-review revision expiration triggers cleanly to 0006."""
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM public.task_revision_expirations WHERE source_kind = 'human_review') THEN
                RAISE EXCEPTION 'cannot downgrade 0007_human_rev_intake_expiry while human-review expirations exist'
                    USING ERRCODE = '23514';
            END IF;
        END $$;
        """
    )
    for stmt in (
        "DROP TRIGGER revision_expiration_closure_human ON public.task_revision_expirations",
        "DROP TRIGGER revision_expiration_closure ON public.task_revision_expirations",
        "CREATE CONSTRAINT TRIGGER revision_expiration_closure AFTER INSERT ON public.task_revision_expirations DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.guard_task_revision_expiration_closure()",
        "DROP TRIGGER revision_expiration_insert_human ON public.task_revision_expirations",
        "DROP TRIGGER revision_expiration_insert_checker ON public.task_revision_expirations",
        "DROP TRIGGER revision_expiration_guard ON public.task_revision_expirations",
        "CREATE TRIGGER revision_expiration_guard BEFORE INSERT OR UPDATE OR DELETE ON public.task_revision_expirations FOR EACH ROW EXECUTE FUNCTION public.guard_task_revision_expiration()",
        "DROP FUNCTION public.guard_human_revision_expiration_closure()",
        "DROP FUNCTION public.guard_human_revision_expiration()",
        "ALTER TABLE public.task_revision_expirations DROP CONSTRAINT ck_task_revision_expirations_delivery_source",
    ):
        op.execute(stmt)
    op.alter_column(
        "task_revision_expirations",
        "delivery_event_id",
        existing_type=sa.Uuid(),
        nullable=False,
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.task_revision_released_assignment_current(
            prior_assignment uuid,
            latest_submission uuid
        ) RETURNS boolean
            LANGUAGE sql STABLE
            SET search_path TO 'pg_catalog', 'public', 'pg_temp'
            AS $$
         SELECT public.task_revision_expired_assignment_current(prior_assignment,latest_submission)
         OR EXISTS(SELECT 1 FROM public.task_revision_exhaustions e
           JOIN public.task_assignments a ON a.id=e.assignment_id
           JOIN public.submissions s ON s.id=e.source_submission_id
           JOIN public.task_post_submit_routing_manifests m ON m.id=e.routing_manifest_id
           WHERE e.assignment_id=prior_assignment AND e.source_submission_id=latest_submission
            AND a.status='revision_exhausted' AND a.released_at=e.exhausted_at
            AND a.task_id=e.task_id AND a.contributor_id=e.contributor_id
            AND s.task_id=e.task_id AND s.task_assignment_id=a.id AND s.contributor_id=e.contributor_id
            AND m.task_id=e.task_id AND m.assignment_id=a.id AND m.submission_id=s.id
            AND public.task_revision_exhaustion_complete(e.id)
            AND public.task_routing_context_valid(m)
            AND NOT EXISTS(SELECT 1 FROM public.submissions newer WHERE newer.task_id=s.task_id
              AND newer.version>s.version))
        $$;
        """
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.guard_selected_pre_submit_run_insert() RETURNS trigger
            LANGUAGE plpgsql
            SET search_path TO 'pg_catalog', 'public', 'pg_temp'
            AS $$
        declare lineage jsonb; predecessor_id uuid; predecessor_version integer;
                remediation_id uuid;
        begin
         lineage := new.request_json->'admission_lineage';
         if new.status is distinct from 'queued'
            or new.id is distinct from (new.request_json->>'attempt_id')::uuid
            or new.actor_profile_id is distinct from (new.request_json->>'actor_profile_id')::uuid
            or new.identity_link_id is distinct from (new.request_json->>'identity_link_id')::uuid
            or new.project_id is distinct from (new.request_json->>'project_id')::uuid
            or new.task_id is distinct from (new.request_json->>'task_id')::uuid
            or new.assignment_id is distinct from (new.request_json->>'assignment_id')::uuid
            or new.idempotency_key is distinct from (new.request_json->>'idempotency_key')::uuid
            or new.prepared_generation_id is not null
            or new.source_operation_id is null
            or new.policy_sha256 is distinct from new.request_json->'policy'->>'policy_sha256'
            or new.default_behavior_sha256 is distinct from
               new.request_json->'policy'->'workstream_default'->>'behavior_sha256'
            or new.default_input_sha256 is not null
            or new.archive_sha256 is distinct from new.request_json->'source'->>'raw_sha256'
            or new.archive_byte_count is distinct from
               (new.request_json->'source'->>'raw_byte_count')::bigint
            or new.semantic_manifest_sha256 is not null
            or new.execution_budget_ms is distinct from
               (new.request_json->'runtime_profile'->>'aggregate_deadline_ms')::integer
            or new.request_json->>'schema_version' is distinct from
               'workstream.selected_pre_submit_reservation.v2'
            or jsonb_typeof(lineage) is distinct from 'object'
            or not new.request_json ?& ARRAY['schema_version','actor_profile_id','identity_link_id',
               'project_id','task_id','assignment_id','attempt_id','idempotency_key','foreground_lease_id',
               'source','source_sha256','metadata_sha256','locked_context_sha256',
               'foreground_lease_generation','pre_deadline_at','policy','default_context',
               'runtime_profile','admission_lineage']
            or new.request_json-ARRAY['schema_version','actor_profile_id','identity_link_id',
               'project_id','task_id','assignment_id','attempt_id','idempotency_key','foreground_lease_id',
               'source','source_sha256','metadata_sha256','locked_context_sha256',
               'foreground_lease_generation','pre_deadline_at','policy','default_context',
               'runtime_profile','admission_lineage'] <> '{}'::jsonb
            or new.request_digest is distinct from public.external_checker_registry_digest(new.request_json)
         then raise exception 'selected PRE reservation lineage mismatch' using errcode='23514'; end if;

         predecessor_id := nullif(lineage->>'predecessor_submission_id','')::uuid;
         predecessor_version := (lineage->>'predecessor_submission_version')::integer;
         remediation_id := nullif(lineage->>'checker_remediation_manifest_id','')::uuid;

         perform 1 from public.workstream_tasks t
         join public.project_guides g
           on g.project_id=t.project_id and g.version=t.locked_guide_version
         where t.id=new.task_id and t.project_id=new.project_id
           and t.assigned_to=new.actor_profile_id
           and t.status=case when predecessor_id is null then 'in_progress' else 'needs_revision' end
           and g.id=(lineage->>'guide_id')::uuid
           and t.locked_guide_version=lineage->>'guide_version'
           and t.locked_guide_source_snapshot_id=(lineage->>'source_snapshot_id')::uuid
           and t.locked_guide_source_snapshot_hash=lineage->>'source_snapshot_sha256'
           and t.locked_effective_project_submission_artifact_policy_id=
               (lineage->>'effective_policy_id')::uuid
           and t.locked_effective_project_submission_artifact_policy_hash=
               lineage->>'effective_policy_sha256'
           and t.locked_pre_submit_checker_policy_id=(lineage->>'pre_submit_policy_id')::uuid
           and t.locked_pre_submit_checker_bundle_hash=lineage->>'pre_submit_policy_sha256'
         for update of t;
         if not found then
          raise exception 'selected PRE reservation lineage mismatch' using errcode='23514';
         end if;

         perform 1 from public.task_assignments a
         where a.id=new.assignment_id and a.task_id=new.task_id
           and a.project_id=new.project_id and a.contributor_id=new.actor_profile_id
           and a.status='active' and a.released_at is null
           and (predecessor_id is null or a.accepted_at is not null)
         for update;
         if not found then
          raise exception 'selected PRE reservation lineage mismatch' using errcode='23514';
         end if;

         if predecessor_id is null then
          if predecessor_version is not null or remediation_id is not null
             or exists(select 1 from public.submissions s
               where s.task_assignment_id=new.assignment_id)
             or (exists(select 1 from public.submissions s where s.task_id=new.task_id)
               and not exists(select 1 from public.submissions prior
                 where prior.task_id=new.task_id
                   and prior.task_assignment_id<>new.assignment_id
                   and not exists(select 1 from public.submissions later
                     where later.task_id=prior.task_id and later.version>prior.version)
                   and public.task_revision_released_assignment_current(
                     prior.task_assignment_id,prior.id)))
          then raise exception 'selected PRE reservation lineage mismatch' using errcode='23514'; end if;
         else
          if predecessor_version is null or remediation_id is null then
           raise exception 'selected PRE reservation lineage mismatch' using errcode='23514';
          end if;
          perform 1 from public.submissions s
           where s.id=predecessor_id and s.task_id=new.task_id
             and s.contributor_id=new.actor_profile_id and s.task_assignment_id=new.assignment_id
             and s.version=predecessor_version
             and not exists(select 1 from public.submissions successor
               where successor.task_id=s.task_id and successor.version>s.version)
           for update;
          if not found then
           raise exception 'selected PRE reservation routed cause is not current' using errcode='23514';
          end if;

          if not exists(
           select 1 from public.task_post_submit_routing_manifests m
           where m.id=remediation_id and m.project_id=new.project_id and m.task_id=new.task_id
             and m.assignment_id=new.assignment_id and m.contributor_id=new.actor_profile_id
             and m.submission_id=predecessor_id and m.submission_version=predecessor_version
             and m.routing_recommendation='needs_revision'
          ) then
           raise exception 'selected PRE reservation routed cause is foreign' using errcode='23514';
          end if;

          perform 1 from public.checker_submission_fences f
          join public.task_post_submit_routing_manifests m
            on m.submission_id=f.submission_id and m.checker_run_id=f.current_run_id
          where m.id=remediation_id and f.submission_id=predecessor_id
            and public.task_routing_outcome_complete(m)
          for update of f;
          if not found then
           raise exception 'selected PRE reservation routed cause is not current' using errcode='23514';
          end if;
         end if;
         perform public.require_selected_pre_source(new);
         return new;
        end $$;
        """
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.submission_dispatch_valid(
            d public.submission_dispatches
        ) RETURNS boolean
            LANGUAGE sql STABLE
            SET search_path TO 'pg_catalog', 'public', 'pg_temp'
            AS $$
         SELECT coalesce(EXISTS (
         SELECT 1 FROM public.submissions s
         JOIN public.workstream_tasks t ON t.id=s.task_id
         JOIN public.task_assignments assignment ON assignment.id=s.task_assignment_id
         JOIN public.submission_bundle_admissions a ON a.id=s.submission_bundle_admission_id
         LEFT JOIN public.task_post_submit_routing_manifests cause ON cause.id=d.checker_remediation_manifest_id
         JOIN public.artifact_bindings b ON b.id=s.artifact_binding_id
         JOIN public.submission_binding_receipts br ON br.admission_id=a.id AND br.binding_id=b.id
         JOIN public.checker_runs r ON r.id=d.evaluation_attempt_id
         JOIN public.outbox_events e ON e.event_id=d.evaluation_event_id
         WHERE s.id=d.submission_id AND s.version=d.submission_version AND s.task_id=d.task_id AND t.project_id=d.project_id
          AND s.task_assignment_id=d.assignment_id AND s.contributor_id=d.contributor_id
          AND assignment.task_id=s.task_id AND assignment.project_id=t.project_id AND assignment.contributor_id=s.contributor_id
          AND a.id=d.admission_id AND a.status='consumed' AND a.consumed_by_submission_id=s.id AND a.consumed_by_submission_version=s.version
          AND a.project_id=d.project_id AND a.task_id=d.task_id AND a.assignment_id=d.assignment_id AND a.actor_profile_id=d.contributor_id
          AND a.predecessor_submission_id IS NOT DISTINCT FROM s.supersedes_submission_id
          AND br.decision_id=d.binding_decision_id AND s.artifact_content_id=d.artifact_content_id
          AND b.id=d.artifact_binding_id AND b.project_id=d.project_id AND b.content_id=d.artifact_content_id
          AND b.resource_type='submission' AND b.resource_id=s.id::text AND b.logical_role='submission_bundle_original' AND b.scope_version=1
          AND a.selected_pre_submit_run_id IS NOT NULL
          AND d.checker_remediation_manifest_id IS NOT DISTINCT FROM a.checker_remediation_manifest_id
          AND (d.checker_remediation_manifest_id IS NULL OR (
            cause.project_id=d.project_id AND cause.task_id=d.task_id
            AND cause.assignment_id=d.assignment_id AND cause.contributor_id=d.contributor_id
            AND cause.submission_id=s.supersedes_submission_id
            AND cause.submission_version=a.predecessor_submission_version
            AND cause.routing_recommendation='needs_revision'
            AND public.task_routing_context_valid(cause)
            AND EXISTS (SELECT 1 FROM public.audit_events routed WHERE routed.id=cause.audit_event_id
              AND routed.entity_type='task' AND routed.entity_id=d.task_id
              AND routed.event_type='TaskPostSubmitRouted'
              AND routed.from_status='evaluation_pending' AND routed.to_status='needs_revision'
              AND routed.actor_id=cause.router_actor_id::text AND routed.auth_source='local_lifecycle'
              AND routed.event_payload::jsonb=pg_catalog.jsonb_build_object('references',pg_catalog.jsonb_build_object(
                'project_id',cause.project_id::text,'task_id',cause.task_id::text,
                'submission_id',cause.submission_id::text,'assignment_id',cause.assignment_id::text,
                'authorization_decision_id',cause.authorization_decision_id::text,
                'routing_manifest_id',cause.id::text)))
            AND EXISTS (SELECT 1 FROM public.outbox_events notice WHERE notice.event_id=cause.outcome_event_id
              AND notice.event_type='TaskPostSubmitRouted' AND notice.event_version=1
              AND notice.aggregate_type='task' AND notice.aggregate_id=d.task_id
              AND notice.project_id=d.project_id AND notice.causation_event_id=cause.completion_event_id
              AND notice.correlation_id=cause.authority_context#>>'{request,route_operation_id}'
              AND notice.idempotency_key='task-routed:' || cause.id::text
              AND notice.payload::jsonb=pg_catalog.jsonb_build_object(
                'routing_manifest_id',cause.id::text,'task_id',cause.task_id::text,
                'submission_id',cause.submission_id::text,
                'authorization_decision_id',cause.authorization_decision_id::text,
                'human_review_required',cause.human_review_required,
                'final_acceptance_id',cause.final_acceptance_id::text))
          ))
          AND d.creation_kind=CASE WHEN s.supersedes_submission_id IS NULL THEN 'initial' ELSE 'checker_remediation' END
          AND d.creation_status=CASE WHEN s.supersedes_submission_id IS NULL THEN 'in_progress' ELSE 'needs_revision' END
          AND d.request_digest='sha256:' || pg_catalog.encode(pg_catalog.sha256(pg_catalog.convert_to(
            public.project_guide_projection_canonical_json(pg_catalog.jsonb_build_object(
              'domain','workstream.submission.creation','request',pg_catalog.jsonb_build_object(
               'admission_id',a.id,'task_id',s.task_id,'assignment_id',s.task_assignment_id,'contributor_id',s.contributor_id,
               'predecessor_submission_id',s.supersedes_submission_id) || CASE WHEN s.summary IS NULL
               THEN pg_catalog.jsonb_build_object('feedback',s.feedback)
               ELSE pg_catalog.jsonb_build_object('summary',s.summary,'contributor_attestation',s.worker_attestation) END)), 'UTF8')), 'hex')
          AND (CASE WHEN a.source_operation_id IS NULL THEN public.submission_authority_receipt_valid(d.creation_decision_id,public.submission_creation_resource(s.id),true) ELSE EXISTS (SELECT 1 FROM public.submission_intake_operations o WHERE o.id=a.source_operation_id AND o.state='finalized' AND o.finalized_submission_id=s.id AND o.finalized_admission_id=a.id AND o.acceptance_decision_id=d.creation_decision_id) END)
          AND public.submission_authority_receipt_valid(d.binding_decision_id,public.submission_binding_resource(a.id),false)
          AND r.project_id=d.project_id AND r.task_id=d.task_id AND r.submission_id=s.id AND r.submission_version=s.version
          AND r.phase='post_submission' AND r.evaluation_generation=1 AND r.evaluation_request_id=d.evaluation_request_id
          AND r.request_digest=d.evaluation_request_digest AND r.result_id=d.evaluation_result_id
          AND (r.request_json::jsonb->>'assignment_id')=d.assignment_id::text
          AND (r.request_json::jsonb->>'content_id')=d.artifact_content_id::text
          AND (r.request_json::jsonb->>'binding_id')=d.artifact_binding_id::text
          AND (r.request_json::jsonb->>'content_sha256')=a.archive_sha256
          AND (r.request_json::jsonb->'byte_count')=pg_catalog.to_jsonb(a.archive_byte_count)
          AND r.request_json::jsonb->>'schema_version' IS NOT DISTINCT FROM
            'workstream.selected_post_submit_request.v1'
            AND r.selected_post_submit_policy_sha256=s.selected_post_submit_policy_sha256
            AND r.selected_post_submit_policy_body::jsonb=s.selected_post_submit_policy_body::jsonb
            AND r.request_json::jsonb->'policy'=s.selected_post_submit_policy_body::jsonb
          AND e.event_type='PostSubmissionEvaluationRequested' AND e.event_version=1 AND e.producer='workstream'
          AND e.aggregate_type='submission' AND e.aggregate_id=s.id AND e.project_id=d.project_id
          AND e.correlation_id=d.evaluation_request_id::text AND e.causation_event_id IS NULL
          AND e.idempotency_key='submission-evaluation:' || s.id::text
          AND e.payload::jsonb=pg_catalog.jsonb_build_object(
           'project_id',d.project_id,'task_id',d.task_id,'submission_id',s.id,'submission_version',s.version,
           'request_id',d.evaluation_request_id,'request_digest',d.evaluation_request_digest,'evaluation_generation',1,
           'attempt_id',d.evaluation_attempt_id,'result_id',d.evaluation_result_id,
           'creation_decision_id',d.creation_decision_id,'binding_decision_id',d.binding_decision_id)
         ),false)
        $$;
        """
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.checker_input_context_valid(
            r public.checker_runs
        ) RETURNS boolean
            LANGUAGE plpgsql STABLE
            SET search_path TO 'pg_catalog', 'public', 'pg_temp'
            AS $$
        DECLARE
          entry jsonb;
          configuration jsonb;
          roles jsonb;
          selected boolean := false;
          wants_feedback boolean := false;
          wants_archive boolean := false;
          custody jsonb := r.input_context_custody;
          context jsonb;
          source jsonb;
          evaluation jsonb;
          predecessor jsonb;
          feedback jsonb;
          prior_custody jsonb;
          current_submission public.submissions%ROWTYPE;
          prior_submission public.submissions%ROWTYPE;
          current_admission public.submission_bundle_admissions%ROWTYPE;
          prior_admission public.submission_bundle_admissions%ROWTYPE;
          dispatch public.submission_dispatches%ROWTYPE;
          preparation public.task_revision_preparations%ROWTYPE;
          manifest public.task_post_submit_routing_manifests%ROWTYPE;
          prior_run public.checker_runs%ROWTYPE;
          expected_evaluation jsonb;
          expected_source jsonb;
          expected_predecessor jsonb;
          expected_feedback_source jsonb;
          expected_feedback_members jsonb;
        BEGIN
          IF pg_catalog.jsonb_typeof(r.request_json::jsonb#>'{policy,entries}') IS DISTINCT FROM 'array'
          THEN RETURN false; END IF;
          FOR entry IN SELECT value FROM pg_catalog.jsonb_array_elements(
            r.request_json::jsonb#>'{policy,entries}')
          LOOP
            configuration := entry->'configuration';
            IF pg_catalog.jsonb_typeof(configuration) IS DISTINCT FROM 'object' THEN
              RETURN false;
            END IF;
            IF configuration ? 'workstream_evaluation_context_version'
               OR configuration ? 'workstream_evaluation_context_roles' THEN
              IF NOT (configuration ? 'workstream_evaluation_context_version')
                 OR NOT (configuration ? 'workstream_evaluation_context_roles')
                 OR configuration->>'workstream_evaluation_context_version' IS DISTINCT FROM 'v1'
              THEN RETURN false; END IF;
              roles := configuration->'workstream_evaluation_context_roles';
              IF roles IS DISTINCT FROM '[]'::jsonb
                 AND roles IS DISTINCT FROM '["predecessor_findings"]'::jsonb
                 AND roles IS DISTINCT FROM '["predecessor_submission_archive"]'::jsonb
                 AND roles IS DISTINCT FROM
                   '["predecessor_findings","predecessor_submission_archive"]'::jsonb
              THEN RETURN false; END IF;
              selected := true;
              wants_feedback := wants_feedback OR roles @> '["predecessor_findings"]'::jsonb;
              wants_archive := wants_archive OR roles @> '["predecessor_submission_archive"]'::jsonb;
            END IF;
          END LOOP;

          IF (custody IS NOT NULL) IS DISTINCT FROM
             (selected AND r.material_custody IS NOT NULL) THEN
            RETURN false;
          END IF;
          IF custody IS NULL THEN RETURN true; END IF;
          IF custody - ARRAY['evaluation_context','predecessor'] <> '{}'::jsonb
             OR pg_catalog.jsonb_typeof(custody->'evaluation_context') IS DISTINCT FROM 'object'
             OR NOT custody ? 'predecessor' THEN
            RETURN false;
          END IF;
          context := custody->'evaluation_context';
          prior_custody := custody->'predecessor';
          IF context - ARRAY['schema_version','kind','source','predecessor','feedback'] <> '{}'::jsonb
             OR context->>'schema_version' IS DISTINCT FROM
                'workstream.post_submit_evaluation_context.v1'
             OR NOT context ?& ARRAY['source','predecessor','feedback'] THEN
            RETURN false;
          END IF;

          SELECT * INTO current_submission FROM public.submissions s
           WHERE s.id=r.submission_id AND s.task_id=r.task_id AND s.version=r.submission_version
             AND s.task_assignment_id=(r.request_json::jsonb->>'assignment_id')::uuid;
          SELECT * INTO current_admission FROM public.submission_bundle_admissions a
           WHERE a.id=(r.material_custody::jsonb->>'admission_id')::uuid
             AND a.status='consumed' AND a.consumed_by_submission_id=r.submission_id
             AND a.consumed_by_submission_version=r.submission_version
             AND a.project_id=r.project_id AND a.task_id=r.task_id
             AND a.assignment_id=current_submission.task_assignment_id;
          SELECT * INTO dispatch FROM public.submission_dispatches d
           WHERE d.submission_id=r.submission_id AND d.submission_version=r.submission_version
             AND d.project_id=r.project_id AND d.task_id=r.task_id
             AND d.assignment_id=current_submission.task_assignment_id
             AND d.admission_id=current_admission.id;
          IF current_submission.id IS NULL OR current_admission.id IS NULL OR dispatch.submission_id IS NULL
          THEN RETURN false; END IF;

          IF context->>'kind'='initial' THEN
            RETURN context=jsonb_build_object(
              'schema_version','workstream.post_submit_evaluation_context.v1',
              'kind','initial','source',NULL,'predecessor',NULL,'feedback',NULL)
              AND prior_custody='null'::jsonb
              AND dispatch.creation_kind='initial' AND dispatch.creation_status='in_progress'
              AND dispatch.checker_remediation_manifest_id IS NULL
              AND current_submission.supersedes_submission_id IS NULL
              AND current_admission.revision_preparation_id IS NULL
              AND current_admission.revision_preparation_sha256 IS NULL;
          END IF;
          IF context->>'kind' IS DISTINCT FROM 'checker_remediation' THEN RETURN false; END IF;
          source := context->'source';
          evaluation := source->'evaluation';
          predecessor := context->'predecessor';
          feedback := context->'feedback';
          IF pg_catalog.jsonb_typeof(source) IS DISTINCT FROM 'object'
             OR source - ARRAY['preparation_id','preparation_sha256','routing_manifest_id',
                               'revision_round','evaluation'] <> '{}'::jsonb
             OR pg_catalog.jsonb_typeof(evaluation) IS DISTINCT FROM 'object'
             OR pg_catalog.jsonb_typeof(predecessor) IS DISTINCT FROM 'object'
             OR (feedback IS NOT NULL AND feedback<>'null'::jsonb AND
                 pg_catalog.jsonb_typeof(feedback) IS DISTINCT FROM 'object')
          THEN RETURN false; END IF;

          SELECT * INTO prior_submission FROM public.submissions s
           WHERE s.id=current_submission.supersedes_submission_id AND s.task_id=r.task_id
             AND s.task_assignment_id=current_submission.task_assignment_id
             AND s.contributor_id=current_submission.contributor_id
             AND s.version=r.submission_version-1;
          SELECT * INTO preparation FROM public.task_revision_preparations p
           WHERE p.id=(source->>'preparation_id')::uuid
             AND p.preparation_sha256=source->>'preparation_sha256'
             AND p.project_id=r.project_id AND p.task_id=r.task_id
             AND p.assignment_id=current_submission.task_assignment_id
             AND p.contributor_id=current_submission.contributor_id
             AND p.submission_id=prior_submission.id
             AND p.source_submission_version=prior_submission.version
             AND p.routing_manifest_id=(source->>'routing_manifest_id')::uuid
             AND p.next_revision_round=(source->>'revision_round')::integer
             AND p.next_revision_round<=p.max_revision_rounds
             AND p.outcome IN ('kept','rebased') AND p.blocked_reason IS NULL;
          SELECT * INTO manifest FROM public.task_post_submit_routing_manifests m
           WHERE m.id=preparation.routing_manifest_id AND m.project_id=r.project_id
             AND m.task_id=r.task_id AND m.assignment_id=current_submission.task_assignment_id
             AND m.contributor_id=current_submission.contributor_id
             AND m.submission_id=prior_submission.id
             AND m.submission_version=prior_submission.version
             AND m.routing_recommendation='needs_revision';
          SELECT * INTO prior_admission FROM public.submission_bundle_admissions a
           WHERE a.id=prior_submission.submission_bundle_admission_id
             AND a.status='consumed'
             AND a.consumed_by_submission_id=prior_submission.id
             AND a.consumed_by_submission_version=prior_submission.version
             AND a.project_id=r.project_id AND a.task_id=r.task_id
             AND a.assignment_id=current_submission.task_assignment_id;
          IF prior_submission.id IS NULL OR prior_admission.id IS NULL
             OR preparation.id IS NULL OR manifest.id IS NULL
             OR dispatch.creation_kind<>'checker_remediation'
             OR dispatch.creation_status<>'needs_revision'
             OR dispatch.checker_remediation_manifest_id IS DISTINCT FROM manifest.id
             OR current_admission.revision_preparation_id IS DISTINCT FROM preparation.id
             OR current_admission.revision_preparation_sha256 IS DISTINCT FROM preparation.preparation_sha256
          THEN RETURN false; END IF;

          expected_evaluation := jsonb_build_object(
            'project_id',manifest.project_id,'task_id',manifest.task_id,
            'submission_id',manifest.submission_id,'submission_version',manifest.submission_version,
            'checker_run_id',manifest.checker_run_id,
            'evaluation_request_id',manifest.evaluation_request_id,
            'evaluation_request_digest',manifest.request_digest,
            'evaluation_generation',manifest.evaluation_generation,
            'result_id',manifest.result_id,'result_digest',manifest.result_digest,
            'completion_event_id',manifest.completion_event_id,
            'routing_recommendation','needs_revision');
          expected_source := jsonb_build_object(
            'preparation_id',preparation.id,'preparation_sha256',preparation.preparation_sha256,
            'routing_manifest_id',manifest.id,'revision_round',preparation.next_revision_round,
            'evaluation',expected_evaluation);
          IF source IS DISTINCT FROM expected_source THEN RETURN false; END IF;

          SELECT * INTO prior_run FROM public.checker_runs cr
           WHERE cr.id=manifest.checker_run_id AND cr.project_id=manifest.project_id
             AND cr.task_id=manifest.task_id AND cr.submission_id=manifest.submission_id
             AND cr.submission_version=manifest.submission_version
             AND cr.evaluation_request_id=manifest.evaluation_request_id
             AND cr.request_digest=manifest.request_digest
             AND cr.evaluation_generation=manifest.evaluation_generation
             AND cr.result_id=manifest.result_id AND cr.result_digest=manifest.result_digest
             AND cr.completion_event_id=manifest.completion_event_id
             AND cr.status='completed' AND cr.routing_recommendation='needs_revision';
          IF prior_run.id IS NULL OR prior_run.request_json::jsonb->>'assignment_id'
             IS DISTINCT FROM current_submission.task_assignment_id::text THEN
            RETURN false;
          END IF;

          expected_predecessor := jsonb_build_object(
            'submission_id',prior_submission.id,'submission_version',prior_submission.version,
            'content_sha256',prior_admission.archive_sha256,
            'byte_count',prior_admission.archive_byte_count,
            'semantic_manifest_sha256',prior_admission.semantic_manifest_sha256);
          IF predecessor IS DISTINCT FROM expected_predecessor THEN RETURN false; END IF;

          IF wants_feedback THEN
            IF pg_catalog.jsonb_typeof(prior_run.request_json::jsonb#>'{policy,entries}')
                 IS DISTINCT FROM 'array'
               OR pg_catalog.jsonb_typeof(prior_run.result_json::jsonb#>'{execution,external_members}')
                 IS DISTINCT FROM 'array'
               OR pg_catalog.jsonb_array_length(prior_run.request_json::jsonb#>'{policy,entries}')
                 IS DISTINCT FROM pg_catalog.jsonb_array_length(
                   prior_run.result_json::jsonb#>'{execution,external_members}')
            THEN RETURN false; END IF;
            SELECT coalesce(pg_catalog.jsonb_agg(pg_catalog.jsonb_build_object(
              'order',(result_member.value->>'order')::integer,
              'requirement_id',result_member.value->>'requirement_id',
              'registry_entry_id',result_member.value->'registry_entry_id',
              'registry_entry_digest',result_member.value->'registry_entry_digest',
              'configuration_sha256',request_member.value->'configuration_sha256',
              'request_digest',result_member.value->'request_digest',
              'result_digest',result_member.value#>'{result,result_digest}',
              'verdict',result_member.value#>'{result,verdict}',
              'findings',result_member.value#>'{result,findings}'
            ) ORDER BY result_member.ordinality),'[]'::jsonb)
            INTO expected_feedback_members
            FROM pg_catalog.jsonb_array_elements(
              prior_run.result_json::jsonb#>'{execution,external_members}') WITH ORDINALITY
              AS result_member(value,ordinality)
            JOIN pg_catalog.jsonb_array_elements(
              prior_run.request_json::jsonb#>'{policy,entries}') WITH ORDINALITY
              AS request_member(value,ordinality)
              ON request_member.ordinality=result_member.ordinality;
            expected_feedback_source := jsonb_build_object(
              'project_id',manifest.project_id,'task_id',manifest.task_id,
              'assignment_id',manifest.assignment_id,'submission_id',manifest.submission_id,
              'submission_version',manifest.submission_version,
              'completion_event_id',manifest.completion_event_id,
              'result',jsonb_build_object(
                'schema_version','post_submit_current_result_reference',
                'attempt_id',manifest.checker_run_id,'request_id',manifest.evaluation_request_id,
                'request_digest',manifest.request_digest,
                'evaluation_generation',manifest.evaluation_generation,
                'result_id',manifest.result_id,'result_digest',manifest.result_digest));
            IF pg_catalog.jsonb_typeof(feedback) IS DISTINCT FROM 'object'
               OR feedback - ARRAY['source','policy_sha256','members'] <> '{}'::jsonb
               OR feedback->'source' IS DISTINCT FROM expected_feedback_source
               OR feedback->>'policy_sha256' IS DISTINCT FROM prior_run.selected_post_submit_policy_sha256
               OR feedback->'members' IS DISTINCT FROM expected_feedback_members
            THEN RETURN false; END IF;
          ELSIF feedback<>'null'::jsonb THEN
            RETURN false;
          END IF;

          IF wants_archive THEN
            IF pg_catalog.jsonb_typeof(prior_custody) IS DISTINCT FROM 'object'
               OR prior_custody - ARRAY[
                 'submission_id','submission_version','content_sha256','byte_count',
                 'semantic_manifest_sha256','admission_id','binding_id','content_id','replica_id',
                 'evidence_id','verification_receipt_id','verification_job_id',
                 'verification_generation','source_operation_id','accepted_source_sha256','acceptance_receipt_sha256','namespace_fingerprint','semantic_manifest_id'] <> '{}'::jsonb
               OR prior_custody->'submission_id' IS DISTINCT FROM predecessor->'submission_id'
               OR prior_custody->'submission_version' IS DISTINCT FROM predecessor->'submission_version'
               OR prior_custody->'content_sha256' IS DISTINCT FROM predecessor->'content_sha256'
               OR prior_custody->'byte_count' IS DISTINCT FROM predecessor->'byte_count'
               OR prior_custody->'semantic_manifest_sha256' IS DISTINCT FROM
                  predecessor->'semantic_manifest_sha256'
               OR public.art_submission_material_matches(
                 r.project_id,r.task_id,prior_submission.id,prior_submission.version,
                 prior_custody - ARRAY['evidence_id','verification_receipt_id','verification_job_id',
                                       'verification_generation','source_operation_id','accepted_source_sha256','acceptance_receipt_sha256','namespace_fingerprint',
                                       'semantic_manifest_id']) IS NOT TRUE
               OR NOT public.post_submission_material_custody_valid(prior_custody)
            THEN RETURN false; END IF;
          ELSIF prior_custody<>'null'::jsonb THEN
            RETURN false;
          END IF;
          RETURN true;
        EXCEPTION WHEN data_exception THEN
          RETURN false;
        END $$;
        """
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.require_submission_acceptance_current(
            o public.submission_intake_operations
        ) RETURNS void
            LANGUAGE plpgsql
            SET search_path TO 'pg_catalog', 'public', 'pg_temp'
            AS $$
        DECLARE p public.task_revision_preparations%ROWTYPE;
        BEGIN
         IF o.command_metadata ? 'feedback' AND NOT EXISTS (
           SELECT 1 FROM public.workstream_tasks t WHERE t.id=o.task_id
             AND public.submission_intake_task_snapshot(t)=o.locked_task_context
         ) THEN RAISE EXCEPTION 'accepted task context changed' USING ERRCODE='23514'; END IF;
         IF o.eligible_task_status='in_progress' THEN
           IF o.accepted_context->'predecessor_submission_id' IS DISTINCT FROM 'null'::jsonb
              OR o.accepted_context->'predecessor_submission_version' IS DISTINCT FROM 'null'::jsonb
              OR o.accepted_context->'checker_remediation_manifest_id' IS DISTINCT FROM 'null'::jsonb
              OR EXISTS(SELECT 1 FROM public.submissions WHERE task_assignment_id=o.assignment_id) THEN
             RAISE EXCEPTION 'initial acceptance predecessor mismatch' USING ERRCODE='23514';
           END IF;
         ELSE
           SELECT * INTO p FROM public.task_revision_preparations
             WHERE id=(o.command_metadata->>'revision_preparation_id')::uuid;
           IF p.id IS NULL OR p.task_id IS DISTINCT FROM o.task_id OR p.assignment_id IS DISTINCT FROM o.assignment_id
              OR p.contributor_id IS DISTINCT FROM o.actor_profile_id
              OR p.preparation_sha256 IS DISTINCT FROM o.command_metadata->>'revision_preparation_sha256'
              OR p.submission_id::text IS DISTINCT FROM o.accepted_context->>'predecessor_submission_id'
              OR to_jsonb(p.source_submission_version) IS DISTINCT FROM o.accepted_context->'predecessor_submission_version'
              OR p.routing_manifest_id::text IS DISTINCT FROM o.accepted_context->>'checker_remediation_manifest_id'
              OR p.project_id IS DISTINCT FROM o.project_id
              OR p.packet#>'{candidate,target,lineage}' IS DISTINCT FROM
                 (SELECT public.revision_task_lineage(to_jsonb(t)) FROM public.workstream_tasks t WHERE t.id=o.task_id)
              OR NOT EXISTS (SELECT 1 FROM public.task_post_submit_routing_manifests m
                 JOIN public.checker_submission_fences f ON f.submission_id=m.submission_id
                 WHERE m.id=p.routing_manifest_id AND f.current_run_id=m.checker_run_id)
              OR p.blocked_reason IS NOT NULL OR p.outcome NOT IN ('kept','rebased')
              OR p.deadline_at IS NULL
              OR p.next_revision_round>p.max_revision_rounds
              OR EXISTS(SELECT 1 FROM public.task_revision_preparations WHERE predecessor_id=p.id)
              OR EXISTS(SELECT 1 FROM public.submissions WHERE task_id=o.task_id AND version>p.source_submission_version) THEN
             RAISE EXCEPTION 'revision acceptance is no longer eligible' USING ERRCODE='23514';
           END IF;
           IF p.deadline_at<=clock_timestamp() THEN
             RAISE EXCEPTION 'revision acceptance deadline expired'
               USING ERRCODE='23514', CONSTRAINT='ck_submission_revision_acceptance_deadline';
           END IF;
         END IF;
        END $$;
        """
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.revision_preparation_source_current(
            p public.task_revision_preparations
        ) RETURNS boolean
            LANGUAGE sql STABLE
            SET search_path TO 'pg_catalog', 'public', 'pg_temp'
            AS $$
         SELECT EXISTS (
           SELECT 1 FROM public.task_post_submit_routing_manifests m
           JOIN public.checker_submission_fences f ON f.submission_id=m.submission_id
           JOIN public.submissions s ON s.id=m.submission_id
           WHERE m.id=p.routing_manifest_id AND m.project_id=p.project_id
             AND m.task_id=p.task_id AND m.assignment_id=p.assignment_id
             AND m.contributor_id=p.contributor_id AND m.submission_id=p.submission_id
             AND m.submission_version=p.source_submission_version
             AND m.routing_recommendation='needs_revision'
             AND f.current_run_id=m.checker_run_id
             AND s.task_id=p.task_id AND s.version=p.source_submission_version
             AND NOT EXISTS (SELECT 1 FROM public.submissions later
               WHERE later.task_id=p.task_id AND later.version>s.version)
             AND NOT EXISTS (SELECT 1 FROM public.task_revision_preparations child
               WHERE child.predecessor_id=p.id)
         );
        $$;
        """
    )
