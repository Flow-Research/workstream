"""Human review policy, schema, SQL guard, and lock-order foundation."""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0004_human_review_foundation"
down_revision = "0003_guide_doc_upload_auth"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Install HR-A policy, table, lock-order, and SQL integrity foundations."""
    # 1. ReviewPolicy reject_policy: allow retained close_task + new return_to_ready,
    #    and block creating any new close_task policy after migration.
    op.execute(
        "ALTER TABLE public.review_policies "
        "DROP CONSTRAINT ck_review_policies_review_policy_semantics_shape"
    )
    op.execute(
        """
        ALTER TABLE public.review_policies
        ADD CONSTRAINT ck_review_policies_review_policy_semantics_shape CHECK (
            ((semantics_status)::text = 'legacy_incomplete'::text) OR (
                (review_preference_window_seconds > 0) AND
                (review_lease_duration_seconds > 0) AND
                (max_active_review_leases_per_reviewer = 1) AND
                (self_review_allowed = false) AND
                ((reject_policy)::text = ANY (ARRAY['return_to_ready'::text, 'close_task'::text])) AND
                ((finding_evidence_requirement)::text = ANY (
                    ARRAY['optional'::text, 'required_for_blocking'::text, 'required_for_all'::text]
                ))
            )
        )
        """
    )
    op.execute(
        """
        CREATE FUNCTION public.guard_review_policy_reject_policy_insert() RETURNS trigger
            LANGUAGE plpgsql
            SET search_path TO 'pg_catalog', 'public', 'pg_temp'
            AS $$
        BEGIN
            IF NEW.semantics_status <> 'legacy_incomplete'
               AND NEW.reject_policy IS DISTINCT FROM 'return_to_ready' THEN
                RAISE EXCEPTION 'new review policies must use return_to_ready reject_policy'
                    USING ERRCODE = '23514',
                          CONSTRAINT = 'ck_review_policies_new_reject_policy';
            END IF;
            RETURN NEW;
        END $$;
        """
    )
    op.execute(
        """
        CREATE TRIGGER review_policy_reject_policy_insert
            BEFORE INSERT ON public.review_policies
            FOR EACH ROW
            EXECUTE FUNCTION public.guard_review_policy_reject_policy_insert();
        """
    )

    # 2. Canonical lock order in guard_review_source_creation():
    #    workstream_tasks -> task_assignments -> submissions -> review_queue_entries -> review_leases.
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.guard_review_source_creation() RETURNS trigger
            LANGUAGE plpgsql
            SET search_path TO 'pg_catalog', 'public', 'pg_temp'
            AS $$
        DECLARE
            task_row public.workstream_tasks%rowtype;
            assignment_row public.task_assignments%rowtype;
            submission_row public.submissions%rowtype;
            queue_row public.review_queue_entries%rowtype;
            lease_row public.review_leases%rowtype;
        BEGIN
            SELECT * INTO task_row FROM public.workstream_tasks
              WHERE id = NEW.task_id AND project_id = NEW.project_id FOR UPDATE;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'review source canonical ownership mismatch' USING ERRCODE = '23514';
            END IF;
            SELECT * INTO assignment_row FROM public.task_assignments
              WHERE id = NEW.task_assignment_id FOR UPDATE;
            IF NOT FOUND
               OR assignment_row.task_id IS DISTINCT FROM NEW.task_id
               OR assignment_row.project_id IS DISTINCT FROM NEW.project_id THEN
                RAISE EXCEPTION 'review source canonical ownership mismatch' USING ERRCODE = '23514';
            END IF;
            SELECT * INTO submission_row FROM public.submissions
              WHERE id = NEW.submission_id FOR UPDATE;
            IF NOT FOUND
               OR submission_row.task_id IS DISTINCT FROM NEW.task_id
               OR submission_row.task_assignment_id IS DISTINCT FROM NEW.task_assignment_id THEN
                RAISE EXCEPTION 'review source canonical ownership mismatch' USING ERRCODE = '23514';
            END IF;
            SELECT * INTO queue_row FROM public.review_queue_entries
              WHERE id = NEW.review_queue_entry_id AND project_id = NEW.project_id FOR UPDATE;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'review source queue unavailable' USING ERRCODE = '23514';
            END IF;
            SELECT * INTO lease_row FROM public.review_leases
              WHERE id = NEW.review_lease_id AND project_id = NEW.project_id FOR UPDATE;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'review source lease unavailable' USING ERRCODE = '23514';
            END IF;
            IF lease_row.review_queue_entry_id IS DISTINCT FROM queue_row.id
               OR lease_row.status <> 'active'
               OR lease_row.expires_at <= pg_catalog.clock_timestamp()
               OR queue_row.queue_state <> 'leased'
               OR queue_row.active_lease_id IS DISTINCT FROM lease_row.id THEN
                RAISE EXCEPTION 'review source requires active unexpired lease'
                    USING ERRCODE = '23514';
            END IF;
            NEW.completed_at := pg_catalog.clock_timestamp();
            RETURN NEW;
        END $$;
        """
    )

    # 3. Add authorization_decision_event_id to review_decision_requests.
    op.add_column(
        "review_decision_requests",
        sa.Column("authorization_decision_event_id", sa.Uuid(), nullable=True),
    )
    op.create_unique_constraint(
        "uq_review_decision_requests_auth_event",
        "review_decision_requests",
        ["authorization_decision_event_id"],
    )
    op.create_foreign_key(
        "fk_review_decision_requests_auth_event",
        "review_decision_requests",
        "audit_events",
        ["authorization_decision_event_id"],
        ["id"],
        ondelete="RESTRICT",
        deferrable=True,
        initially="DEFERRED",
    )

    # 4. Source-dispatched FinalAcceptance deferred closure guard:
    #    human_review validates against accepting Review + decision request (fail-closed AUTH FK);
    #    task_post_submit_route retains full routing-manifest closure.
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.guard_task_routing_closure() RETURNS trigger
            LANGUAGE plpgsql
            SET search_path TO 'pg_catalog', 'public', 'pg_temp'
            AS $$
        DECLARE
            m public.task_post_submit_routing_manifests%ROWTYPE;
            req public.review_decision_requests%ROWTYPE;
        BEGIN
            IF TG_TABLE_NAME = 'audit_events' THEN
                SELECT * INTO m FROM public.task_post_submit_routing_manifests
                  WHERE authorization_decision_id = NEW.id;
            ELSIF TG_TABLE_NAME = 'final_acceptances' THEN
                IF NEW.acceptance_source = 'human_review' THEN
                    IF NOT EXISTS (
                        SELECT 1 FROM public.reviews r
                        WHERE r.id = NEW.source_review_id
                          AND r.project_id = NEW.project_id
                          AND r.task_id = NEW.task_id
                          AND r.submission_id = NEW.submission_id
                          AND r.reviewer_id = NEW.recorded_by
                          AND r.locked_review_policy_id = NEW.policy_context_ref
                          AND r.decision = 'accept'
                    ) THEN
                        RAISE EXCEPTION 'human acceptance requires matching accept review'
                            USING ERRCODE = '23514';
                    END IF;
                    SELECT * INTO req FROM public.review_decision_requests
                      WHERE review_id = NEW.source_review_id;
                    IF NOT FOUND THEN
                        RAISE EXCEPTION 'human acceptance requires review decision request'
                            USING ERRCODE = '23514';
                    END IF;
                    IF req.authorization_decision_event_id IS NULL
                       OR req.authorization_decision_event_id
                          IS DISTINCT FROM NEW.source_authorization_decision_id THEN
                        RAISE EXCEPTION 'human acceptance authorization event mismatch'
                            USING ERRCODE = '23514';
                    END IF;
                    RETURN NULL;
                END IF;
                SELECT * INTO m FROM public.task_post_submit_routing_manifests
                  WHERE id = NEW.source_routing_manifest_id
                    AND final_acceptance_id = NEW.id;
            ELSE
                SELECT * INTO m FROM public.task_post_submit_routing_manifests
                  WHERE id = NEW.id;
            END IF;
            IF NOT FOUND OR NOT public.task_routing_outcome_complete(m) THEN
                RAISE EXCEPTION 'routing authority requires its complete governed outcome'
                    USING ERRCODE = '23514';
            END IF;
            RETURN NULL;
        END $$;
        """
    )

    # 5. Submissions attempt_status & status_reason: allow human_review_rejected and
    #    Review-backed transitions from review_pending.
    op.execute("ALTER TABLE public.submissions DROP CONSTRAINT ck_submissions_status_reason")
    op.execute(
        """
        ALTER TABLE public.submissions
        ADD CONSTRAINT ck_submissions_status_reason CHECK (
            (status_reason IS NULL) OR
            (((attempt_status)::text = 'rejected'::text) AND ((status_reason)::text = ANY (
                ARRAY['revision_deadline_expired'::text, 'revision_limit_reached'::text,
                      'human_review_rejected'::text]
            ))) OR
            (((attempt_status)::text = 'needs_revision'::text) AND
             ((status_reason)::text = 'checker_coverage_incomplete'::text))
        )
        """
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.guard_submission_attempt_status() RETURNS trigger
            LANGUAGE plpgsql
            SET search_path TO 'pg_catalog', 'public', 'pg_temp'
            AS $$
        DECLARE
            evidence_at timestamptz;
            coverage_reason text;
        BEGIN
            IF TG_OP = 'INSERT' THEN
                IF NEW.attempt_status IS DISTINCT FROM 'evaluation_pending'
                   OR NEW.status_reason IS NOT NULL OR NEW.decided_at IS NOT NULL THEN
                    RAISE EXCEPTION 'new submission attempt must await evaluation'
                        USING ERRCODE = '23514';
                END IF;
                NEW.updated_at := pg_catalog.clock_timestamp();
                RETURN NEW;
            END IF;
            NEW.updated_at := pg_catalog.clock_timestamp();
            IF NEW.attempt_status IS NOT DISTINCT FROM OLD.attempt_status THEN
                IF ROW(NEW.status_reason, NEW.decided_at)
                   IS DISTINCT FROM ROW(OLD.status_reason, OLD.decided_at) THEN
                    RAISE EXCEPTION 'submission attempt decision is immutable'
                        USING ERRCODE = '23514';
                END IF;
                RETURN NEW;
            END IF;
            IF OLD.attempt_status = 'evaluation_pending'
               AND NEW.attempt_status = 'review_pending' THEN
                SELECT m.created_at INTO evidence_at
                  FROM public.task_post_submit_routing_manifests m
                  WHERE m.submission_id = OLD.id AND m.task_id = OLD.task_id
                    AND m.routing_recommendation = 'allow_review'
                    AND m.human_review_required;
                NEW.decided_at := NULL;
                NEW.status_reason := NULL;
            ELSIF OLD.attempt_status = 'evaluation_pending'
                  AND NEW.attempt_status = 'needs_revision' THEN
                SELECT m.created_at,
                       CASE WHEN public.checker_run_coverage_return(m.checker_run_id)
                            THEN 'checker_coverage_incomplete' END
                  INTO evidence_at, coverage_reason
                  FROM public.task_post_submit_routing_manifests m
                  WHERE m.submission_id = OLD.id AND m.task_id = OLD.task_id
                    AND m.routing_recommendation = 'needs_revision';
                NEW.decided_at := evidence_at;
                NEW.status_reason := coverage_reason;
            ELSIF OLD.attempt_status = 'review_pending'
                  AND NEW.attempt_status = 'needs_revision' THEN
                SELECT r.completed_at INTO evidence_at
                  FROM public.reviews r
                  WHERE r.submission_id = OLD.id AND r.task_id = OLD.task_id
                    AND r.decision = 'needs_revision';
                NEW.decided_at := evidence_at;
                NEW.status_reason := NULL;
            ELSIF OLD.attempt_status IN ('evaluation_pending', 'review_pending')
                  AND NEW.attempt_status = 'accepted' THEN
                SELECT a.accepted_at INTO evidence_at
                  FROM public.final_acceptances a
                  WHERE a.submission_id = OLD.id AND a.task_id = OLD.task_id;
                NEW.decided_at := evidence_at;
                NEW.status_reason := NULL;
            ELSIF OLD.attempt_status IN ('evaluation_pending', 'needs_revision', 'review_pending')
                  AND NEW.attempt_status = 'rejected' THEN
                SELECT e.exhausted_at INTO evidence_at
                  FROM public.task_revision_exhaustions e
                  WHERE e.source_submission_id = OLD.id AND e.task_id = OLD.task_id;
                NEW.status_reason := 'revision_limit_reached';
                IF evidence_at IS NULL AND OLD.attempt_status = 'needs_revision' THEN
                    SELECT e.expired_at INTO evidence_at
                      FROM public.task_revision_expirations e
                      WHERE e.source_submission_id = OLD.id AND e.task_id = OLD.task_id;
                    NEW.status_reason := 'revision_deadline_expired';
                END IF;
                IF evidence_at IS NULL AND OLD.attempt_status = 'review_pending' THEN
                    SELECT r.completed_at INTO evidence_at
                      FROM public.reviews r
                      WHERE r.submission_id = OLD.id AND r.task_id = OLD.task_id
                        AND r.decision = 'reject';
                    NEW.status_reason := 'human_review_rejected';
                END IF;
                NEW.decided_at := evidence_at;
            ELSE
                RAISE EXCEPTION 'submission attempt transition is not allowed'
                    USING ERRCODE = '23514';
            END IF;
            IF evidence_at IS NULL THEN
                RAISE EXCEPTION 'submission attempt transition requires owner evidence'
                    USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END $$;
        """
    )

    # 6. Assignment terminal immutability and Review-backed review_rejected / review_pending->ready guards.
    #    Bind review_pending->ready to the task's latest submission so prior rejected assignments
    #    cannot authorize releasing a newly reclaimed attempt.
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.guard_task_revision_exhaustion_transition() RETURNS trigger
            LANGUAGE plpgsql
            SET search_path TO 'pg_catalog', 'public', 'pg_temp'
            AS $$
        BEGIN
            IF TG_TABLE_NAME = 'task_assignments' THEN
                IF OLD.status = 'revision_exhausted' THEN
                    RAISE EXCEPTION 'exhausted assignment is immutable'
                        USING ERRCODE = '23514',
                              CONSTRAINT = 'ck_revision_exhausted_assignment_immutable';
                ELSIF OLD.status = 'revision_expired' THEN
                    RAISE EXCEPTION 'expired assignment is immutable'
                        USING ERRCODE = '23514',
                              CONSTRAINT = 'ck_revision_expired_assignment_immutable';
                ELSIF OLD.status = 'review_rejected' THEN
                    RAISE EXCEPTION 'review-rejected assignment is immutable'
                        USING ERRCODE = '23514',
                              CONSTRAINT = 'ck_review_rejected_assignment_immutable';
                END IF;
                IF TG_OP = 'DELETE' THEN RETURN OLD; END IF;
            END IF;
            IF TG_TABLE_NAME = 'workstream_tasks'
               AND OLD.status = 'evaluation_pending' AND NEW.status = 'ready' THEN
                IF NEW.assigned_to IS NOT NULL OR NOT EXISTS (
                    SELECT 1 FROM public.task_revision_exhaustions e
                    WHERE e.task_id = OLD.id AND e.project_id = OLD.project_id
                      AND e.contributor_id = OLD.assigned_to
                      AND e.creation_xid = pg_current_xact_id()::text
                ) THEN
                    RAISE EXCEPTION 'revision exhaustion receipt required' USING ERRCODE = '23514';
                END IF;
            ELSIF TG_TABLE_NAME = 'workstream_tasks'
                  AND OLD.status = 'review_pending' AND NEW.status = 'ready' THEN
                IF NEW.assigned_to IS NOT NULL OR NOT (
                    EXISTS (
                        SELECT 1 FROM public.task_revision_exhaustions e
                        WHERE e.task_id = OLD.id AND e.project_id = OLD.project_id
                          AND e.contributor_id = OLD.assigned_to
                          AND e.creation_xid = pg_current_xact_id()::text
                    )
                    OR EXISTS (
                        SELECT 1 FROM public.reviews r
                        JOIN public.task_assignments a ON a.id = r.task_assignment_id
                        WHERE r.task_id = OLD.id AND r.project_id = OLD.project_id
                          AND a.contributor_id = OLD.assigned_to
                          AND r.decision = 'reject'
                          AND r.submission_id = (
                              SELECT s.id FROM public.submissions s
                              WHERE s.task_id = OLD.id
                              ORDER BY s.version DESC
                              LIMIT 1
                          )
                    )
                ) THEN
                    RAISE EXCEPTION 'review release requires reject review or exhaustion receipt'
                        USING ERRCODE = '23514';
                END IF;
            ELSIF TG_TABLE_NAME = 'task_assignments' AND NEW.status = 'revision_exhausted' THEN
                IF OLD.status <> 'active' OR OLD.released_at IS NOT NULL OR NEW.released_at IS NULL
                   OR NOT EXISTS (
                       SELECT 1 FROM public.task_revision_exhaustions e
                       WHERE e.assignment_id = OLD.id AND e.task_id = OLD.task_id
                         AND e.contributor_id = OLD.contributor_id
                         AND e.exhausted_at = NEW.released_at
                         AND e.creation_xid = pg_current_xact_id()::text
                   ) THEN
                    RAISE EXCEPTION 'revision exhaustion receipt required' USING ERRCODE = '23514';
                END IF;
            ELSIF TG_TABLE_NAME = 'task_assignments' AND NEW.status = 'review_rejected' THEN
                IF OLD.status <> 'active' OR OLD.released_at IS NOT NULL OR NEW.released_at IS NULL
                   OR NOT EXISTS (
                       SELECT 1 FROM public.reviews r
                       WHERE r.task_assignment_id = OLD.id
                         AND r.task_id = OLD.task_id
                         AND r.project_id = OLD.project_id
                         AND r.decision = 'reject'
                         AND r.completed_at = NEW.released_at
                   ) THEN
                    RAISE EXCEPTION 'review rejection requires matching reject review'
                        USING ERRCODE = '23514';
                END IF;
            END IF;
            RETURN NEW;
        END $$;
        """
    )

    # 7. Extend SQL award-completeness enforcement to both accepted_submission and completed_review.
    op.execute(
        """
        CREATE FUNCTION public.contribution_award_set_is_complete(record_uuid uuid) RETURNS boolean
            LANGUAGE sql STABLE
            SET search_path TO 'pg_catalog', 'public', 'pg_temp'
            AS $$
            SELECT NOT EXISTS (
                SELECT 1
                FROM public.contribution_records record
                WHERE record.id = record_uuid
                  AND record.contribution_type IN ('accepted_submission', 'completed_review')
                  AND (
                      EXISTS (
                          SELECT 1
                          FROM public.contribution_rules rule
                          JOIN public.contribution_award_definitions definition
                            ON definition.contribution_rule_id = rule.id
                           AND definition.contribution_policy_version_id = rule.contribution_policy_version_id
                           AND definition.project_id = rule.project_id
                           AND definition.contribution_type = rule.contribution_type
                          WHERE rule.contribution_policy_version_id = record.contribution_policy_version_id
                            AND rule.project_id = record.project_id
                            AND rule.contribution_type = record.contribution_type
                            AND NOT EXISTS (
                                SELECT 1
                                FROM public.compensation_awards award
                                WHERE award.contribution_record_id = record.id
                                  AND award.award_definition_id = definition.id
                            )
                      )
                      OR EXISTS (
                          SELECT 1
                          FROM public.compensation_awards award
                          WHERE award.contribution_record_id = record.id
                            AND NOT EXISTS (
                                SELECT 1
                                FROM public.contribution_rules rule
                                JOIN public.contribution_award_definitions definition
                                  ON definition.contribution_rule_id = rule.id
                                 AND definition.contribution_policy_version_id = rule.contribution_policy_version_id
                                 AND definition.project_id = rule.project_id
                                 AND definition.contribution_type = rule.contribution_type
                                WHERE rule.contribution_policy_version_id = record.contribution_policy_version_id
                                  AND rule.project_id = record.project_id
                                  AND rule.contribution_type = record.contribution_type
                                  AND definition.id = award.award_definition_id
                            )
                      )
                  )
            )
        $$;
        """
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.require_accepted_submission_award_set() RETURNS trigger
            LANGUAGE plpgsql
            SET search_path TO 'pg_catalog', 'public', 'pg_temp'
            AS $$
        DECLARE
            record_uuid uuid;
        BEGIN
            IF TG_TABLE_SCHEMA = 'public' AND TG_TABLE_NAME = 'contribution_records' THEN
                record_uuid := NEW.id;
            ELSIF TG_TABLE_SCHEMA = 'public' AND TG_TABLE_NAME = 'compensation_awards' THEN
                record_uuid := NEW.contribution_record_id;
            ELSE
                RAISE EXCEPTION 'contribution award guard installed on unexpected table'
                    USING ERRCODE = '55000';
            END IF;

            IF NOT public.contribution_award_set_is_complete(record_uuid) THEN
                RAISE EXCEPTION 'contribution has incomplete award set'
                    USING ERRCODE = '23514';
            END IF;
            RETURN NULL;
        END $$;
        """
    )

    # 8. Create review_command_requests for non-decision command exact replay provenance.
    op.create_table(
        "review_command_requests",
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column("operation_id", sa.Uuid(), nullable=False),
        sa.Column("action_id", sa.String(length=64), nullable=False),
        sa.Column("project_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("actor_profile_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("actor_identity_link_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("idempotency_key", sa.Uuid(), nullable=False),
        sa.Column("request_digest", sa.String(length=71), nullable=False),
        sa.Column("queue_entry_id", sa.Uuid(), nullable=False),
        sa.Column("lease_id", sa.Uuid(), nullable=True),
        sa.Column("result_routing_generation", sa.Integer(), nullable=True),
        sa.Column(
            "completed_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.Column("authorization_decision_event_id", sa.Uuid(), nullable=False),
        sa.UniqueConstraint("operation_id", name="uq_review_command_requests_operation"),
        sa.UniqueConstraint(
            "authorization_decision_event_id",
            name="uq_review_command_requests_auth_event",
        ),
        sa.UniqueConstraint(
            "project_id",
            "actor_profile_id",
            "action_id",
            "idempotency_key",
            name="uq_review_command_requests_key",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            name="fk_review_command_requests_project",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["actor_identity_link_id", "actor_profile_id"],
            ["actor_identity_links.id", "actor_identity_links.actor_profile_id"],
            name="fk_review_command_requests_identity",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["queue_entry_id"],
            ["review_queue_entries.id"],
            name="fk_review_command_requests_queue",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["lease_id"],
            ["review_leases.id"],
            name="fk_review_command_requests_lease",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["authorization_decision_event_id"],
            ["audit_events.id"],
            name="fk_review_command_requests_auth_event",
            ondelete="RESTRICT",
            deferrable=True,
            initially="DEFERRED",
        ),
        sa.CheckConstraint(
            "(get_byte(uuid_send(id), 6) >> 4) = 7 and (get_byte(uuid_send(id), 8) & 192) = 128",
            name="id_uuid7",
        ),
        sa.CheckConstraint(
            "(get_byte(uuid_send(operation_id), 6) >> 4) = 7 "
            "and (get_byte(uuid_send(operation_id), 8) & 192) = 128",
            name="operation_id_uuid7",
        ),
        sa.CheckConstraint(
            "action_id in ('review.claim','review.release',"
            "'review.decline_preference','review.lease.force_release')",
            name="action_id",
        ),
        sa.CheckConstraint(
            "request_digest ~ '^sha256:[0-9a-f]{64}$'",
            name="request_digest",
        ),
        sa.CheckConstraint(
            "(action_id = 'review.decline_preference' and lease_id is null "
            "and result_routing_generation is not null and result_routing_generation > 0) or "
            "(action_id <> 'review.decline_preference' and lease_id is not null "
            "and result_routing_generation is null)",
            name="action_shape",
        ),
    )
    op.create_index(
        "uq_review_command_requests_claim_lease",
        "review_command_requests",
        ["lease_id"],
        unique=True,
        postgresql_where=sa.text("action_id = 'review.claim'"),
    )
    op.execute(
        """
        CREATE FUNCTION public.guard_review_command_request_lineage() RETURNS trigger
            LANGUAGE plpgsql
            SET search_path TO 'pg_catalog', 'public', 'pg_temp'
            AS $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM public.review_queue_entries q
                WHERE q.id = NEW.queue_entry_id AND q.project_id = NEW.project_id
            ) THEN
                RAISE EXCEPTION 'review command request queue lineage mismatch'
                    USING ERRCODE = '23514';
            END IF;
            IF NEW.lease_id IS NOT NULL AND NOT EXISTS (
                SELECT 1 FROM public.review_leases l
                WHERE l.id = NEW.lease_id
                  AND l.review_queue_entry_id = NEW.queue_entry_id
                  AND l.project_id = NEW.project_id
            ) THEN
                RAISE EXCEPTION 'review command request lease lineage mismatch'
                    USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END $$;
        """
    )
    op.execute(
        """
        CREATE TRIGGER review_command_requests_lineage
            BEFORE INSERT ON public.review_command_requests
            FOR EACH ROW
            EXECUTE FUNCTION public.guard_review_command_request_lineage();
        """
    )
    op.execute(
        """
        CREATE FUNCTION public.forbid_review_command_request_mutation() RETURNS trigger
            LANGUAGE plpgsql
            SET search_path TO 'pg_catalog', 'public', 'pg_temp'
            AS $$
        BEGIN
            RAISE EXCEPTION 'review command requests are immutable' USING ERRCODE = '55000';
        END $$;
        """
    )
    op.execute(
        """
        CREATE TRIGGER review_command_requests_immutable
            BEFORE UPDATE OR DELETE ON public.review_command_requests
            FOR EACH ROW
            EXECUTE FUNCTION public.forbid_review_command_request_mutation();
        """
    )
    op.execute(
        """
        CREATE TRIGGER review_command_requests_no_truncate
            BEFORE TRUNCATE ON public.review_command_requests
            FOR EACH STATEMENT
            EXECUTE FUNCTION public.forbid_review_command_request_mutation();
        """
    )

    # 9. Create submission_finding_responses for contributor responses to human review findings.
    op.create_table(
        "submission_finding_responses",
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column("project_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("task_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("task_assignment_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("submission_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("finding_id", sa.Uuid(), nullable=False),
        sa.Column("contributor_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("item_order", sa.Integer(), nullable=False),
        sa.Column("response_text", sa.String(length=4000), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.UniqueConstraint(
            "submission_id",
            "finding_id",
            name="uq_submission_finding_responses_submission_finding",
        ),
        sa.UniqueConstraint(
            "submission_id",
            "item_order",
            name="uq_submission_finding_responses_order",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            name="fk_submission_finding_responses_project",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["task_id", "project_id"],
            ["workstream_tasks.id", "workstream_tasks.project_id"],
            name="fk_submission_finding_responses_task",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["task_assignment_id", "task_id", "contributor_id"],
            ["task_assignments.id", "task_assignments.task_id", "task_assignments.contributor_id"],
            name="fk_submission_finding_responses_assignment",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["submission_id"],
            ["submissions.id"],
            name="fk_submission_finding_responses_submission",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["finding_id"],
            ["review_findings.id"],
            name="fk_submission_finding_responses_finding",
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint(
            "(get_byte(uuid_send(id), 6) >> 4) = 7 and (get_byte(uuid_send(id), 8) & 192) = 128",
            name="id_uuid7",
        ),
        sa.CheckConstraint("item_order between 0 and 99", name="order"),
        sa.CheckConstraint(
            "length(btrim(response_text)) between 1 and 4000 and response_text ~ '[^[:space:]]'",
            name="response_text",
        ),
    )
    op.create_index(
        "ix_submission_finding_responses_finding",
        "submission_finding_responses",
        ["finding_id"],
    )
    op.execute(
        """
        CREATE FUNCTION public.guard_submission_finding_response_lineage() RETURNS trigger
            LANGUAGE plpgsql
            SET search_path TO 'pg_catalog', 'public', 'pg_temp'
            AS $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM public.submissions s
                WHERE s.id = NEW.submission_id
                  AND s.task_id = NEW.task_id
                  AND s.task_assignment_id = NEW.task_assignment_id
                  AND s.contributor_id = NEW.contributor_id
            ) THEN
                RAISE EXCEPTION 'submission finding response submission lineage mismatch'
                    USING ERRCODE = '23514';
            END IF;
            IF NOT EXISTS (
                SELECT 1 FROM public.review_findings f
                JOIN public.reviews r ON r.id = f.review_id
                WHERE f.id = NEW.finding_id
                  AND r.project_id = NEW.project_id
                  AND r.task_id = NEW.task_id
                  AND r.task_assignment_id = NEW.task_assignment_id
                  AND r.decision = 'needs_revision'
            ) THEN
                RAISE EXCEPTION 'submission finding response finding lineage mismatch'
                    USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END $$;
        """
    )
    op.execute(
        """
        CREATE TRIGGER submission_finding_responses_lineage
            BEFORE INSERT ON public.submission_finding_responses
            FOR EACH ROW
            EXECUTE FUNCTION public.guard_submission_finding_response_lineage();
        """
    )
    op.execute(
        """
        CREATE FUNCTION public.forbid_submission_finding_response_mutation() RETURNS trigger
            LANGUAGE plpgsql
            SET search_path TO 'pg_catalog', 'public', 'pg_temp'
            AS $$
        BEGIN
            RAISE EXCEPTION 'submission finding responses are immutable' USING ERRCODE = '55000';
        END $$;
        """
    )
    op.execute(
        """
        CREATE TRIGGER submission_finding_responses_immutable
            BEFORE UPDATE OR DELETE ON public.submission_finding_responses
            FOR EACH ROW
            EXECUTE FUNCTION public.forbid_submission_finding_response_mutation();
        """
    )
    op.execute(
        """
        CREATE TRIGGER submission_finding_responses_no_truncate
            BEFORE TRUNCATE ON public.submission_finding_responses
            FOR EACH STATEMENT
            EXECUTE FUNCTION public.forbid_submission_finding_response_mutation();
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.joint_lifecycle_transition_valid(
            t public.joint_lifecycle_transitions
        ) RETURNS boolean
            LANGUAGE sql STABLE
            SET search_path TO 'pg_catalog', 'public', 'pg_temp'
            AS $$
         SELECT coalesce(
          t.generation>0 AND t.generation=(t.facts_json->'command'->>'expected_generation')::bigint+1
          AND t.operation_id::text=t.facts_json->'command'->>'operation_id'
          AND t.singleton_id::text=t.facts_json->'command'->>'singleton_id'
          AND t.previous_phase=t.facts_json->'command'->>'current_phase'
          AND t.phase=t.facts_json->'command'->>'target_phase'
          AND (t.previous_phase,t.phase) IN (('disabled','shadow'),('shadow','live'),('shadow','disabled'),('live','draining'),('draining','disabled'))
          AND t.created_at < (t.facts_json->'command'->>'deadline')::timestamptz
          AND t.facts_json->'command'->>'reviewed_manifest_digest'='sha256:3a6704c3c79c243f5a032f2db9c4f47080716dfef86928f53e0f20b4d6047273'
          AND (t.phase<>'live' OR NOT EXISTS (
            SELECT 1 FROM public.final_acceptances f
            LEFT JOIN public.task_post_submit_routing_manifests m
              ON f.acceptance_source='task_post_submit_route' AND m.id=f.source_routing_manifest_id
            LEFT JOIN public.reviews r
              ON f.acceptance_source='human_review' AND r.id=f.source_review_id
            LEFT JOIN public.review_decision_requests req
              ON req.review_id=r.id
            WHERE (f.acceptance_source='task_post_submit_route'
              AND (m.id IS NULL OR NOT public.task_routing_receipt_valid(m)))
            OR (f.acceptance_source='human_review'
              AND (r.id IS NULL OR r.decision<>'accept' OR req.id IS NULL
              OR req.authorization_decision_event_id IS NULL
              OR req.authorization_decision_event_id IS DISTINCT FROM f.source_authorization_decision_id))
          ))
          AND t.facts_json->>'observations_digest'='sha256:' || pg_catalog.encode(pg_catalog.sha256(pg_catalog.convert_to(
            public.project_guide_projection_canonical_json(pg_catalog.jsonb_build_object(
              'singleton_id',t.singleton_id::text,'generation',t.generation-1,'phase',t.previous_phase,
              'retained_pre_authority_acceptance',EXISTS(
                SELECT 1 FROM public.final_acceptances f
                LEFT JOIN public.task_post_submit_routing_manifests m
                  ON f.acceptance_source='task_post_submit_route' AND m.id=f.source_routing_manifest_id
                LEFT JOIN public.reviews r
                  ON f.acceptance_source='human_review' AND r.id=f.source_review_id
                LEFT JOIN public.review_decision_requests req
                  ON req.review_id=r.id
                WHERE (f.acceptance_source='task_post_submit_route'
                  AND (m.id IS NULL OR NOT public.task_routing_receipt_valid(m)))
                OR (f.acceptance_source='human_review'
                  AND (r.id IS NULL OR r.decision<>'accept' OR req.id IS NULL
                  OR req.authorization_decision_event_id IS NULL
                  OR req.authorization_decision_event_id IS DISTINCT FROM f.source_authorization_decision_id))
              ),
              'manifest','sha256:3a6704c3c79c243f5a032f2db9c4f47080716dfef86928f53e0f20b4d6047273')), 'UTF8')), 'hex')
          AND t.resource_context_digest='sha256:' || pg_catalog.encode(pg_catalog.sha256(pg_catalog.convert_to(
            public.project_guide_projection_canonical_json(pg_catalog.jsonb_build_object('resource_context',
              pg_catalog.jsonb_build_object('action_id','review.lifecycle.activation.manage',
                'resource_type','joint_lifecycle_control','resource_id',t.singleton_id::text,'facts',t.facts_json))), 'UTF8')), 'hex')
          AND EXISTS (
            SELECT 1 FROM public.audit_events a
            JOIN public.admin_role_grants g ON g.id::text=a.matched_grant_id
            JOIN public.actor_profiles p ON p.id::text=a.actor_id
            JOIN public.actor_identity_links l ON l.actor_profile_id=p.id
            WHERE a.id=t.authorization_decision_event_id
              AND a.event_domain='authority' AND a.event_type='SensitiveAuthorizationAllowed'
              AND a.actor_ref_kind='actor_profile' AND p.actor_kind='human' AND p.status='active'
              AND p.id::text=t.facts_json->'command'->>'actor_profile_id'
              AND l.id::text=t.facts_json->'command'->>'identity_link_id' AND l.status='active'
              AND g.target_actor_profile_id=p.id AND g.role='operator' AND g.status='active'
              AND g.scope_type='system' AND g.scope_project_id IS NULL
              AND a.action_id='review.lifecycle.activation.manage' AND a.permission_id='operations.reconcile.run'
              AND a.request_id IS NOT NULL AND a.correlation_id=t.operation_id
              AND a.project_id IS NULL AND a.resource_type='joint_lifecycle_control' AND a.resource_id=t.singleton_id::text
              AND a.target_ref_kind='joint_lifecycle_control' AND a.target_ref_id=t.singleton_id::text
              AND a.denial_code IS NULL AND a.after_facts::jsonb=pg_catalog.jsonb_build_object(
                'allowed',true,'resource_context_digest',t.resource_context_digest)
          ),false)
        $$;
        """
    )


def downgrade() -> None:
    """Revert HR-A schema and SQL guard additions cleanly to 0003_guide_doc_upload_auth."""
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM public.submission_finding_responses)
               OR EXISTS (SELECT 1 FROM public.review_command_requests)
               OR EXISTS (SELECT 1 FROM public.review_decision_requests)
               OR EXISTS (SELECT 1 FROM public.finding_resolutions)
               OR EXISTS (SELECT 1 FROM public.review_findings)
               OR EXISTS (SELECT 1 FROM public.reviews)
               OR EXISTS (SELECT 1 FROM public.review_packet_manifests)
               OR EXISTS (SELECT 1 FROM public.review_leases)
               OR EXISTS (SELECT 1 FROM public.review_queue_entries)
               OR EXISTS (SELECT 1 FROM public.final_acceptances WHERE acceptance_source = 'human_review')
               OR EXISTS (SELECT 1 FROM public.contribution_records WHERE contribution_type = 'completed_review') THEN
                RAISE EXCEPTION 'cannot downgrade 0004_human_review_foundation while human-review rows exist'
                    USING ERRCODE = '23514';
            END IF;
        END $$;
        """
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.joint_lifecycle_transition_valid(
            t public.joint_lifecycle_transitions
        ) RETURNS boolean
            LANGUAGE sql STABLE
            SET search_path TO 'pg_catalog', 'public', 'pg_temp'
            AS $$
         SELECT coalesce(
          t.generation>0 AND t.generation=(t.facts_json->'command'->>'expected_generation')::bigint+1
          AND t.operation_id::text=t.facts_json->'command'->>'operation_id'
          AND t.singleton_id::text=t.facts_json->'command'->>'singleton_id'
          AND t.previous_phase=t.facts_json->'command'->>'current_phase'
          AND t.phase=t.facts_json->'command'->>'target_phase'
          AND (t.previous_phase,t.phase) IN (('disabled','shadow'),('shadow','live'),('shadow','disabled'),('live','draining'),('draining','disabled'))
          AND t.created_at < (t.facts_json->'command'->>'deadline')::timestamptz
          AND t.facts_json->'command'->>'reviewed_manifest_digest'='sha256:3a6704c3c79c243f5a032f2db9c4f47080716dfef86928f53e0f20b4d6047273'
          AND (t.phase<>'live' OR NOT EXISTS (SELECT 1 FROM public.final_acceptances f LEFT JOIN public.task_post_submit_routing_manifests m ON m.id=f.source_routing_manifest_id WHERE m.id IS NULL OR NOT public.task_routing_receipt_valid(m)))
          AND t.facts_json->>'observations_digest'='sha256:' || pg_catalog.encode(pg_catalog.sha256(pg_catalog.convert_to(
            public.project_guide_projection_canonical_json(pg_catalog.jsonb_build_object(
              'singleton_id',t.singleton_id::text,'generation',t.generation-1,'phase',t.previous_phase,
              'retained_pre_authority_acceptance',EXISTS(SELECT 1 FROM public.final_acceptances f LEFT JOIN public.task_post_submit_routing_manifests m ON m.id=f.source_routing_manifest_id WHERE m.id IS NULL OR NOT public.task_routing_receipt_valid(m)),
              'manifest','sha256:3a6704c3c79c243f5a032f2db9c4f47080716dfef86928f53e0f20b4d6047273')), 'UTF8')), 'hex')
          AND t.resource_context_digest='sha256:' || pg_catalog.encode(pg_catalog.sha256(pg_catalog.convert_to(
            public.project_guide_projection_canonical_json(pg_catalog.jsonb_build_object('resource_context',
              pg_catalog.jsonb_build_object('action_id','review.lifecycle.activation.manage',
                'resource_type','joint_lifecycle_control','resource_id',t.singleton_id::text,'facts',t.facts_json))), 'UTF8')), 'hex')
          AND EXISTS (
            SELECT 1 FROM public.audit_events a
            JOIN public.admin_role_grants g ON g.id::text=a.matched_grant_id
            JOIN public.actor_profiles p ON p.id::text=a.actor_id
            JOIN public.actor_identity_links l ON l.actor_profile_id=p.id
            WHERE a.id=t.authorization_decision_event_id
              AND a.event_domain='authority' AND a.event_type='SensitiveAuthorizationAllowed'
              AND a.actor_ref_kind='actor_profile' AND p.actor_kind='human' AND p.status='active'
              AND p.id::text=t.facts_json->'command'->>'actor_profile_id'
              AND l.id::text=t.facts_json->'command'->>'identity_link_id' AND l.status='active'
              AND g.target_actor_profile_id=p.id AND g.role='operator' AND g.status='active'
              AND g.scope_type='system' AND g.scope_project_id IS NULL
              AND a.action_id='review.lifecycle.activation.manage' AND a.permission_id='operations.reconcile.run'
              AND a.request_id IS NOT NULL AND a.correlation_id=t.operation_id
              AND a.project_id IS NULL AND a.resource_type='joint_lifecycle_control' AND a.resource_id=t.singleton_id::text
              AND a.target_ref_kind='joint_lifecycle_control' AND a.target_ref_id=t.singleton_id::text
              AND a.denial_code IS NULL AND a.after_facts::jsonb=pg_catalog.jsonb_build_object(
                'allowed',true,'resource_context_digest',t.resource_context_digest)
          ),false)
        $$;
        """
    )
    op.execute(
        "DROP TRIGGER IF EXISTS submission_finding_responses_no_truncate "
        "ON public.submission_finding_responses"
    )
    op.execute(
        "DROP TRIGGER IF EXISTS submission_finding_responses_immutable "
        "ON public.submission_finding_responses"
    )
    op.execute("DROP FUNCTION IF EXISTS public.forbid_submission_finding_response_mutation()")
    op.execute(
        "DROP TRIGGER IF EXISTS submission_finding_responses_lineage "
        "ON public.submission_finding_responses"
    )
    op.execute("DROP FUNCTION IF EXISTS public.guard_submission_finding_response_lineage()")
    op.drop_index(
        "ix_submission_finding_responses_finding",
        table_name="submission_finding_responses",
    )
    op.drop_table("submission_finding_responses")

    op.execute(
        "DROP TRIGGER IF EXISTS review_command_requests_no_truncate "
        "ON public.review_command_requests"
    )
    op.execute(
        "DROP TRIGGER IF EXISTS review_command_requests_immutable "
        "ON public.review_command_requests"
    )
    op.execute("DROP FUNCTION IF EXISTS public.forbid_review_command_request_mutation()")
    op.execute(
        "DROP TRIGGER IF EXISTS review_command_requests_lineage "
        "ON public.review_command_requests"
    )
    op.execute("DROP FUNCTION IF EXISTS public.guard_review_command_request_lineage()")
    op.drop_index(
        "uq_review_command_requests_claim_lease",
        table_name="review_command_requests",
    )
    op.drop_table("review_command_requests")

    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.require_accepted_submission_award_set() RETURNS trigger
            LANGUAGE plpgsql
            SET search_path TO 'pg_catalog', 'public', 'pg_temp'
            AS $$
        DECLARE
            record_uuid uuid;
        BEGIN
            IF TG_TABLE_SCHEMA = 'public' AND TG_TABLE_NAME = 'contribution_records' THEN
                record_uuid := NEW.id;
            ELSIF TG_TABLE_SCHEMA = 'public' AND TG_TABLE_NAME = 'compensation_awards' THEN
                record_uuid := NEW.contribution_record_id;
            ELSE
                RAISE EXCEPTION 'accepted-submission award guard installed on unexpected table'
                    USING ERRCODE = '55000';
            END IF;

            IF NOT public.accepted_submission_award_set_is_complete(record_uuid) THEN
                RAISE EXCEPTION 'accepted-submission contribution has incomplete award set'
                    USING ERRCODE = '23514';
            END IF;
            RETURN NULL;
        END $$;
        """
    )
    op.execute("DROP FUNCTION IF EXISTS public.contribution_award_set_is_complete(uuid)")

    # Restore exact 0003/baseline definitions of the 4 replaced trigger functions before
    # dropping review_decision_requests.authorization_decision_event_id and constraints.
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.guard_task_revision_exhaustion_transition() RETURNS trigger
            LANGUAGE plpgsql
            SET search_path TO 'pg_catalog', 'public', 'pg_temp'
            AS $$
        BEGIN
         IF TG_TABLE_NAME='task_assignments' THEN
          IF OLD.status='revision_exhausted' THEN
           RAISE EXCEPTION 'exhausted assignment is immutable'
            USING ERRCODE='23514', CONSTRAINT='ck_revision_exhausted_assignment_immutable';
          ELSIF OLD.status='revision_expired' THEN
           RAISE EXCEPTION 'expired assignment is immutable'
            USING ERRCODE='23514', CONSTRAINT='ck_revision_expired_assignment_immutable';
          END IF;
          IF TG_OP='DELETE' THEN RETURN OLD; END IF;
         END IF;
         IF TG_TABLE_NAME='workstream_tasks' AND OLD.status='evaluation_pending' AND NEW.status='ready' THEN
          IF NEW.assigned_to IS NOT NULL OR NOT EXISTS(SELECT 1 FROM public.task_revision_exhaustions e
            WHERE e.task_id=OLD.id AND e.project_id=OLD.project_id AND e.contributor_id=OLD.assigned_to
              AND e.creation_xid=pg_current_xact_id()::text)
          THEN RAISE EXCEPTION 'revision exhaustion receipt required' USING ERRCODE='23514'; END IF;
         ELSIF TG_TABLE_NAME='task_assignments' AND NEW.status='revision_exhausted' THEN
          IF OLD.status<>'active' OR OLD.released_at IS NOT NULL OR NEW.released_at IS NULL
            OR NOT EXISTS(SELECT 1 FROM public.task_revision_exhaustions e
              WHERE e.assignment_id=OLD.id AND e.task_id=OLD.task_id AND e.contributor_id=OLD.contributor_id
                AND e.exhausted_at=NEW.released_at AND e.creation_xid=pg_current_xact_id()::text)
          THEN RAISE EXCEPTION 'revision exhaustion receipt required' USING ERRCODE='23514'; END IF;
         END IF;
         RETURN NEW;
        END $$;
        """
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.guard_submission_attempt_status() RETURNS trigger
            LANGUAGE plpgsql
            SET search_path TO 'pg_catalog', 'public', 'pg_temp'
            AS $$
        DECLARE evidence_at timestamptz; coverage_reason text;
        BEGIN
          IF TG_OP='INSERT' THEN
            IF NEW.attempt_status IS DISTINCT FROM 'evaluation_pending'
               OR NEW.status_reason IS NOT NULL OR NEW.decided_at IS NOT NULL THEN
              RAISE EXCEPTION 'new submission attempt must await evaluation' USING ERRCODE='23514';
            END IF;
            NEW.updated_at := pg_catalog.clock_timestamp();
            RETURN NEW;
          END IF;
          NEW.updated_at := pg_catalog.clock_timestamp();
          IF NEW.attempt_status IS NOT DISTINCT FROM OLD.attempt_status THEN
            IF ROW(NEW.status_reason, NEW.decided_at) IS DISTINCT FROM ROW(OLD.status_reason, OLD.decided_at) THEN
              RAISE EXCEPTION 'submission attempt decision is immutable' USING ERRCODE='23514';
            END IF;
            RETURN NEW;
          END IF;
          IF OLD.attempt_status='evaluation_pending' AND NEW.attempt_status='review_pending' THEN
            SELECT m.created_at INTO evidence_at FROM public.task_post_submit_routing_manifests m
              WHERE m.submission_id=OLD.id AND m.task_id=OLD.task_id
                AND m.routing_recommendation='allow_review' AND m.human_review_required;
            NEW.decided_at := NULL; NEW.status_reason := NULL;
          ELSIF OLD.attempt_status='evaluation_pending' AND NEW.attempt_status='needs_revision' THEN
            SELECT m.created_at, CASE WHEN public.checker_run_coverage_return(m.checker_run_id)
              THEN 'checker_coverage_incomplete' END
              INTO evidence_at, coverage_reason
              FROM public.task_post_submit_routing_manifests m
              WHERE m.submission_id=OLD.id AND m.task_id=OLD.task_id
                AND m.routing_recommendation='needs_revision';
            NEW.decided_at := evidence_at; NEW.status_reason := coverage_reason;
          ELSIF OLD.attempt_status IN ('evaluation_pending','review_pending')
                AND NEW.attempt_status='accepted' THEN
            SELECT a.accepted_at INTO evidence_at FROM public.final_acceptances a
              WHERE a.submission_id=OLD.id AND a.task_id=OLD.task_id;
            NEW.decided_at := evidence_at; NEW.status_reason := NULL;
          ELSIF OLD.attempt_status IN ('evaluation_pending','needs_revision')
                AND NEW.attempt_status='rejected' THEN
            SELECT e.exhausted_at INTO evidence_at FROM public.task_revision_exhaustions e
              WHERE e.source_submission_id=OLD.id AND e.task_id=OLD.task_id;
            NEW.status_reason := 'revision_limit_reached';
            IF evidence_at IS NULL AND OLD.attempt_status='needs_revision' THEN
              SELECT e.expired_at INTO evidence_at FROM public.task_revision_expirations e
                WHERE e.source_submission_id=OLD.id AND e.task_id=OLD.task_id;
              NEW.status_reason := 'revision_deadline_expired';
            END IF;
            NEW.decided_at := evidence_at;
          ELSE
            RAISE EXCEPTION 'submission attempt transition is not allowed' USING ERRCODE='23514';
          END IF;
          IF evidence_at IS NULL THEN
            RAISE EXCEPTION 'submission attempt transition requires owner evidence' USING ERRCODE='23514';
          END IF;
          RETURN NEW;
        END $$;
        """
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.guard_task_routing_closure() RETURNS trigger
            LANGUAGE plpgsql
            SET search_path TO 'pg_catalog', 'public', 'pg_temp'
            AS $$
            DECLARE m public.task_post_submit_routing_manifests%ROWTYPE;
            BEGIN
              IF TG_TABLE_NAME='audit_events' THEN
                SELECT * INTO m FROM public.task_post_submit_routing_manifests WHERE authorization_decision_id=NEW.id;
              ELSIF TG_TABLE_NAME='final_acceptances' THEN
                SELECT * INTO m FROM public.task_post_submit_routing_manifests
                  WHERE id=NEW.source_routing_manifest_id AND final_acceptance_id=NEW.id;
              ELSE
                SELECT * INTO m FROM public.task_post_submit_routing_manifests WHERE id=NEW.id;
              END IF;
              IF NOT FOUND OR NOT public.task_routing_outcome_complete(m) THEN
                RAISE EXCEPTION 'routing authority requires its complete governed outcome' USING ERRCODE='23514'; END IF;
              RETURN NULL;
            END $$;
        """
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.guard_review_source_creation() RETURNS trigger
            LANGUAGE plpgsql
            SET search_path TO 'pg_catalog', 'public', 'pg_temp'
            AS $$
        DECLARE lease_row public.review_leases%rowtype; queue_row public.review_queue_entries%rowtype;
        BEGIN
            SELECT * INTO lease_row FROM public.review_leases
              WHERE id=NEW.review_lease_id AND project_id=NEW.project_id FOR UPDATE;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'review source lease unavailable' USING ERRCODE='23514';
            END IF;
            SELECT * INTO queue_row FROM public.review_queue_entries
              WHERE id=lease_row.review_queue_entry_id AND project_id=NEW.project_id FOR UPDATE;
            IF NOT FOUND OR lease_row.status<>'active'
               OR lease_row.expires_at<=pg_catalog.clock_timestamp()
               OR queue_row.queue_state<>'leased'
               OR queue_row.active_lease_id IS DISTINCT FROM lease_row.id THEN
                RAISE EXCEPTION 'review source requires active unexpired lease' USING ERRCODE='23514';
            END IF;
            PERFORM 1 FROM public.workstream_tasks
              WHERE id=NEW.task_id AND project_id=NEW.project_id FOR UPDATE;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'review source task unavailable' USING ERRCODE='23514';
            END IF;
            NEW.completed_at := pg_catalog.clock_timestamp();
            RETURN NEW;
        END $$;
        """
    )

    op.drop_constraint(
        "fk_review_decision_requests_auth_event",
        "review_decision_requests",
        type_="foreignkey",
    )
    op.drop_constraint(
        "uq_review_decision_requests_auth_event",
        "review_decision_requests",
        type_="unique",
    )
    op.drop_column("review_decision_requests", "authorization_decision_event_id")

    op.execute("ALTER TABLE public.submissions DROP CONSTRAINT ck_submissions_status_reason")
    op.execute(
        """
        ALTER TABLE public.submissions
        ADD CONSTRAINT ck_submissions_status_reason CHECK (
            (status_reason IS NULL) OR
            (((attempt_status)::text = 'rejected'::text) AND ((status_reason)::text = ANY (
                ARRAY['revision_deadline_expired'::text, 'revision_limit_reached'::text]
            ))) OR
            (((attempt_status)::text = 'needs_revision'::text) AND
             ((status_reason)::text = 'checker_coverage_incomplete'::text))
        )
        """
    )

    op.execute(
        "DROP TRIGGER IF EXISTS review_policy_reject_policy_insert ON public.review_policies"
    )
    op.execute("DROP FUNCTION IF EXISTS public.guard_review_policy_reject_policy_insert()")
    op.execute(
        "ALTER TABLE public.review_policies "
        "DROP CONSTRAINT ck_review_policies_review_policy_semantics_shape"
    )
    op.execute(
        """
        ALTER TABLE public.review_policies
        ADD CONSTRAINT ck_review_policies_review_policy_semantics_shape CHECK (
            ((semantics_status)::text = 'legacy_incomplete'::text) OR (
                (review_preference_window_seconds > 0) AND
                (review_lease_duration_seconds > 0) AND
                (max_active_review_leases_per_reviewer = 1) AND
                (self_review_allowed = false) AND
                ((reject_policy)::text = 'close_task'::text) AND
                ((finding_evidence_requirement)::text = ANY (
                    ARRAY['optional'::text, 'required_for_blocking'::text, 'required_for_all'::text]
                ))
            )
        )
        """
    )
