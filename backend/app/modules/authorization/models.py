"""SQLAlchemy models for authority mutation idempotency."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.sql import func

from app.db.base import Base


class AuthorityIdempotencyRecord(Base):
    """Internal reservation and typed replay reference for one authority mutation."""

    __tablename__ = "authority_idempotency_records"
    __table_args__ = (
        CheckConstraint("(get_byte(uuid_send(id), 6) >> 4) = 7 and (get_byte(uuid_send(id), 8) & 192) = 128", name="id_uuid7"),
        UniqueConstraint(
            "actor_ref_kind",
            "actor_ref",
            "operation",
            "idempotency_key",
            name="replay_namespace",
        ),
        UniqueConstraint("id", "actor_ref_kind", "actor_ref", name="actor_reference"),
        CheckConstraint(
            "actor_ref_kind in ('legacy_actor', 'actor_profile', 'system_principal')",
            name="actor_kind",
        ),
        CheckConstraint(
            "((actor_ref_kind = 'system_principal' and actor_ref = "
            "'workstream:system:bootstrap') or (actor_ref_kind <> 'system_principal' and "
            "actor_ref ~ '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'))",
            name="actor_reference",
        ),
        CheckConstraint(
            "operation in ('service_actor.create', 'admin_role_grant.issue', "
            "'admin_role_grant.revoke', 'project_role_grant.issue', "
            "'project_role_grant.revoke', 'actor_profile.suspend', "
            "'actor_profile.reactivate', 'actor_profile.deactivate', "
            "'actor_identity_link.revoke', 'actor_identity_link.reactivate')",
            name="operation",
        ),
        CheckConstraint("request_digest ~ '^sha256:[0-9a-f]{64}$'", name="request_digest"),
        CheckConstraint("status in ('pending', 'committed')", name="status"),
        CheckConstraint(
            "response_resource_version is null or response_resource_version > 0",
            name="response_version",
        ),
        CheckConstraint(
            "(status = 'pending' and response_resource_type is null and "
            "response_resource_id is null and response_resource_version is null and "
            "response_http_status is null and committed_at is null) or "
            "(status = 'committed' and response_resource_type is not null and "
            "response_resource_id is not null and response_http_status is not null and "
            "committed_at is not null)",
            name="state_shape",
        ),
        CheckConstraint(
            "response_http_status is null or ((operation in ('service_actor.create', "
            "'admin_role_grant.issue', 'project_role_grant.issue') and "
            "response_http_status = 201) or (operation not in ('service_actor.create', "
            "'admin_role_grant.issue', 'project_role_grant.issue') and "
            "response_http_status = 200))",
            name="response_status",
        ),
        CheckConstraint(
            "(operation = 'service_actor.create' and (response_resource_type is null or "
            "response_resource_type = 'actor_profile')) or "
            "(operation like 'admin_role_grant.%' and (response_resource_type is null or "
            "response_resource_type = 'admin_role_grant')) or "
            "(operation like 'project_role_grant.%' and (response_resource_type is null or "
            "response_resource_type = 'project_role_grant')) or "
            "(operation like 'actor_profile.%' and (response_resource_type is null or "
            "response_resource_type = 'actor_profile')) or "
            "(operation like 'actor_identity_link.%' and (response_resource_type is null or "
            "response_resource_type = 'actor_identity_link'))",
            name="response_type",
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True)
    idempotency_key: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    actor_ref_kind: Mapped[str] = mapped_column(String(32), nullable=False)
    actor_ref: Mapped[str] = mapped_column(String(100), nullable=False)
    operation: Mapped[str] = mapped_column(String(48), nullable=False)
    request_digest: Mapped[str] = mapped_column(String(71), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    response_resource_type: Mapped[str | None] = mapped_column(String(32))
    response_resource_id: Mapped[UUID | None] = mapped_column(Uuid())
    response_resource_version: Mapped[int | None] = mapped_column(BigInteger)
    response_http_status: Mapped[int | None] = mapped_column(SmallInteger)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    committed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AdminRoleGrant(Base):
    """Immutable administrative authority history."""

    __tablename__ = "admin_role_grants"
    __table_args__ = (
        CheckConstraint("(get_byte(uuid_send(id), 6) >> 4) = 7 and (get_byte(uuid_send(id), 8) & 192) = 128", name="id_uuid7"),
        CheckConstraint(
            "role in ('access_administrator','operator','project_manager',"
            "'finance_authority','audit_authority')",
            name="role",
        ),
        CheckConstraint("scope_type in ('system','project')", name="scope_type"),
        CheckConstraint(
            "(scope_type='system' and scope_project_id is null) or "
            "(scope_type='project' and scope_project_id is not null and "
            "role not in ('access_administrator','operator'))",
            name="role_scope",
        ),
        CheckConstraint(
            "(granted_by_system_principal='workstream:system:bootstrap' and "
            "granted_by_actor_profile_id is null and "
            "granted_by_admin_role_grant_id is null) or "
            "(granted_by_system_principal is null and "
            "granted_by_actor_profile_id is not null and "
            "granted_by_admin_role_grant_id is not null)",
            name="grant_attribution",
        ),
        CheckConstraint("octet_length(grant_reason) between 1 and 500", name="grant_reason"),
        CheckConstraint(
            "(status='active' and version=1 and revoked_by_actor_profile_id is null "
            "and revoked_by_admin_role_grant_id is null and revoked_reason is null "
            "and revoked_at is null) or (status='revoked' and version=2 and "
            "revoked_by_actor_profile_id is not null and "
            "revoked_by_admin_role_grant_id is not null and revoked_reason is not null "
            "and octet_length(revoked_reason) between 1 and 500 and revoked_at is not null)",
            name="lifecycle",
        ),
        Index(
            "uq_admin_role_grants_active_system",
            "target_actor_profile_id",
            "role",
            unique=True,
            postgresql_where=text("status='active' and scope_type='system'"),
        ),
        Index(
            "uq_admin_role_grants_active_project",
            "target_actor_profile_id",
            "role",
            "scope_project_id",
            unique=True,
            postgresql_where=text("status='active' and scope_type='project'"),
        ),
        Index(
            "ix_admin_role_grants_effective_candidate",
            "target_actor_profile_id",
            "status",
            "scope_type",
            "scope_project_id",
        ),
        Index(
            "ix_admin_role_grants_history",
            "target_actor_profile_id",
            "granted_at",
            "id",
        ),
        Index(
            "ix_admin_role_grants_final_access_admin",
            "role",
            "status",
            postgresql_where=text(
                "role='access_administrator' and status='active' and scope_type='system'"
            ),
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True)
    target_actor_profile_id: Mapped[str] = mapped_column(
        ForeignKey("actor_profiles.id"), nullable=False
    )
    role: Mapped[str] = mapped_column(String(40), nullable=False)
    scope_type: Mapped[str] = mapped_column(String(16), nullable=False)
    scope_project_id: Mapped[str | None] = mapped_column(ForeignKey("projects.id"))
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")
    version: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=1)
    granted_by_actor_profile_id: Mapped[str | None] = mapped_column(ForeignKey("actor_profiles.id"))
    granted_by_system_principal: Mapped[str | None] = mapped_column(String(100))
    granted_by_admin_role_grant_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("admin_role_grants.id")
    )
    grant_reason: Mapped[str] = mapped_column(Text, nullable=False)
    granted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    revoked_by_actor_profile_id: Mapped[str | None] = mapped_column(ForeignKey("actor_profiles.id"))
    revoked_by_admin_role_grant_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("admin_role_grants.id")
    )
    revoked_reason: Mapped[str | None] = mapped_column(Text)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ProjectRoleQualificationSnapshot(Base):
    """Immutable, privacy-bounded evidence captured for one exact project role."""

    __tablename__ = "project_role_qualification_snapshots"
    __table_args__ = (
        CheckConstraint("(get_byte(uuid_send(id), 6) >> 4) = 7 and (get_byte(uuid_send(id), 8) & 192) = 128", name="id_uuid7"),
        CheckConstraint("requested_role in ('submitter','reviewer')", name="role"),
        CheckConstraint(
            "project_role_availability_is_safe(skills_snapshot) and "
            "project_role_availability_is_safe(reputation_snapshot)",
            name="availability",
        ),
        CheckConstraint(
            "project_role_reference_array_is_safe(prior_project_work_refs,true)",
            name="prior_work_refs",
        ),
        CheckConstraint(
            "project_role_reference_array_is_safe(external_expertise_refs,false)",
            name="external_expertise_refs",
        ),
        UniqueConstraint(
            "id",
            "actor_profile_id",
            "project_id",
            "requested_role",
            name="grant_reference",
        ),
        Index(
            "ix_project_role_qualification_snapshots_history",
            "project_id",
            "actor_profile_id",
            "requested_role",
            "captured_at",
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), nullable=False)
    actor_profile_id: Mapped[str] = mapped_column(ForeignKey("actor_profiles.id"), nullable=False)
    requested_role: Mapped[str] = mapped_column(String(24), nullable=False)
    skills_snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False)
    reputation_snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False)
    prior_project_work_refs: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    external_expertise_refs: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    captured_by_actor_profile_id: Mapped[str] = mapped_column(
        ForeignKey("actor_profiles.id"), nullable=False
    )
    captured_by_admin_role_grant_id: Mapped[UUID] = mapped_column(
        ForeignKey("admin_role_grants.id"), nullable=False
    )
    captured_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class ProjectRoleGrant(Base):
    """Immutable issuance history for one independent exact-project role."""

    __tablename__ = "project_role_grants"
    __table_args__ = (
        CheckConstraint("(get_byte(uuid_send(id), 6) >> 4) = 7 and (get_byte(uuid_send(id), 8) & 192) = 128", name="id_uuid7"),
        CheckConstraint("role in ('submitter','reviewer')", name="role"),
        CheckConstraint("grant_method='manual'", name="grant_method"),
        CheckConstraint(
            "project_role_reason_is_safe(grant_reason) and "
            "(revoked_reason is null or project_role_reason_is_safe(revoked_reason))",
            name="reason",
        ),
        CheckConstraint(
            "(status='active' and version=1 and revoked_by_actor_profile_id is null "
            "and revoked_by_admin_role_grant_id is null and revoked_reason is null "
            "and revoked_at is null) or (status='revoked' and version=2 and "
            "revoked_by_actor_profile_id is not null and "
            "revoked_by_admin_role_grant_id is not null and revoked_reason is not null "
            "and revoked_at is not null)",
            name="lifecycle",
        ),
        ForeignKeyConstraint(
            ["qualification_snapshot_id", "actor_profile_id", "project_id", "role"],
            [
                "project_role_qualification_snapshots.id",
                "project_role_qualification_snapshots.actor_profile_id",
                "project_role_qualification_snapshots.project_id",
                "project_role_qualification_snapshots.requested_role",
            ],
            name="qualification_ownership",
            ondelete="RESTRICT",
        ),
        Index(
            "uq_project_role_grants_active_exact_role",
            "project_id",
            "actor_profile_id",
            "role",
            unique=True,
            postgresql_where=text("status='active'"),
        ),
        Index(
            "ix_project_role_grants_project_actor_role_status",
            "project_id",
            "actor_profile_id",
            "role",
            "status",
        ),
        Index(
            "ix_project_role_grants_actor_role_status",
            "actor_profile_id",
            "role",
            "status",
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True)
    project_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False), ForeignKey("projects.id"), nullable=False
    )
    actor_profile_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False), ForeignKey("actor_profiles.id"), nullable=False
    )
    role: Mapped[str] = mapped_column(String(24), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default="active")
    version: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default="1")
    grant_method: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default="manual"
    )
    qualification_snapshot_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    granted_by_actor_profile_id: Mapped[str] = mapped_column(
        ForeignKey("actor_profiles.id"), nullable=False
    )
    granted_by_admin_role_grant_id: Mapped[UUID] = mapped_column(
        ForeignKey("admin_role_grants.id"), nullable=False
    )
    grant_reason: Mapped[str] = mapped_column(Text, nullable=False)
    granted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    revoked_by_actor_profile_id: Mapped[str | None] = mapped_column(ForeignKey("actor_profiles.id"))
    revoked_by_admin_role_grant_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("admin_role_grants.id")
    )
    revoked_reason: Mapped[str | None] = mapped_column(Text)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AuthorityControl(Base):
    """Irreversible singleton governing bootstrap and final-admin mutation order."""

    __tablename__ = "authority_control"
    __table_args__ = (
        CheckConstraint("id=1", name="singleton"),
        CheckConstraint(
            "(bootstrap_completed=false and bootstrap_grant_id is null and version=0) or "
            "(bootstrap_completed=true and bootstrap_grant_id is not null and version=1)",
            name="bootstrap_state",
        ),
    )

    id: Mapped[int] = mapped_column(SmallInteger, primary_key=True)
    bootstrap_completed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    bootstrap_grant_id: Mapped[UUID | None] = mapped_column(ForeignKey("admin_role_grants.id"))
    version: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class SubmissionUploadAuthorization(Base):
    """Single-use, hash-only upload credential bound to one exact submission attempt."""

    __tablename__ = "submission_upload_authorizations"
    __table_args__ = (
        UniqueConstraint(
            "actor_profile_id",
            "idempotency_key",
            name="uq_submission_upload_auth_actor_key",
        ),
        UniqueConstraint(
            "consumed_operation_id",
            name="uq_submission_upload_auth_consumed_op",
        ),
        ForeignKeyConstraint(
            ["task_id", "project_id"],
            ["workstream_tasks.id", "workstream_tasks.project_id"],
            name="fk_submission_upload_auth_task",
            deferrable=True,
            initially="DEFERRED",
        ),
        ForeignKeyConstraint(
            ["assignment_id", "task_id", "actor_profile_id"],
            ["task_assignments.id", "task_assignments.task_id", "task_assignments.contributor_id"],
            name="fk_submission_upload_auth_assignment",
            deferrable=True,
            initially="DEFERRED",
        ),
        ForeignKeyConstraint(
            ["identity_link_id", "actor_profile_id"],
            ["actor_identity_links.id", "actor_identity_links.actor_profile_id"],
            name="fk_submission_upload_auth_identity",
            deferrable=True,
            initially="DEFERRED",
        ),
        ForeignKeyConstraint(
            ["issuing_grant_id"],
            ["project_role_grants.id"],
            name="fk_submission_upload_auth_grant",
            deferrable=True,
            initially="DEFERRED",
        ),
        ForeignKeyConstraint(
            ["issuance_decision_id"],
            ["audit_events.id"],
            name="fk_submission_upload_auth_decision",
            deferrable=True,
            initially="DEFERRED",
        ),
        ForeignKeyConstraint(
            ["consumed_operation_id"],
            ["submission_intake_operations.id"],
            name="fk_submission_upload_auth_operation",
            deferrable=True,
            initially="DEFERRED",
        ),
        CheckConstraint(
            "(get_byte(uuid_send(id), 6) >> 4) = 7 and (get_byte(uuid_send(id), 8) & 192) = 128",
            name="id_uuid7",
        ),
        CheckConstraint("byte_count between 1 and 524288000", name="byte_count"),
        CheckConstraint(
            "sha256 ~ '^sha256:[0-9a-f]{64}$' and metadata_sha256 ~ '^sha256:[0-9a-f]{64}$' "
            "and token_hash ~ '^sha256:[0-9a-f]{64}$'",
            name="digests",
        ),
        CheckConstraint("generation > 0", name="generation"),
        CheckConstraint("expires_at = issued_at + interval '10 minutes'", name="expiry"),
        CheckConstraint(
            "(consumed_at is null and consumed_operation_id is null) or "
            "(consumed_at is not null and consumed_operation_id is not null "
            "and consumed_at >= issued_at and consumed_at < expires_at)",
            name="consumed_shape",
        ),
        CheckConstraint(
            "not (consumed_at is not null and revoked_at is not null)",
            name="not_both_consumed_and_revoked",
        ),
        Index("ix_submission_upload_auth_assignment", "assignment_id"),
    )

    id: Mapped[str] = mapped_column(Uuid(as_uuid=False), primary_key=True)
    project_id: Mapped[str] = mapped_column(Uuid(as_uuid=False), nullable=False)
    task_id: Mapped[str] = mapped_column(Uuid(as_uuid=False), nullable=False)
    assignment_id: Mapped[str] = mapped_column(Uuid(as_uuid=False), nullable=False)
    actor_profile_id: Mapped[str] = mapped_column(Uuid(as_uuid=False), nullable=False)
    identity_link_id: Mapped[str] = mapped_column(Uuid(as_uuid=False), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(Uuid(as_uuid=False), nullable=False)
    byte_count: Mapped[int] = mapped_column(BigInteger, nullable=False)
    sha256: Mapped[str] = mapped_column(String(71), nullable=False)
    feedback: Mapped[str | None] = mapped_column(String(4096), nullable=True)
    finding_responses_json: Mapped[list | None] = mapped_column(JSONB(none_as_null=True), nullable=True)
    finding_responses_sha256: Mapped[str | None] = mapped_column(String(71), nullable=True)
    metadata_sha256: Mapped[str] = mapped_column(String(71), nullable=False)
    token_hash: Mapped[str] = mapped_column(String(71), nullable=False)
    generation: Mapped[int] = mapped_column(BigInteger, nullable=False)
    issuing_grant_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    issuance_decision_id: Mapped[str] = mapped_column(Uuid(as_uuid=False), nullable=False)
    issued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    consumed_operation_id: Mapped[str | None] = mapped_column(Uuid(as_uuid=False), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.clock_timestamp()
    )


class GuideDocumentUploadAuthorization(Base):
    """Single-use, hash-only upload credential bound to one exact guide document upload."""

    __tablename__ = "guide_document_upload_authorizations"
    __table_args__ = (
        UniqueConstraint(
            "actor_profile_id",
            "idempotency_key",
            name="uq_guide_doc_upload_auth_actor_key",
        ),
        ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            name="fk_guide_doc_upload_auth_project",
            deferrable=True,
            initially="DEFERRED",
        ),
        ForeignKeyConstraint(
            ["guide_id"],
            ["project_guides.id"],
            name="fk_guide_doc_upload_auth_guide",
            deferrable=True,
            initially="DEFERRED",
        ),
        ForeignKeyConstraint(
            ["document_id"],
            ["guide_source_snapshot_items.id"],
            name="fk_guide_doc_upload_auth_document",
            deferrable=True,
            initially="DEFERRED",
        ),
        ForeignKeyConstraint(
            ["identity_link_id", "actor_profile_id"],
            ["actor_identity_links.id", "actor_identity_links.actor_profile_id"],
            name="fk_guide_doc_upload_auth_identity",
            deferrable=True,
            initially="DEFERRED",
        ),
        ForeignKeyConstraint(
            ["issuance_decision_id"],
            ["audit_events.id"],
            name="fk_guide_doc_upload_auth_decision",
            deferrable=True,
            initially="DEFERRED",
        ),
        CheckConstraint(
            "(get_byte(uuid_send(id), 6) >> 4) = 7 and (get_byte(uuid_send(id), 8) & 192) = 128",
            name="id_uuid7",
        ),
        CheckConstraint("byte_count > 0", name="byte_count"),
        CheckConstraint(
            "sha256 ~ '^sha256:[0-9a-f]{64}$' and metadata_sha256 ~ '^sha256:[0-9a-f]{64}$' "
            "and token_hash ~ '^sha256:[0-9a-f]{64}$'",
            name="digests",
        ),
        CheckConstraint("generation > 0", name="generation"),
        CheckConstraint("expires_at = issued_at + interval '10 minutes'", name="expiry"),
        CheckConstraint(
            "consumed_at is null or (consumed_at >= issued_at and consumed_at < expires_at)",
            name="consumed_shape",
        ),
        CheckConstraint(
            "not (consumed_at is not null and revoked_at is not null)",
            name="not_both_consumed_and_revoked",
        ),
        Index("ix_guide_doc_upload_auth_document", "document_id"),
    )

    id: Mapped[str] = mapped_column(Uuid(as_uuid=False), primary_key=True)
    project_id: Mapped[str] = mapped_column(Uuid(as_uuid=False), nullable=False)
    guide_id: Mapped[str] = mapped_column(Uuid(as_uuid=False), nullable=False)
    document_id: Mapped[str] = mapped_column(Uuid(as_uuid=False), nullable=False)
    actor_profile_id: Mapped[str] = mapped_column(Uuid(as_uuid=False), nullable=False)
    identity_link_id: Mapped[str] = mapped_column(Uuid(as_uuid=False), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(Uuid(as_uuid=False), nullable=False)
    media_type: Mapped[str] = mapped_column(String(128), nullable=False)
    byte_count: Mapped[int] = mapped_column(BigInteger, nullable=False)
    sha256: Mapped[str] = mapped_column(String(71), nullable=False)
    metadata_sha256: Mapped[str] = mapped_column(String(71), nullable=False)
    token_hash: Mapped[str] = mapped_column(String(71), nullable=False)
    generation: Mapped[int] = mapped_column(BigInteger, nullable=False)
    issuance_decision_id: Mapped[str] = mapped_column(Uuid(as_uuid=False), nullable=False)
    issued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.clock_timestamp()
    )
