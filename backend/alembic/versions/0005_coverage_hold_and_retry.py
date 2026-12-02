"""Coverage-only not_evaluated hold and source-specific Operator checker retry."""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0005_coverage_hold_and_retry"
down_revision = "0004_human_review_foundation"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Install coverage-only not_evaluated routing custody and retry_source_kind."""
    # 1. Extend checker_retry_receipts with retry_source_kind and nullable failure_code.
    op.add_column(
        "checker_retry_receipts",
        sa.Column(
            "retry_source_kind",
            sa.String(length=32),
            nullable=False,
            server_default="infrastructure_failure",
        ),
    )
    op.alter_column(
        "checker_retry_receipts",
        "failure_code",
        existing_type=sa.String(length=100),
        nullable=True,
    )
    op.execute(
        """
        ALTER TABLE public.checker_retry_receipts
        ADD CONSTRAINT ck_checker_retry_receipts_source_kind CHECK (
            (retry_source_kind = 'infrastructure_failure' AND failure_code IS NOT NULL)
            OR (retry_source_kind = 'coverage_incomplete' AND failure_code IS NULL)
        )
        """
    )

    # 2. Update validate_checker_terminal_custody():
    #    coverage_incomplete without failed members -> 'not_evaluated' under BOTH review modes.
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.validate_checker_terminal_custody() RETURNS trigger
            LANGUAGE plpgsql
            AS $$
        DECLARE current_run checker_runs; result jsonb; members jsonb; expected_route text;
          passed integer; warning integer; failed integer; blocking integer; envelope jsonb; expected_members jsonb; actual_findings jsonb; expected_findings jsonb; coverage_incomplete boolean; human_review boolean; expected_execution_members jsonb; actual_execution_members jsonb;
        BEGIN
          SELECT * INTO current_run FROM checker_runs WHERE id=CASE WHEN TG_TABLE_NAME='checker_results'
            THEN (to_jsonb(NEW)->>'checker_run_id')::uuid ELSE NEW.id END;
          IF NOT FOUND THEN RAISE EXCEPTION 'checker run missing' USING ERRCODE='23514'; END IF;
          IF current_run.status IN ('queued','running') THEN
            IF EXISTS(SELECT 1 FROM checker_results WHERE checker_run_id=current_run.id) THEN
              RAISE EXCEPTION 'partial checker members cannot commit' USING ERRCODE='23514';
            END IF;
            IF NOT EXISTS(SELECT 1 FROM checker_submission_fences
              WHERE submission_id=current_run.submission_id AND current_run_id=current_run.id) THEN
              RAISE EXCEPTION 'checker run requires currentness custody' USING ERRCODE='23514';
            END IF;
            RETURN NULL;
          END IF;
          result := current_run.result_json::jsonb;
          IF result IS NULL OR current_run.result_digest IS NULL OR current_run.finalize_evidence_id IS NULL
            OR current_run.completed_at IS NULL OR current_run.outcome_source IS DISTINCT FROM 'auto_checker'
            OR result->>'outcome' IS DISTINCT FROM current_run.status
            OR result->>'request_id' IS DISTINCT FROM current_run.evaluation_request_id::text
            OR result->>'request_digest' IS DISTINCT FROM current_run.request_digest
            OR result->>'attempt_id' IS DISTINCT FROM current_run.id::text
            OR result->>'result_id' IS DISTINCT FROM current_run.result_id::text
            OR result->>'evaluation_generation' IS DISTINCT FROM current_run.evaluation_generation::text THEN
            RAISE EXCEPTION 'checker terminal identity incomplete' USING ERRCODE='23514';
          END IF;
          SELECT coalesce(jsonb_agg(jsonb_build_object(
            'schema_version','post_submit_structural_result','checker_id',checker_name,
            'definition_version',definition_version,'implementation_version',implementation_version,
            'status',status,'code',code,'failure_category',failure_category,'severity',severity,'counters',counters
          ) ORDER BY member_order), '[]'::jsonb),
            count(*) FILTER(WHERE status='passed'), count(*) FILTER(WHERE status='warning'),
            count(*) FILTER(WHERE status='failed')
          INTO members,passed,warning,failed FROM checker_results WHERE checker_run_id=current_run.id;

          IF result->>'schema_version' IS NOT DISTINCT FROM
            'workstream.selected_post_submit_result.v1'
            AND result->>'outcome'='completed' THEN
            SELECT coalesce(jsonb_agg(jsonb_build_object(
              'position',(entry.ordinality-1)::integer,
              'order',(entry.ordinality-1)::integer,
              'requirement_id',entry.item->>'requirement_id',
              'registry_entry_id',entry.item#>>'{registry,registry_entry_id}',
              'registry_entry_digest',entry.item#>>'{registry,entry_digest}',
              'result_registry_entry_id',entry.item#>>'{registry,registry_entry_id}',
              'result_registry_entry_digest',entry.item#>>'{registry,entry_digest}',
              'result_phase','post_submit',
              'platform_manifest_digest',entry.item#>>'{registry,image_digest}'
            ) ORDER BY entry.ordinality),'[]'::jsonb)
            INTO expected_execution_members
            FROM jsonb_array_elements(current_run.request_json::jsonb#>'{policy,entries}')
              WITH ORDINALITY entry(item,ordinality);
            SELECT coalesce(jsonb_agg(jsonb_build_object(
              'position',(actual.ordinality-1)::integer,
              'order',(actual.item->>'order')::integer,
              'requirement_id',actual.item->>'requirement_id',
              'registry_entry_id',actual.item->>'registry_entry_id',
              'registry_entry_digest',actual.item->>'registry_entry_digest',
              'result_registry_entry_id',actual.item#>>'{result,registry_entry_id}',
              'result_registry_entry_digest',actual.item#>>'{result,registry_entry_digest}',
              'result_phase',actual.item#>>'{result,phase}',
              'platform_manifest_digest',actual.item#>>'{isolation,platform_manifest_digest}'
            ) ORDER BY actual.ordinality),'[]'::jsonb)
            INTO actual_execution_members
            FROM jsonb_array_elements(result#>'{execution,external_members}')
              WITH ORDINALITY actual(item,ordinality);
            IF result#>>'{execution,policy_sha256}' IS DISTINCT FROM
                 current_run.request_json::jsonb#>>'{policy,policy_sha256}'
              OR (result#>>'{execution,required_external_count}')::integer IS DISTINCT FROM
                 jsonb_array_length(current_run.request_json::jsonb#>'{policy,entries}')
              OR actual_execution_members IS DISTINCT FROM expected_execution_members THEN
              RAISE EXCEPTION 'checker terminal selected policy differs'
                USING ERRCODE='23514';
            END IF;
            SELECT coalesce(jsonb_agg(jsonb_build_object(
              'schema_version','post_submit_structural_result',
              'checker_id',item->>'requirement_id',
              'definition_version',item#>>'{result,schema_version}',
              'implementation_version',item->>'registry_entry_digest',
              'status',item#>>'{result,verdict}',
              'code',CASE WHEN item#>>'{result,verdict}'='passed' THEN 'passed'
                ELSE coalesce(item#>>'{result,findings,0,code}','invalid_output') END,
              'failure_category',CASE WHEN item#>>'{result,verdict}'='passed'
                THEN 'none' ELSE 'submission_structure' END,
              'severity',CASE WHEN item#>>'{result,verdict}'='passed'
                THEN 'info' ELSE 'error' END,
              'counters','[]'::jsonb
            ) ORDER BY (item->>'order')::integer),'[]'::jsonb)
            INTO expected_members
            FROM jsonb_array_elements(result#>'{execution,external_members}') item;
            blocking := failed;
            IF members IS DISTINCT FROM expected_members
              OR current_run.passed_count IS DISTINCT FROM passed
              OR current_run.warning_count IS DISTINCT FROM warning
              OR current_run.failed_count IS DISTINCT FROM failed
              OR current_run.blocking_count IS DISTINCT FROM blocking THEN
              RAISE EXCEPTION 'checker terminal members differ' USING ERRCODE='23514';
            END IF;
            SELECT coalesce(jsonb_agg(jsonb_build_object(
              'member_id',f.checker_result_id::text,'member_order',f.member_order,
              'finding_order',f.finding_order,'check_id',f.check_id,'code',f.code,
              'level',f.level,'path',f.path,'line',f.line
            ) ORDER BY f.member_order,f.finding_order),'[]'::jsonb)
            INTO actual_findings FROM checker_result_findings f
            WHERE f.checker_run_id=current_run.id AND f.task_id=current_run.task_id
              AND f.submission_id=current_run.submission_id;
            SELECT coalesce(jsonb_agg(jsonb_build_object(
              'member_id',m.id::text,'member_order',(item->>'order')::integer,
              'finding_order',(finding.ordinality-1)::integer,
              'check_id',finding.value->>'check_id','code',finding.value->>'code',
              'level',finding.value->>'level','path',finding.value->>'path',
              'line',(finding.value->>'line')::integer
            ) ORDER BY (item->>'order')::integer,finding.ordinality),'[]'::jsonb)
            INTO expected_findings
            FROM jsonb_array_elements(result#>'{execution,external_members}') item
            CROSS JOIN LATERAL jsonb_array_elements(item#>'{result,findings}')
              WITH ORDINALITY finding(value,ordinality)
            LEFT JOIN checker_results m ON m.checker_run_id=current_run.id
              AND m.member_order=(item->>'order')::integer;
            IF actual_findings IS DISTINCT FROM expected_findings THEN
              RAISE EXCEPTION 'checker terminal findings differ' USING ERRCODE='23514';
            END IF;
          END IF;

          IF result->>'schema_version' IS DISTINCT FROM
            'workstream.selected_post_submit_result.v1' THEN
            RAISE EXCEPTION 'checker result schema unavailable' USING ERRCODE='23514';
          END IF;

          IF current_run.status='infrastructure_failed' THEN
            IF members <> '[]'::jsonb OR current_run.completion_event_id IS NOT NULL
              OR current_run.failure_code IS NULL OR current_run.failure_code NOT IN
                ('capacity_exceeded','deadline_exceeded','material_unavailable','implementation_unavailable','invalid_output')
              OR (current_run.failure_code='material_unavailable' AND current_run.material_custody IS NOT NULL)
              OR result->>'infrastructure_failure_code' IS DISTINCT FROM current_run.failure_code
              OR current_run.routing_recommendation IS DISTINCT FROM 'not_evaluated' THEN
              RAISE EXCEPTION 'checker infrastructure terminal shape invalid' USING ERRCODE='23514';
            END IF;
            RETURN NULL;
          END IF;
          SELECT EXISTS(SELECT 1 FROM jsonb_array_elements(result#>'{execution,external_members}') item CROSS JOIN LATERAL jsonb_array_elements(item#>'{result,findings}') finding WHERE finding->>'level'='coverage_incomplete') INTO coverage_incomplete;
          SELECT p.human_review_required INTO human_review FROM review_policies p WHERE p.project_id=current_run.project_id AND p.id=current_run.locked_review_policy_id AND p.policy_generation=current_run.locked_review_policy_generation AND p.policy_hash=current_run.locked_review_policy_hash;
          IF human_review IS NULL THEN RAISE EXCEPTION 'checker locked review policy missing' USING ERRCODE='23514'; END IF;
          -- Coverage-only inability holds at evaluation_pending (not_evaluated) under both modes.
          expected_route := CASE WHEN failed > 0 THEN 'needs_revision' WHEN coverage_incomplete THEN 'not_evaluated' ELSE 'allow_review' END;
          IF current_run.status IS DISTINCT FROM 'completed' OR current_run.routing_recommendation IS DISTINCT FROM expected_route
            OR current_run.failure_code IS NOT NULL OR result->>'infrastructure_failure_code' IS NOT NULL
            OR jsonb_array_length(members) IS DISTINCT FROM jsonb_array_length(current_run.request_json::jsonb #> '{policy,entries}')
            OR current_run.material_custody IS NULL
            OR current_run.material_custody->>'submission_id' IS DISTINCT FROM current_run.submission_id::text
            OR current_run.material_custody->>'submission_version' IS DISTINCT FROM current_run.submission_version::text
            OR current_run.material_custody->>'binding_id' IS DISTINCT FROM current_run.request_json::jsonb->>'binding_id'
            OR current_run.material_custody->>'content_id' IS DISTINCT FROM current_run.request_json::jsonb->>'content_id'
            OR current_run.material_custody->>'content_sha256' IS DISTINCT FROM current_run.request_json::jsonb->>'content_sha256'
            OR current_run.material_custody->>'byte_count' IS DISTINCT FROM current_run.request_json::jsonb->>'byte_count' THEN
            RAISE EXCEPTION 'checker completed custody or routing invalid' USING ERRCODE='23514';
          END IF;
          SELECT payload INTO envelope FROM outbox_events WHERE event_id=current_run.completion_event_id
            AND event_type='PostSubmissionEvaluationCompleted' AND event_version=1
            AND project_id=current_run.project_id AND aggregate_id=current_run.id AND aggregate_type='checker_run';
          IF NOT FOUND OR envelope->>'project_id' IS DISTINCT FROM current_run.project_id::text
            OR envelope->>'task_id' IS DISTINCT FROM current_run.task_id::text
            OR envelope->>'submission_id' IS DISTINCT FROM current_run.submission_id::text
            OR envelope#>>'{reference,request_id}' IS DISTINCT FROM current_run.evaluation_request_id::text
            OR envelope#>>'{reference,request_digest}' IS DISTINCT FROM current_run.request_digest
            OR envelope#>>'{reference,evaluation_generation}' IS DISTINCT FROM current_run.evaluation_generation::text
            OR envelope#>>'{reference,attempt_id}' IS DISTINCT FROM current_run.id::text
            OR envelope#>>'{reference,result_id}' IS DISTINCT FROM current_run.result_id::text
            OR envelope#>>'{reference,result_digest}' IS DISTINCT FROM current_run.result_digest
            OR envelope->>'routing_recommendation' IS DISTINCT FROM expected_route
            OR envelope->'output_binding_ids' IS DISTINCT FROM '[]'::jsonb
            OR envelope->>'execute_evidence_id' IS DISTINCT FROM current_run.execute_evidence_id::text
            OR envelope->>'finalize_evidence_id' IS DISTINCT FROM current_run.finalize_evidence_id::text THEN
            RAISE EXCEPTION 'checker completion event differs' USING ERRCODE='23514';
          END IF;
          RETURN NULL;
        END $$;
        """
    )

    # 3. Update checker_retry_receipt_valid() to validate both infrastructure_failure
    #    and completed coverage_incomplete holds.
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.checker_retry_receipt_valid(receipt_id uuid) RETURNS boolean
            LANGUAGE plpgsql
            SET search_path TO 'pg_catalog', 'public', 'pg_temp'
            AS $$
        DECLARE r public.checker_retry_receipts%ROWTYPE;
          source public.checker_runs%ROWTYPE; successor public.checker_runs%ROWTYPE;
          authority public.audit_events%ROWTYPE; initiation public.audit_events%ROWTYPE;
          request_event public.outbox_events%ROWTYPE; body jsonb; prepared jsonb;
          source_body jsonb; successor_body jsonb;
        BEGIN
          SELECT * INTO r FROM public.checker_retry_receipts WHERE id=receipt_id;
          IF NOT FOUND THEN RETURN false; END IF;
          SELECT * INTO source FROM public.checker_runs WHERE id=r.source_run_id;
          IF NOT FOUND THEN RETURN false; END IF;
          SELECT * INTO successor FROM public.checker_runs WHERE id=r.successor_run_id;
          IF NOT FOUND THEN RETURN false; END IF;
          SELECT * INTO authority FROM public.audit_events WHERE id=r.authorization_decision_id;
          IF NOT FOUND THEN RETURN false; END IF;
          SELECT * INTO initiation FROM public.audit_events WHERE id=r.audit_event_id;
          IF NOT FOUND THEN RETURN false; END IF;
          SELECT * INTO request_event FROM public.outbox_events WHERE event_id=r.event_id;
          IF NOT FOUND THEN RETURN false; END IF;
          body := r.resource_json::jsonb->'resource_context';
          prepared := body->'preparation';
          source_body := prepared->'source';
          successor_body := body->'successor';
          IF body IS NULL OR prepared IS NULL OR source_body IS NULL OR successor_body IS NULL
            OR r.resource_json::jsonb - 'resource_context' <> '{}'::jsonb
            OR body - ARRAY['resource_type','resource_id','project_id','identity_link_id','preparation','successor'] <> '{}'::jsonb
            OR prepared - ARRAY['actor_profile_id','request_key','reason','source'] <> '{}'::jsonb
            OR source_body - ARRAY['project_id','task_id','assignment_id','submission_id','submission_version','source_run_id','source_request_id','source_request_digest','source_result_id','source_result_digest','source_finalize_evidence_id','source_generation','retry_source_kind','failure_code'] <> '{}'::jsonb
            OR successor_body - ARRAY['request_id','request_digest','run_id','result_id','generation','event_id','audit_event_id'] <> '{}'::jsonb
            OR body->>'resource_type' IS DISTINCT FROM 'checker_run'
            OR body->>'resource_id' IS DISTINCT FROM r.source_run_id::text
            OR body->>'project_id' IS DISTINCT FROM r.project_id::text
            OR body->>'identity_link_id' IS DISTINCT FROM r.identity_link_id::text
            OR prepared->>'actor_profile_id' IS DISTINCT FROM r.actor_profile_id::text
            OR prepared->>'request_key' IS DISTINCT FROM r.request_key::text
            OR prepared->>'reason' IS DISTINCT FROM r.reason
            OR source_body->>'project_id' IS DISTINCT FROM r.project_id::text
            OR source_body->>'task_id' IS DISTINCT FROM r.task_id::text
            OR source_body->>'assignment_id' IS DISTINCT FROM r.assignment_id::text
            OR source_body->>'submission_id' IS DISTINCT FROM r.submission_id::text
            OR source_body->>'submission_version' IS DISTINCT FROM r.submission_version::text
            OR source_body->>'source_run_id' IS DISTINCT FROM r.source_run_id::text
            OR source_body->>'source_request_id' IS DISTINCT FROM r.source_request_id::text
            OR source_body->>'source_request_digest' IS DISTINCT FROM r.source_request_digest
            OR source_body->>'source_result_id' IS DISTINCT FROM r.source_result_id::text
            OR source_body->>'source_result_digest' IS DISTINCT FROM r.source_result_digest
            OR source_body->>'source_finalize_evidence_id' IS DISTINCT FROM r.source_finalize_evidence_id::text
            OR source_body->>'source_generation' IS DISTINCT FROM r.source_generation::text
            OR coalesce(source_body->>'retry_source_kind', 'infrastructure_failure') IS DISTINCT FROM r.retry_source_kind
            OR source_body->>'failure_code' IS DISTINCT FROM r.failure_code
            OR successor_body->>'request_id' IS DISTINCT FROM r.successor_request_id::text
            OR successor_body->>'request_digest' IS DISTINCT FROM r.successor_request_digest
            OR successor_body->>'run_id' IS DISTINCT FROM r.successor_run_id::text
            OR successor_body->>'result_id' IS DISTINCT FROM r.successor_result_id::text
            OR successor_body->>'generation' IS DISTINCT FROM r.successor_generation::text
            OR successor_body->>'event_id' IS DISTINCT FROM r.event_id::text
            OR successor_body->>'audit_event_id' IS DISTINCT FROM r.audit_event_id::text
          THEN RETURN false; END IF;
          IF r.retry_source_kind = 'infrastructure_failure' THEN
            IF source.status IS DISTINCT FROM 'infrastructure_failed'
              OR source.failure_code IS DISTINCT FROM r.failure_code
              OR r.failure_code IS NULL
              OR source.result_json::jsonb->>'outcome' IS DISTINCT FROM 'infrastructure_failed'
              OR source.result_json::jsonb->>'infrastructure_failure_code' IS DISTINCT FROM r.failure_code
              OR source.completion_event_id IS NOT NULL
            THEN RETURN false; END IF;
          ELSIF r.retry_source_kind = 'coverage_incomplete' THEN
            IF source.status IS DISTINCT FROM 'completed'
              OR source.routing_recommendation IS DISTINCT FROM 'not_evaluated'
              OR source.failure_code IS NOT NULL
              OR r.failure_code IS NOT NULL
              OR source.result_json::jsonb->>'outcome' IS DISTINCT FROM 'completed'
              OR source.completion_event_id IS NULL
              OR NOT public.checker_run_coverage_return(source.id)
            THEN RETURN false; END IF;
          ELSE
            RETURN false;
          END IF;
          IF source.project_id IS DISTINCT FROM r.project_id
            OR source.task_id IS DISTINCT FROM r.task_id
            OR source.submission_id IS DISTINCT FROM r.submission_id
            OR source.submission_version IS DISTINCT FROM r.submission_version
            OR source.evaluation_request_id IS DISTINCT FROM r.source_request_id
            OR source.request_digest IS DISTINCT FROM r.source_request_digest
            OR source.result_id IS DISTINCT FROM r.source_result_id
            OR source.result_digest IS DISTINCT FROM r.source_result_digest
            OR source.finalize_evidence_id IS DISTINCT FROM r.source_finalize_evidence_id
            OR source.evaluation_generation IS DISTINCT FROM r.source_generation
            OR source.request_json::jsonb->>'assignment_id' IS DISTINCT FROM r.assignment_id::text
            OR successor.status IS DISTINCT FROM 'queued'
            OR successor.project_id IS DISTINCT FROM r.project_id
            OR successor.task_id IS DISTINCT FROM r.task_id
            OR successor.submission_id IS DISTINCT FROM r.submission_id
            OR successor.submission_version IS DISTINCT FROM r.submission_version
            OR successor.evaluation_request_id IS DISTINCT FROM r.successor_request_id
            OR successor.request_digest IS DISTINCT FROM r.successor_request_digest
            OR successor.result_id IS DISTINCT FROM r.successor_result_id
            OR successor.evaluation_generation IS DISTINCT FROM r.successor_generation
            OR successor.supersedes_checker_run_id IS DISTINCT FROM source.id
            OR successor.request_json::jsonb - ARRAY['evaluation_request_id','evaluation_generation']
               IS DISTINCT FROM source.request_json::jsonb - ARRAY['evaluation_request_id','evaluation_generation']
            OR NOT EXISTS (SELECT 1 FROM public.checker_submission_fences f
                WHERE f.submission_id=r.submission_id AND f.current_run_id=successor.id)
          THEN RETURN false; END IF;
          IF authority.event_domain IS DISTINCT FROM 'authority'
            OR authority.event_type IS DISTINCT FROM 'SensitiveAuthorizationAllowed'
            OR authority.actor_ref_kind IS DISTINCT FROM 'actor_profile'
            OR authority.actor_id IS DISTINCT FROM r.actor_profile_id::text
            OR authority.action_id IS DISTINCT FROM 'operations.checker.retry'
            OR authority.permission_id IS DISTINCT FROM 'operations.checker.retry'
            OR authority.project_id IS DISTINCT FROM r.project_id
            OR authority.resource_type IS DISTINCT FROM 'checker_run'
            OR authority.resource_id IS DISTINCT FROM r.source_run_id::text
            OR authority.target_ref_kind IS DISTINCT FROM 'project'
            OR authority.target_ref_id IS DISTINCT FROM r.project_id::text
            OR authority.request_id IS DISTINCT FROM r.request_key
            OR authority.correlation_id IS DISTINCT FROM r.request_key
            OR authority.denial_code IS NOT NULL
            OR authority.after_facts::jsonb IS DISTINCT FROM jsonb_build_object(
                'allowed',true,'resource_context_digest',r.resource_digest)
            OR NOT EXISTS (SELECT 1 FROM public.actor_profiles p
                WHERE p.id=r.actor_profile_id AND p.actor_kind='human' AND p.status='active')
            OR NOT EXISTS (SELECT 1 FROM public.admin_role_grants g
                WHERE g.id::text=authority.matched_grant_id
                  AND g.target_actor_profile_id=r.actor_profile_id
                  AND g.role='operator' AND g.scope_type='system'
                  AND g.scope_project_id IS NULL AND g.status='active')
            OR NOT EXISTS (SELECT 1 FROM public.actor_identity_links link
                WHERE link.id=r.identity_link_id AND link.actor_profile_id=r.actor_profile_id
                  AND link.status='active')
          THEN RETURN false; END IF;
          IF initiation.event_domain IS DISTINCT FROM 'legacy_lifecycle'
            OR initiation.auth_source IS DISTINCT FROM 'local_lifecycle'
            OR initiation.entity_type IS DISTINCT FROM 'checker_run'
            OR initiation.entity_id IS DISTINCT FROM r.successor_run_id
            OR initiation.event_type IS DISTINCT FROM 'CheckerRetryRequested'
            OR initiation.actor_id IS DISTINCT FROM r.actor_profile_id::text
            OR initiation.reason IS DISTINCT FROM 'lifecycle_fact_recorded'
            OR initiation.event_payload::jsonb IS DISTINCT FROM jsonb_build_object(
                'references', jsonb_build_object(
                    'project_id',r.project_id::text,'task_id',r.task_id::text,
                    'assignment_id',r.assignment_id::text,'submission_id',r.submission_id::text,
                    'checker_run_id',r.successor_run_id::text,
                    'source_checker_run_id',r.source_run_id::text,
                    'authorization_decision_id',r.authorization_decision_id::text,
                    'outbox_event_id',r.event_id::text),
                'operator_reason',r.reason,
                'authorization_resource_digest',r.resource_digest)
          THEN RETURN false; END IF;
          IF request_event.event_type IS DISTINCT FROM 'PostSubmissionEvaluationRequested'
            OR request_event.event_version IS DISTINCT FROM 1
            OR request_event.producer IS DISTINCT FROM 'workstream'
            OR request_event.aggregate_type IS DISTINCT FROM 'submission'
            OR request_event.project_id IS DISTINCT FROM r.project_id
            OR request_event.aggregate_id IS DISTINCT FROM r.submission_id
            OR request_event.correlation_id IS DISTINCT FROM r.source_run_id::text
            OR request_event.causation_event_id IS NOT NULL
            OR request_event.idempotency_key IS DISTINCT FROM 'checker-retry:' || r.source_run_id::text
            OR request_event.payload_digest IS DISTINCT FROM 'sha256:' || encode(sha256(convert_to(
                public.project_guide_projection_canonical_json(request_event.payload), 'UTF8')), 'hex')
            OR request_event.payload::jsonb IS DISTINCT FROM jsonb_build_object(
                'project_id',r.project_id::text,'task_id',r.task_id::text,
                'submission_id',r.submission_id::text,'submission_version',r.submission_version,
                'request_id',r.successor_request_id::text,'request_digest',r.successor_request_digest,
                'evaluation_generation',r.successor_generation,'attempt_id',r.successor_run_id::text,
                'result_id',r.successor_result_id::text,'source_run_id',r.source_run_id::text,
                'source_result_digest',r.source_result_digest,'retry_receipt_id',r.id::text)
          THEN RETURN false; END IF;
          RETURN true;
        END $$;
        """
    )

    # 4. Require Operator retry receipt when superseding a completed coverage-only hold too.
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.require_checker_failed_supersession_receipt() RETURNS trigger
            LANGUAGE plpgsql
            SET search_path TO 'pg_catalog', 'public', 'pg_temp'
            AS $$
        DECLARE prior public.checker_runs%ROWTYPE; successor public.checker_runs%ROWTYPE; receipt_id uuid;
        BEGIN
          IF TG_OP <> 'UPDATE' THEN RETURN NULL; END IF;
          SELECT * INTO prior FROM public.checker_runs WHERE id=OLD.current_run_id;
          SELECT * INTO successor FROM public.checker_runs WHERE id=NEW.current_run_id;
          IF successor.retry_abandonment_event_id IS NOT NULL THEN
            IF NOT public.checker_post_submit_abandonment_valid(prior,successor) THEN
              RAISE EXCEPTION 'checker abandonment requires the exact expired invocation and Operator cause' USING ERRCODE='23514';
            END IF;
            RETURN NULL;
          END IF;
          IF successor.retry_delivery_event_id IS NOT NULL THEN
            IF prior.status IS DISTINCT FROM 'infrastructure_failed'
              OR prior.completed_at IS NULL OR prior.completion_event_id IS NOT NULL
              OR prior.routing_recommendation IS DISTINCT FROM 'not_evaluated'
              OR prior.failure_code IS NULL OR prior.failure_code NOT IN ('capacity_exceeded','deadline_exceeded',
                  'material_unavailable','implementation_unavailable','invalid_output')
              OR prior.evaluation_generation NOT BETWEEN 1 AND 4
              OR successor.supersedes_checker_run_id IS DISTINCT FROM prior.id
              OR successor.evaluation_generation IS DISTINCT FROM prior.evaluation_generation+1
              OR successor.request_json::jsonb - ARRAY['evaluation_request_id','evaluation_generation']
                   IS DISTINCT FROM prior.request_json::jsonb - ARRAY['evaluation_request_id','evaluation_generation']
              OR NOT public.checker_post_submit_receipt_valid(prior,'finalize',false)
              OR NOT EXISTS (
                SELECT 1 FROM public.outbox_events e
                WHERE e.event_id=successor.retry_delivery_event_id
                  AND e.event_type='PostSubmissionEvaluationRequested' AND e.event_version=1
                  AND e.producer='workstream' AND e.aggregate_type='submission'
                  AND e.project_id=successor.project_id AND e.aggregate_id=successor.submission_id
                  AND e.correlation_id=prior.id::text AND e.causation_event_id IS NULL
                  AND e.idempotency_key='checker-auto-retry:'||prior.id::text
                  AND e.delivery_state='pending'
                  AND e.not_before_at=prior.completed_at + CASE prior.evaluation_generation
                    WHEN 1 THEN interval '5 seconds' WHEN 2 THEN interval '10 seconds'
                    WHEN 3 THEN interval '20 seconds' WHEN 4 THEN interval '40 seconds' END
                  AND e.payload::jsonb=jsonb_build_object(
                    'project_id',successor.project_id,'task_id',successor.task_id,
                    'submission_id',successor.submission_id,'submission_version',successor.submission_version,
                    'request_id',successor.evaluation_request_id,'request_digest',successor.request_digest,
                    'evaluation_generation',successor.evaluation_generation,'attempt_id',successor.id,
                    'result_id',successor.result_id,'source_run_id',prior.id,
                    'source_result_digest',prior.result_digest,'source_finalize_evidence_id',prior.finalize_evidence_id
                  )
              ) THEN
              RAISE EXCEPTION 'automatic checker retry requires exact terminal service custody' USING ERRCODE='23514';
            END IF;
            RETURN NULL;
          END IF;
          IF prior.status = 'infrastructure_failed'
             OR (prior.status = 'completed' AND prior.routing_recommendation = 'not_evaluated') THEN
            SELECT id INTO receipt_id FROM public.checker_retry_receipts
              WHERE source_run_id=OLD.current_run_id AND successor_run_id=NEW.current_run_id;
            IF receipt_id IS NULL OR NOT public.checker_retry_receipt_valid(receipt_id) THEN
              RAISE EXCEPTION 'terminal checker retry requires Operator receipt' USING ERRCODE='23514';
            END IF;
          END IF;
          RETURN NULL;
        END $$;
        """
    )


def downgrade() -> None:
    """Revert HR-B coverage hold and retry_source_kind changes cleanly to 0004."""
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM public.checker_retry_receipts WHERE retry_source_kind <> 'infrastructure_failed')
               OR EXISTS (
                   SELECT 1 FROM public.checker_runs
                   WHERE status = 'coverage_hold' OR routing_recommendation = 'coverage_hold'
               ) THEN
                RAISE EXCEPTION 'cannot downgrade 0005_coverage_hold_and_retry while coverage_hold rows exist'
                    USING ERRCODE = '23514';
            END IF;
        END $$;
        """
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.require_checker_failed_supersession_receipt() RETURNS trigger
            LANGUAGE plpgsql
            SET search_path TO 'pg_catalog', 'public', 'pg_temp'
            AS $$
        DECLARE prior public.checker_runs%ROWTYPE; successor public.checker_runs%ROWTYPE; receipt_id uuid;
        BEGIN
          IF TG_OP <> 'UPDATE' THEN RETURN NULL; END IF;
          SELECT * INTO prior FROM public.checker_runs WHERE id=OLD.current_run_id;
          SELECT * INTO successor FROM public.checker_runs WHERE id=NEW.current_run_id;
          IF successor.retry_abandonment_event_id IS NOT NULL THEN
            IF NOT public.checker_post_submit_abandonment_valid(prior,successor) THEN
              RAISE EXCEPTION 'checker abandonment requires the exact expired invocation and Operator cause' USING ERRCODE='23514';
            END IF;
            RETURN NULL;
          END IF;
          IF successor.retry_delivery_event_id IS NOT NULL THEN
            IF prior.status IS DISTINCT FROM 'infrastructure_failed'
              OR prior.completed_at IS NULL OR prior.completion_event_id IS NOT NULL
              OR prior.routing_recommendation IS DISTINCT FROM 'not_evaluated'
              OR prior.failure_code IS NULL OR prior.failure_code NOT IN ('capacity_exceeded','deadline_exceeded',
                  'material_unavailable','implementation_unavailable','invalid_output')
              OR prior.evaluation_generation NOT BETWEEN 1 AND 4
              OR successor.supersedes_checker_run_id IS DISTINCT FROM prior.id
              OR successor.evaluation_generation IS DISTINCT FROM prior.evaluation_generation+1
              OR successor.request_json::jsonb - ARRAY['evaluation_request_id','evaluation_generation']
                   IS DISTINCT FROM prior.request_json::jsonb - ARRAY['evaluation_request_id','evaluation_generation']
              OR NOT public.checker_post_submit_receipt_valid(prior,'finalize',false)
              OR NOT EXISTS (
                SELECT 1 FROM public.outbox_events e
                WHERE e.event_id=successor.retry_delivery_event_id
                  AND e.event_type='PostSubmissionEvaluationRequested' AND e.event_version=1
                  AND e.producer='workstream' AND e.aggregate_type='submission'
                  AND e.project_id=successor.project_id AND e.aggregate_id=successor.submission_id
                  AND e.correlation_id=prior.id::text AND e.causation_event_id IS NULL
                  AND e.idempotency_key='checker-auto-retry:'||prior.id::text
                  AND e.delivery_state='pending'
                  AND e.not_before_at=prior.completed_at + CASE prior.evaluation_generation
                    WHEN 1 THEN interval '5 seconds' WHEN 2 THEN interval '10 seconds'
                    WHEN 3 THEN interval '20 seconds' WHEN 4 THEN interval '40 seconds' END
                  AND e.payload::jsonb=jsonb_build_object(
                    'project_id',successor.project_id,'task_id',successor.task_id,
                    'submission_id',successor.submission_id,'submission_version',successor.submission_version,
                    'request_id',successor.evaluation_request_id,'request_digest',successor.request_digest,
                    'evaluation_generation',successor.evaluation_generation,'attempt_id',successor.id,
                    'result_id',successor.result_id,'source_run_id',prior.id,
                    'source_result_digest',prior.result_digest,'source_finalize_evidence_id',prior.finalize_evidence_id
                  )
              ) THEN
              RAISE EXCEPTION 'automatic checker retry requires exact terminal service custody' USING ERRCODE='23514';
            END IF;
            RETURN NULL;
          END IF;
          IF prior.status IS DISTINCT FROM 'infrastructure_failed' THEN RETURN NULL; END IF;
          SELECT id INTO receipt_id FROM public.checker_retry_receipts
            WHERE source_run_id=OLD.current_run_id AND successor_run_id=NEW.current_run_id;
          IF receipt_id IS NULL OR NOT public.checker_retry_receipt_valid(receipt_id) THEN
            RAISE EXCEPTION 'terminal checker infrastructure retry requires Operator receipt' USING ERRCODE='23514';
          END IF;
          RETURN NULL;
        END $$;
        """
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.checker_retry_receipt_valid(receipt_id uuid) RETURNS boolean
            LANGUAGE plpgsql
            SET search_path TO 'pg_catalog', 'public', 'pg_temp'
            AS $$
        DECLARE r public.checker_retry_receipts%ROWTYPE;
          source public.checker_runs%ROWTYPE; successor public.checker_runs%ROWTYPE;
          authority public.audit_events%ROWTYPE; initiation public.audit_events%ROWTYPE;
          request_event public.outbox_events%ROWTYPE; body jsonb; prepared jsonb;
          source_body jsonb; successor_body jsonb;
        BEGIN
          SELECT * INTO r FROM public.checker_retry_receipts WHERE id=receipt_id;
          IF NOT FOUND THEN RETURN false; END IF;
          SELECT * INTO source FROM public.checker_runs WHERE id=r.source_run_id;
          IF NOT FOUND THEN RETURN false; END IF;
          SELECT * INTO successor FROM public.checker_runs WHERE id=r.successor_run_id;
          IF NOT FOUND THEN RETURN false; END IF;
          SELECT * INTO authority FROM public.audit_events WHERE id=r.authorization_decision_id;
          IF NOT FOUND THEN RETURN false; END IF;
          SELECT * INTO initiation FROM public.audit_events WHERE id=r.audit_event_id;
          IF NOT FOUND THEN RETURN false; END IF;
          SELECT * INTO request_event FROM public.outbox_events WHERE event_id=r.event_id;
          IF NOT FOUND THEN RETURN false; END IF;
          body := r.resource_json::jsonb->'resource_context';
          prepared := body->'preparation';
          source_body := prepared->'source';
          successor_body := body->'successor';
          IF body IS NULL OR prepared IS NULL OR source_body IS NULL OR successor_body IS NULL
            OR r.resource_json::jsonb - 'resource_context' <> '{}'::jsonb
            OR body - ARRAY['resource_type','resource_id','project_id','identity_link_id','preparation','successor'] <> '{}'::jsonb
            OR prepared - ARRAY['actor_profile_id','request_key','reason','source'] <> '{}'::jsonb
            OR source_body - ARRAY['project_id','task_id','assignment_id','submission_id','submission_version','source_run_id','source_request_id','source_request_digest','source_result_id','source_result_digest','source_finalize_evidence_id','source_generation','failure_code'] <> '{}'::jsonb
            OR successor_body - ARRAY['request_id','request_digest','run_id','result_id','generation','event_id','audit_event_id'] <> '{}'::jsonb
            OR body->>'resource_type' IS DISTINCT FROM 'checker_run'
            OR body->>'resource_id' IS DISTINCT FROM r.source_run_id::text
            OR body->>'project_id' IS DISTINCT FROM r.project_id::text
            OR body->>'identity_link_id' IS DISTINCT FROM r.identity_link_id::text
            OR prepared->>'actor_profile_id' IS DISTINCT FROM r.actor_profile_id::text
            OR prepared->>'request_key' IS DISTINCT FROM r.request_key::text
            OR prepared->>'reason' IS DISTINCT FROM r.reason
            OR source_body->>'project_id' IS DISTINCT FROM r.project_id::text
            OR source_body->>'task_id' IS DISTINCT FROM r.task_id::text
            OR source_body->>'assignment_id' IS DISTINCT FROM r.assignment_id::text
            OR source_body->>'submission_id' IS DISTINCT FROM r.submission_id::text
            OR source_body->>'submission_version' IS DISTINCT FROM r.submission_version::text
            OR source_body->>'source_run_id' IS DISTINCT FROM r.source_run_id::text
            OR source_body->>'source_request_id' IS DISTINCT FROM r.source_request_id::text
            OR source_body->>'source_request_digest' IS DISTINCT FROM r.source_request_digest
            OR source_body->>'source_result_id' IS DISTINCT FROM r.source_result_id::text
            OR source_body->>'source_result_digest' IS DISTINCT FROM r.source_result_digest
            OR source_body->>'source_finalize_evidence_id' IS DISTINCT FROM r.source_finalize_evidence_id::text
            OR source_body->>'source_generation' IS DISTINCT FROM r.source_generation::text
            OR source_body->>'failure_code' IS DISTINCT FROM r.failure_code
            OR successor_body->>'request_id' IS DISTINCT FROM r.successor_request_id::text
            OR successor_body->>'request_digest' IS DISTINCT FROM r.successor_request_digest
            OR successor_body->>'run_id' IS DISTINCT FROM r.successor_run_id::text
            OR successor_body->>'result_id' IS DISTINCT FROM r.successor_result_id::text
            OR successor_body->>'generation' IS DISTINCT FROM r.successor_generation::text
            OR successor_body->>'event_id' IS DISTINCT FROM r.event_id::text
            OR successor_body->>'audit_event_id' IS DISTINCT FROM r.audit_event_id::text
          THEN RETURN false; END IF;
          IF source.status IS DISTINCT FROM 'infrastructure_failed'
            OR source.project_id IS DISTINCT FROM r.project_id
            OR source.task_id IS DISTINCT FROM r.task_id
            OR source.submission_id IS DISTINCT FROM r.submission_id
            OR source.submission_version IS DISTINCT FROM r.submission_version
            OR source.evaluation_request_id IS DISTINCT FROM r.source_request_id
            OR source.request_digest IS DISTINCT FROM r.source_request_digest
            OR source.result_id IS DISTINCT FROM r.source_result_id
            OR source.result_digest IS DISTINCT FROM r.source_result_digest
            OR source.finalize_evidence_id IS DISTINCT FROM r.source_finalize_evidence_id
            OR source.evaluation_generation IS DISTINCT FROM r.source_generation
            OR source.failure_code IS DISTINCT FROM r.failure_code
            OR source.result_json::jsonb->>'outcome' IS DISTINCT FROM 'infrastructure_failed'
            OR source.result_json::jsonb->>'infrastructure_failure_code' IS DISTINCT FROM r.failure_code
            OR source.completion_event_id IS NOT NULL
            OR source.request_json::jsonb->>'assignment_id' IS DISTINCT FROM r.assignment_id::text
            OR successor.status IS DISTINCT FROM 'queued'
            OR successor.project_id IS DISTINCT FROM r.project_id
            OR successor.task_id IS DISTINCT FROM r.task_id
            OR successor.submission_id IS DISTINCT FROM r.submission_id
            OR successor.submission_version IS DISTINCT FROM r.submission_version
            OR successor.evaluation_request_id IS DISTINCT FROM r.successor_request_id
            OR successor.request_digest IS DISTINCT FROM r.successor_request_digest
            OR successor.result_id IS DISTINCT FROM r.successor_result_id
            OR successor.evaluation_generation IS DISTINCT FROM r.successor_generation
            OR successor.supersedes_checker_run_id IS DISTINCT FROM source.id
            OR successor.request_json::jsonb - ARRAY['evaluation_request_id','evaluation_generation']
               IS DISTINCT FROM source.request_json::jsonb - ARRAY['evaluation_request_id','evaluation_generation']
            OR NOT EXISTS (SELECT 1 FROM public.checker_submission_fences f
                WHERE f.submission_id=r.submission_id AND f.current_run_id=successor.id)
          THEN RETURN false; END IF;
          IF authority.event_domain IS DISTINCT FROM 'authority'
            OR authority.event_type IS DISTINCT FROM 'SensitiveAuthorizationAllowed'
            OR authority.actor_ref_kind IS DISTINCT FROM 'actor_profile'
            OR authority.actor_id IS DISTINCT FROM r.actor_profile_id::text
            OR authority.action_id IS DISTINCT FROM 'operations.checker.retry'
            OR authority.permission_id IS DISTINCT FROM 'operations.checker.retry'
            OR authority.project_id IS DISTINCT FROM r.project_id
            OR authority.resource_type IS DISTINCT FROM 'checker_run'
            OR authority.resource_id IS DISTINCT FROM r.source_run_id::text
            OR authority.target_ref_kind IS DISTINCT FROM 'project'
            OR authority.target_ref_id IS DISTINCT FROM r.project_id::text
            OR authority.request_id IS DISTINCT FROM r.request_key
            OR authority.correlation_id IS DISTINCT FROM r.request_key
            OR authority.denial_code IS NOT NULL
            OR authority.after_facts::jsonb IS DISTINCT FROM jsonb_build_object(
                'allowed',true,'resource_context_digest',r.resource_digest)
            OR NOT EXISTS (SELECT 1 FROM public.actor_profiles p
                WHERE p.id=r.actor_profile_id AND p.actor_kind='human' AND p.status='active')
            OR NOT EXISTS (SELECT 1 FROM public.admin_role_grants g
                WHERE g.id::text=authority.matched_grant_id
                  AND g.target_actor_profile_id=r.actor_profile_id
                  AND g.role='operator' AND g.scope_type='system'
                  AND g.scope_project_id IS NULL AND g.status='active')
            OR NOT EXISTS (SELECT 1 FROM public.actor_identity_links link
                WHERE link.id=r.identity_link_id AND link.actor_profile_id=r.actor_profile_id
                  AND link.status='active')
          THEN RETURN false; END IF;
          IF initiation.event_domain IS DISTINCT FROM 'legacy_lifecycle'
            OR initiation.auth_source IS DISTINCT FROM 'local_lifecycle'
            OR initiation.entity_type IS DISTINCT FROM 'checker_run'
            OR initiation.entity_id IS DISTINCT FROM r.successor_run_id
            OR initiation.event_type IS DISTINCT FROM 'CheckerRetryRequested'
            OR initiation.actor_id IS DISTINCT FROM r.actor_profile_id::text
            OR initiation.reason IS DISTINCT FROM 'lifecycle_fact_recorded'
            OR initiation.event_payload::jsonb IS DISTINCT FROM jsonb_build_object(
                'references', jsonb_build_object(
                    'project_id',r.project_id::text,'task_id',r.task_id::text,
                    'assignment_id',r.assignment_id::text,'submission_id',r.submission_id::text,
                    'checker_run_id',r.successor_run_id::text,
                    'source_checker_run_id',r.source_run_id::text,
                    'authorization_decision_id',r.authorization_decision_id::text,
                    'outbox_event_id',r.event_id::text),
                'operator_reason',r.reason,
                'authorization_resource_digest',r.resource_digest)
          THEN RETURN false; END IF;
          IF request_event.event_type IS DISTINCT FROM 'PostSubmissionEvaluationRequested'
            OR request_event.event_version IS DISTINCT FROM 1
            OR request_event.producer IS DISTINCT FROM 'workstream'
            OR request_event.aggregate_type IS DISTINCT FROM 'submission'
            OR request_event.project_id IS DISTINCT FROM r.project_id
            OR request_event.aggregate_id IS DISTINCT FROM r.submission_id
            OR request_event.correlation_id IS DISTINCT FROM r.source_run_id::text
            OR request_event.causation_event_id IS NOT NULL
            OR request_event.idempotency_key IS DISTINCT FROM 'checker-retry:' || r.source_run_id::text
            OR request_event.payload_digest IS DISTINCT FROM 'sha256:' || encode(sha256(convert_to(
                public.project_guide_projection_canonical_json(request_event.payload), 'UTF8')), 'hex')
            OR request_event.payload::jsonb IS DISTINCT FROM jsonb_build_object(
                'project_id',r.project_id::text,'task_id',r.task_id::text,
                'submission_id',r.submission_id::text,'submission_version',r.submission_version,
                'request_id',r.successor_request_id::text,'request_digest',r.successor_request_digest,
                'evaluation_generation',r.successor_generation,'attempt_id',r.successor_run_id::text,
                'result_id',r.successor_result_id::text,'source_run_id',r.source_run_id::text,
                'source_result_digest',r.source_result_digest,'retry_receipt_id',r.id::text)
          THEN RETURN false; END IF;
          RETURN true;
        END $$;
        """
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.validate_checker_terminal_custody() RETURNS trigger
            LANGUAGE plpgsql
            AS $$
        DECLARE current_run checker_runs; result jsonb; members jsonb; expected_route text;
          passed integer; warning integer; failed integer; blocking integer; envelope jsonb; expected_members jsonb; actual_findings jsonb; expected_findings jsonb; coverage_incomplete boolean; human_review boolean; expected_execution_members jsonb; actual_execution_members jsonb;
        BEGIN
          SELECT * INTO current_run FROM checker_runs WHERE id=CASE WHEN TG_TABLE_NAME='checker_results'
            THEN (to_jsonb(NEW)->>'checker_run_id')::uuid ELSE NEW.id END;
          IF NOT FOUND THEN RAISE EXCEPTION 'checker run missing' USING ERRCODE='23514'; END IF;
          IF current_run.status IN ('queued','running') THEN
            IF EXISTS(SELECT 1 FROM checker_results WHERE checker_run_id=current_run.id) THEN
              RAISE EXCEPTION 'partial checker members cannot commit' USING ERRCODE='23514';
            END IF;
            IF NOT EXISTS(SELECT 1 FROM checker_submission_fences
              WHERE submission_id=current_run.submission_id AND current_run_id=current_run.id) THEN
              RAISE EXCEPTION 'checker run requires currentness custody' USING ERRCODE='23514';
            END IF;
            RETURN NULL;
          END IF;
          result := current_run.result_json::jsonb;
          IF result IS NULL OR current_run.result_digest IS NULL OR current_run.finalize_evidence_id IS NULL
            OR current_run.completed_at IS NULL OR current_run.outcome_source IS DISTINCT FROM 'auto_checker'
            OR result->>'outcome' IS DISTINCT FROM current_run.status
            OR result->>'request_id' IS DISTINCT FROM current_run.evaluation_request_id::text
            OR result->>'request_digest' IS DISTINCT FROM current_run.request_digest
            OR result->>'attempt_id' IS DISTINCT FROM current_run.id::text
            OR result->>'result_id' IS DISTINCT FROM current_run.result_id::text
            OR result->>'evaluation_generation' IS DISTINCT FROM current_run.evaluation_generation::text THEN
            RAISE EXCEPTION 'checker terminal identity incomplete' USING ERRCODE='23514';
          END IF;
          SELECT coalesce(jsonb_agg(jsonb_build_object(
            'schema_version','post_submit_structural_result','checker_id',checker_name,
            'definition_version',definition_version,'implementation_version',implementation_version,
            'status',status,'code',code,'failure_category',failure_category,'severity',severity,'counters',counters
          ) ORDER BY member_order), '[]'::jsonb),
            count(*) FILTER(WHERE status='passed'), count(*) FILTER(WHERE status='warning'),
            count(*) FILTER(WHERE status='failed')
          INTO members,passed,warning,failed FROM checker_results WHERE checker_run_id=current_run.id;

          IF result->>'schema_version' IS NOT DISTINCT FROM
            'workstream.selected_post_submit_result.v1'
            AND result->>'outcome'='completed' THEN
            SELECT coalesce(jsonb_agg(jsonb_build_object(
              'position',(entry.ordinality-1)::integer,
              'order',(entry.ordinality-1)::integer,
              'requirement_id',entry.item->>'requirement_id',
              'registry_entry_id',entry.item#>>'{registry,registry_entry_id}',
              'registry_entry_digest',entry.item#>>'{registry,entry_digest}',
              'result_registry_entry_id',entry.item#>>'{registry,registry_entry_id}',
              'result_registry_entry_digest',entry.item#>>'{registry,entry_digest}',
              'result_phase','post_submit',
              'platform_manifest_digest',entry.item#>>'{registry,image_digest}'
            ) ORDER BY entry.ordinality),'[]'::jsonb)
            INTO expected_execution_members
            FROM jsonb_array_elements(current_run.request_json::jsonb#>'{policy,entries}')
              WITH ORDINALITY entry(item,ordinality);
            SELECT coalesce(jsonb_agg(jsonb_build_object(
              'position',(actual.ordinality-1)::integer,
              'order',(actual.item->>'order')::integer,
              'requirement_id',actual.item->>'requirement_id',
              'registry_entry_id',actual.item->>'registry_entry_id',
              'registry_entry_digest',actual.item->>'registry_entry_digest',
              'result_registry_entry_id',actual.item#>>'{result,registry_entry_id}',
              'result_registry_entry_digest',actual.item#>>'{result,registry_entry_digest}',
              'result_phase',actual.item#>>'{result,phase}',
              'platform_manifest_digest',actual.item#>>'{isolation,platform_manifest_digest}'
            ) ORDER BY actual.ordinality),'[]'::jsonb)
            INTO actual_execution_members
            FROM jsonb_array_elements(result#>'{execution,external_members}')
              WITH ORDINALITY actual(item,ordinality);
            IF result#>>'{execution,policy_sha256}' IS DISTINCT FROM
                 current_run.request_json::jsonb#>>'{policy,policy_sha256}'
              OR (result#>>'{execution,required_external_count}')::integer IS DISTINCT FROM
                 jsonb_array_length(current_run.request_json::jsonb#>'{policy,entries}')
              OR actual_execution_members IS DISTINCT FROM expected_execution_members THEN
              RAISE EXCEPTION 'checker terminal selected policy differs'
                USING ERRCODE='23514';
            END IF;
            SELECT coalesce(jsonb_agg(jsonb_build_object(
              'schema_version','post_submit_structural_result',
              'checker_id',item->>'requirement_id',
              'definition_version',item#>>'{result,schema_version}',
              'implementation_version',item->>'registry_entry_digest',
              'status',item#>>'{result,verdict}',
              'code',CASE WHEN item#>>'{result,verdict}'='passed' THEN 'passed'
                ELSE coalesce(item#>>'{result,findings,0,code}','invalid_output') END,
              'failure_category',CASE WHEN item#>>'{result,verdict}'='passed'
                THEN 'none' ELSE 'submission_structure' END,
              'severity',CASE WHEN item#>>'{result,verdict}'='passed'
                THEN 'info' ELSE 'error' END,
              'counters','[]'::jsonb
            ) ORDER BY (item->>'order')::integer),'[]'::jsonb)
            INTO expected_members
            FROM jsonb_array_elements(result#>'{execution,external_members}') item;
            blocking := failed;
            IF members IS DISTINCT FROM expected_members
              OR current_run.passed_count IS DISTINCT FROM passed
              OR current_run.warning_count IS DISTINCT FROM warning
              OR current_run.failed_count IS DISTINCT FROM failed
              OR current_run.blocking_count IS DISTINCT FROM blocking THEN
              RAISE EXCEPTION 'checker terminal members differ' USING ERRCODE='23514';
            END IF;
            SELECT coalesce(jsonb_agg(jsonb_build_object(
              'member_id',f.checker_result_id::text,'member_order',f.member_order,
              'finding_order',f.finding_order,'check_id',f.check_id,'code',f.code,
              'level',f.level,'path',f.path,'line',f.line
            ) ORDER BY f.member_order,f.finding_order),'[]'::jsonb)
            INTO actual_findings FROM checker_result_findings f
            WHERE f.checker_run_id=current_run.id AND f.task_id=current_run.task_id
              AND f.submission_id=current_run.submission_id;
            SELECT coalesce(jsonb_agg(jsonb_build_object(
              'member_id',m.id::text,'member_order',(item->>'order')::integer,
              'finding_order',(finding.ordinality-1)::integer,
              'check_id',finding.value->>'check_id','code',finding.value->>'code',
              'level',finding.value->>'level','path',finding.value->>'path',
              'line',(finding.value->>'line')::integer
            ) ORDER BY (item->>'order')::integer,finding.ordinality),'[]'::jsonb)
            INTO expected_findings
            FROM jsonb_array_elements(result#>'{execution,external_members}') item
            CROSS JOIN LATERAL jsonb_array_elements(item#>'{result,findings}')
              WITH ORDINALITY finding(value,ordinality)
            LEFT JOIN checker_results m ON m.checker_run_id=current_run.id
              AND m.member_order=(item->>'order')::integer;
            IF actual_findings IS DISTINCT FROM expected_findings THEN
              RAISE EXCEPTION 'checker terminal findings differ' USING ERRCODE='23514';
            END IF;
          END IF;

          IF result->>'schema_version' IS DISTINCT FROM
            'workstream.selected_post_submit_result.v1' THEN
            RAISE EXCEPTION 'checker result schema unavailable' USING ERRCODE='23514';
          END IF;

          IF current_run.status='infrastructure_failed' THEN
            IF members <> '[]'::jsonb OR current_run.completion_event_id IS NOT NULL
              OR current_run.failure_code IS NULL OR current_run.failure_code NOT IN
                ('capacity_exceeded','deadline_exceeded','material_unavailable','implementation_unavailable','invalid_output')
              OR (current_run.failure_code='material_unavailable' AND current_run.material_custody IS NOT NULL)
              OR result->>'infrastructure_failure_code' IS DISTINCT FROM current_run.failure_code
              OR current_run.routing_recommendation IS DISTINCT FROM 'not_evaluated' THEN
              RAISE EXCEPTION 'checker infrastructure terminal shape invalid' USING ERRCODE='23514';
            END IF;
            RETURN NULL;
          END IF;
          SELECT EXISTS(SELECT 1 FROM jsonb_array_elements(result#>'{execution,external_members}') item CROSS JOIN LATERAL jsonb_array_elements(item#>'{result,findings}') finding WHERE finding->>'level'='coverage_incomplete') INTO coverage_incomplete;
          SELECT p.human_review_required INTO human_review FROM review_policies p WHERE p.project_id=current_run.project_id AND p.id=current_run.locked_review_policy_id AND p.policy_generation=current_run.locked_review_policy_generation AND p.policy_hash=current_run.locked_review_policy_hash;
          IF human_review IS NULL THEN RAISE EXCEPTION 'checker locked review policy missing' USING ERRCODE='23514'; END IF;
          expected_route := CASE WHEN failed>0 OR (coverage_incomplete AND NOT human_review) THEN 'needs_revision' ELSE 'allow_review' END;
          IF current_run.status IS DISTINCT FROM 'completed' OR current_run.routing_recommendation IS DISTINCT FROM expected_route
            OR current_run.failure_code IS NOT NULL OR result->>'infrastructure_failure_code' IS NOT NULL
            OR jsonb_array_length(members) IS DISTINCT FROM jsonb_array_length(current_run.request_json::jsonb #> '{policy,entries}')
            OR current_run.material_custody IS NULL
            OR current_run.material_custody->>'submission_id' IS DISTINCT FROM current_run.submission_id::text
            OR current_run.material_custody->>'submission_version' IS DISTINCT FROM current_run.submission_version::text
            OR current_run.material_custody->>'binding_id' IS DISTINCT FROM current_run.request_json::jsonb->>'binding_id'
            OR current_run.material_custody->>'content_id' IS DISTINCT FROM current_run.request_json::jsonb->>'content_id'
            OR current_run.material_custody->>'content_sha256' IS DISTINCT FROM current_run.request_json::jsonb->>'content_sha256'
            OR current_run.material_custody->>'byte_count' IS DISTINCT FROM current_run.request_json::jsonb->>'byte_count' THEN
            RAISE EXCEPTION 'checker completed custody or routing invalid' USING ERRCODE='23514';
          END IF;
          SELECT payload INTO envelope FROM outbox_events WHERE event_id=current_run.completion_event_id
            AND event_type='PostSubmissionEvaluationCompleted' AND event_version=1
            AND project_id=current_run.project_id AND aggregate_id=current_run.id AND aggregate_type='checker_run';
          IF NOT FOUND OR envelope->>'project_id' IS DISTINCT FROM current_run.project_id::text
            OR envelope->>'task_id' IS DISTINCT FROM current_run.task_id::text
            OR envelope->>'submission_id' IS DISTINCT FROM current_run.submission_id::text
            OR envelope#>>'{reference,request_id}' IS DISTINCT FROM current_run.evaluation_request_id::text
            OR envelope#>>'{reference,request_digest}' IS DISTINCT FROM current_run.request_digest
            OR envelope#>>'{reference,evaluation_generation}' IS DISTINCT FROM current_run.evaluation_generation::text
            OR envelope#>>'{reference,attempt_id}' IS DISTINCT FROM current_run.id::text
            OR envelope#>>'{reference,result_id}' IS DISTINCT FROM current_run.result_id::text
            OR envelope#>>'{reference,result_digest}' IS DISTINCT FROM current_run.result_digest
            OR envelope->>'routing_recommendation' IS DISTINCT FROM expected_route
            OR envelope->'output_binding_ids' IS DISTINCT FROM '[]'::jsonb
            OR envelope->>'execute_evidence_id' IS DISTINCT FROM current_run.execute_evidence_id::text
            OR envelope->>'finalize_evidence_id' IS DISTINCT FROM current_run.finalize_evidence_id::text THEN
            RAISE EXCEPTION 'checker completion event differs' USING ERRCODE='23514';
          END IF;
          RETURN NULL;
        END $$;
        """
    )

    op.execute(
        "ALTER TABLE public.checker_retry_receipts "
        "DROP CONSTRAINT ck_checker_retry_receipts_source_kind"
    )
    op.alter_column(
        "checker_retry_receipts",
        "failure_code",
        existing_type=sa.String(length=100),
        nullable=False,
    )
    op.drop_column("checker_retry_receipts", "retry_source_kind")
