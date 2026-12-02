"""Finance-owned PostgreSQL persistence models (public.finance_*).

All cross-owner references (projects, contributors, awards, fulfillment roots,
bindings, actors, grants, audit events, and outbox events) are opaque UUIDs
validated through owner capabilities; no cross-owner ORM relationships or
cross-owner foreign keys are declared here.
"""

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
    Integer,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

_UUID7_CHECK = "(get_byte(uuid_send({col}),6)>>4)=7 and (get_byte(uuid_send({col}),8)&192)=128"
_SHA256_CHECK = "{col} ~ '^sha256:[0-9a-f]{{64}}$'"


def _uuid7_check(col: str, name: str | None = None) -> CheckConstraint:
    """Handle uuid7 check for Finance."""
    return CheckConstraint(_UUID7_CHECK.format(col=col), name=name or f"{col}_uuid7")


def _sha256_check(col: str, name: str | None = None) -> CheckConstraint:
    """Handle sha256 check for Finance."""
    return CheckConstraint(_SHA256_CHECK.format(col=col), name=name or f"{col}_sha256")


class FinanceSourceInstance(Base):
    """Singleton local Workstream source registration owned by Finance."""

    __tablename__ = "finance_source_instances"
    __table_args__ = (
        _uuid7_check("id"),
        _uuid7_check("source_instance_id"),
        CheckConstraint("singleton = true", name="singleton_true"),
        CheckConstraint("revision > 0", name="revision_positive"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True)
    singleton: Mapped[bool] = mapped_column(Boolean, nullable=False, unique=True, server_default=text("true"))
    source_instance_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False, unique=True)
    workstream_origin: Mapped[str] = mapped_column(String(255), nullable=False)
    sender_actor_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    reporter_actor_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    revision: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("1"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )


class FinanceSourceBinding(Base):
    """Finance execution registration for one canonical Workstream adapter binding."""

    __tablename__ = "finance_source_bindings"
    __table_args__ = (
        _uuid7_check("id"),
        CheckConstraint("instrument in ('money','project_points')", name="instrument"),
        CheckConstraint("revision > 0", name="revision_positive"),
        UniqueConstraint("source_instance_id", "canonical_binding_id", name="uq_finance_binding_canonical"),
        UniqueConstraint("source_instance_id", "id", name="uq_finance_binding_source_id"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True)
    source_instance_id: Mapped[UUID] = mapped_column(
        Uuid(), ForeignKey("finance_source_instances.source_instance_id"), nullable=False
    )
    canonical_binding_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    project_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    route_key: Mapped[str] = mapped_column(String(120), nullable=False)
    instrument: Mapped[str] = mapped_column(String(32), nullable=False)
    unit_code: Mapped[str] = mapped_column(String(64), nullable=False)
    adapter_actor_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    revision: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("1"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )


class FinanceProjectExecution(Base):
    """Per-project Finance execution switch shared across bindings and rules."""

    __tablename__ = "finance_project_execution"
    __table_args__ = (
        _uuid7_check("id"),
        CheckConstraint("revision > 0", name="revision_positive"),
        CheckConstraint("payout_cadence in ('immediate','weekly')", name="payout_cadence"),
        CheckConstraint("payout_cutoff_weekday between 0 and 6", name="cutoff_weekday"),
        CheckConstraint("payout_cutoff_hour_utc between 0 and 23", name="cutoff_hour"),
        CheckConstraint("payout_cutoff_minute_utc between 0 and 59", name="cutoff_minute"),
        UniqueConstraint("source_instance_id", "project_id", name="uq_finance_project_exec_scope"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True)
    source_instance_id: Mapped[UUID] = mapped_column(
        Uuid(), ForeignKey("finance_source_instances.source_instance_id"), nullable=False
    )
    project_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    payout_cadence: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default=text("'weekly'")
    )
    payout_cutoff_weekday: Mapped[int] = mapped_column(
        SmallInteger, nullable=False, server_default=text("3")
    )
    payout_cutoff_hour_utc: Mapped[int] = mapped_column(
        SmallInteger, nullable=False, server_default=text("23")
    )
    payout_cutoff_minute_utc: Mapped[int] = mapped_column(
        SmallInteger, nullable=False, server_default=text("59")
    )
    revision: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("1"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )


class FinancePayee(Base):
    """Unique source/contributor payee identity owned by Finance."""

    __tablename__ = "finance_payees"
    __table_args__ = (
        _uuid7_check("id"),
        UniqueConstraint("source_instance_id", "contributor_id", name="uq_finance_payee_contributor"),
        UniqueConstraint("source_instance_id", "id", name="uq_finance_payee_source_id"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True)
    source_instance_id: Mapped[UUID] = mapped_column(
        Uuid(), ForeignKey("finance_source_instances.source_instance_id"), nullable=False
    )
    contributor_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )


class FinancePayeeProjectProfile(Base):
    """Project-scoped payee verification and suspension custody."""

    __tablename__ = "finance_payee_project_profiles"
    __table_args__ = (
        _uuid7_check("id"),
        CheckConstraint("verification_status in ('unverified','verified','rejected')", name="verification_status"),
        CheckConstraint("revision > 0", name="revision_positive"),
        ForeignKeyConstraint(
            ["source_instance_id", "payee_id"],
            ["finance_payees.source_instance_id", "finance_payees.id"],
            name="fk_finance_payee_profile_payee",
        ),
        UniqueConstraint("source_instance_id", "payee_id", "project_id", name="uq_finance_payee_profile_scope"),
        UniqueConstraint("source_instance_id", "project_id", "id", name="uq_finance_payee_profile_composite"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True)
    source_instance_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    payee_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    project_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    verification_status: Mapped[str] = mapped_column(
        String(32), nullable=False, server_default=text("'unverified'")
    )
    suspended: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    revision: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("1"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )


class FinancePayeeDestinationVersion(Base):
    """Private immutable encrypted payout destination version."""

    __tablename__ = "finance_payee_destination_versions"
    __table_args__ = (
        _uuid7_check("id"),
        _sha256_check("recipient_fingerprint"),
        CheckConstraint("version > 0", name="version_positive"),
        CheckConstraint("currency = 'NGN'", name="currency_ngn"),
        CheckConstraint("provider_key = 'paystack'", name="provider_paystack"),
        CheckConstraint(
            "status in ('pending_verification','verified','active','revoked','verification_failed')",
            name="status",
        ),
        ForeignKeyConstraint(
            ["source_instance_id", "project_id", "payee_profile_id"],
            [
                "finance_payee_project_profiles.source_instance_id",
                "finance_payee_project_profiles.project_id",
                "finance_payee_project_profiles.id",
            ],
            name="fk_finance_dest_payee_profile",
        ),
        UniqueConstraint("payee_profile_id", "version", name="uq_finance_dest_profile_version"),
        UniqueConstraint(
            "source_instance_id",
            "project_id",
            "payee_profile_id",
            "id",
            name="uq_finance_dest_composite",
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True)
    source_instance_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    project_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    payee_profile_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, server_default=text("'NGN'"))
    provider_key: Mapped[str] = mapped_column(String(32), nullable=False, server_default=text("'paystack'"))
    encrypted_recipient_payload: Mapped[str] = mapped_column(Text, nullable=False)
    masked_label: Mapped[str] = mapped_column(String(120), nullable=False)
    recipient_fingerprint: Mapped[str] = mapped_column(String(71), nullable=False)
    provider_recipient_code: Mapped[str | None] = mapped_column(String(128), nullable=True)
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, server_default=text("'pending_verification'")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )


class FinanceDestinationVerification(Base):
    """Provider verification intent and outcome for a destination version."""

    __tablename__ = "finance_destination_verifications"
    __table_args__ = (
        _uuid7_check("id"),
        CheckConstraint("attempt_ordinal > 0", name="ordinal_positive"),
        CheckConstraint("status in ('pending','verified','failed')", name="status"),
        ForeignKeyConstraint(
            ["source_instance_id", "project_id", "payee_profile_id", "destination_version_id"],
            [
                "finance_payee_destination_versions.source_instance_id",
                "finance_payee_destination_versions.project_id",
                "finance_payee_destination_versions.payee_profile_id",
                "finance_payee_destination_versions.id",
            ],
            name="fk_finance_dest_verif_destination",
        ),
        UniqueConstraint("destination_version_id", "attempt_ordinal", name="uq_finance_dest_verif_ordinal"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True)
    source_instance_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    project_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    payee_profile_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    destination_version_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    attempt_ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, server_default=text("'pending'"))
    provider_reference: Mapped[str | None] = mapped_column(String(128), nullable=True)
    failure_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    outbox_event_id: Mapped[UUID | None] = mapped_column(Uuid(), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class FinanceRuleVersion(Base):
    """Draft and immutable published Finance conversion/execution rules per project key."""

    __tablename__ = "finance_rule_versions"
    __table_args__ = (
        _uuid7_check("id"),
        _sha256_check("rule_digest"),
        CheckConstraint("version > 0 and draft_revision > 0", name="positive_versions"),
        CheckConstraint("instrument in ('money','project_points')", name="instrument"),
        CheckConstraint("status in ('draft','published','retired')", name="status"),
        CheckConstraint("jsonb_typeof(rule_body)='object'", name="rule_body_object"),
        ForeignKeyConstraint(
            ["source_instance_id", "project_id"],
            ["finance_project_execution.source_instance_id", "finance_project_execution.project_id"],
            name="fk_finance_rule_project_exec",
        ),
        UniqueConstraint(
            "source_instance_id", "project_id", "instrument", "unit_code", "version",
            name="uq_finance_rule_version",
        ),
        UniqueConstraint("source_instance_id", "project_id", "id", name="uq_finance_rule_composite"),
        Index(
            "uq_finance_rule_published_key",
            "source_instance_id",
            "project_id",
            "instrument",
            "unit_code",
            unique=True,
            postgresql_where=text("status='published'"),
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True)
    source_instance_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    project_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    instrument: Mapped[str] = mapped_column(String(32), nullable=False)
    unit_code: Mapped[str] = mapped_column(String(64), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default=text("'draft'"))
    rule_body: Mapped[dict] = mapped_column(JSONB, nullable=False)
    rule_digest: Mapped[str] = mapped_column(String(71), nullable=False)
    draft_revision: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("1"))
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    retired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )


class FinanceArrangementVersion(Base):
    """Immutable payee/instrument/unit arrangement linking mode, destination, and agreement."""

    __tablename__ = "finance_arrangement_versions"
    __table_args__ = (
        _uuid7_check("id"),
        CheckConstraint("version > 0", name="version_positive"),
        CheckConstraint("instrument in ('money','project_points')", name="instrument"),
        CheckConstraint("mode in ('money_ngn','points_credit','points_to_ngn')", name="mode"),
        CheckConstraint("status in ('active','superseded','revoked')", name="status"),
        CheckConstraint(
            "agreement_sha256 is null or agreement_sha256 ~ '^sha256:[0-9a-f]{64}$'",
            name="agreement_sha256_format",
        ),
        CheckConstraint(
            "(mode='money_ngn' and instrument='money' and destination_version_id is not null) or "
            "(mode='points_credit' and instrument='project_points' and destination_version_id is null) or "
            "(mode='points_to_ngn' and instrument='project_points' and destination_version_id is not null "
            "and agreement_ref is not null and agreement_sha256 is not null)",
            name="mode_matches_instrument_and_destination",
        ),
        ForeignKeyConstraint(
            ["source_instance_id", "project_id", "payee_profile_id"],
            [
                "finance_payee_project_profiles.source_instance_id",
                "finance_payee_project_profiles.project_id",
                "finance_payee_project_profiles.id",
            ],
            name="fk_finance_arrangement_payee_profile",
        ),
        ForeignKeyConstraint(
            ["source_instance_id", "project_id", "payee_profile_id", "destination_version_id"],
            [
                "finance_payee_destination_versions.source_instance_id",
                "finance_payee_destination_versions.project_id",
                "finance_payee_destination_versions.payee_profile_id",
                "finance_payee_destination_versions.id",
            ],
            name="fk_finance_arrangement_destination",
        ),
        UniqueConstraint(
            "payee_profile_id", "instrument", "unit_code", "version", name="uq_finance_arrangement_version"
        ),
        Index(
            "uq_finance_arrangement_active",
            "payee_profile_id",
            "instrument",
            "unit_code",
            unique=True,
            postgresql_where=text("status='active'"),
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True)
    source_instance_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    project_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    payee_profile_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    instrument: Mapped[str] = mapped_column(String(32), nullable=False)
    unit_code: Mapped[str] = mapped_column(String(64), nullable=False)
    mode: Mapped[str] = mapped_column(String(32), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    destination_version_id: Mapped[UUID | None] = mapped_column(Uuid(), nullable=True)
    agreement_ref: Mapped[str | None] = mapped_column(String(200), nullable=True)
    agreement_sha256: Mapped[str | None] = mapped_column(String(71), nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default=text("'active'"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )


class FinanceObligation(Base):
    """Immutable admitted source obligation envelope and rebuildable operational status."""

    __tablename__ = "finance_obligations"
    __table_args__ = (
        _uuid7_check("id"),
        _sha256_check("source_award_digest"),
        _sha256_check("obligation_digest"),
        CheckConstraint("instrument in ('money','project_points')", name="instrument"),
        CheckConstraint("jsonb_typeof(envelope_body)='object'", name="envelope_object"),
        CheckConstraint(
            "operational_status in ('admitted','planning_blocked','planned','authorized',"
            "'dispatching','otp_required','pending_provider','fulfilled','failed','exception')",
            name="operational_status",
        ),
        ForeignKeyConstraint(
            ["source_instance_id", "source_binding_id"],
            ["finance_source_bindings.source_instance_id", "finance_source_bindings.id"],
            name="fk_finance_obligation_binding",
        ),
        UniqueConstraint("source_instance_id", "award_id", name="uq_finance_obligation_source_award"),
        UniqueConstraint("source_instance_id", "fulfillment_root_id", name="uq_finance_obligation_root"),
        UniqueConstraint("source_instance_id", "project_id", "id", name="uq_finance_obligation_composite"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True)
    source_instance_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    source_binding_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    canonical_binding_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    project_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    award_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    fulfillment_root_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    contributor_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    instrument: Mapped[str] = mapped_column(String(32), nullable=False)
    unit_code: Mapped[str] = mapped_column(String(64), nullable=False)
    route_key: Mapped[str] = mapped_column(String(120), nullable=False)
    source_award_digest: Mapped[str] = mapped_column(String(71), nullable=False)
    obligation_digest: Mapped[str] = mapped_column(String(71), nullable=False)
    envelope_body: Mapped[dict] = mapped_column(JSONB, nullable=False)
    current_plan_id: Mapped[UUID | None] = mapped_column(Uuid(), nullable=True)
    operational_status: Mapped[str] = mapped_column(
        String(32), nullable=False, server_default=text("'admitted'")
    )
    admitted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )


class FinanceSettlementPlan(Base):
    """Immutable versioned settlement plan for one Finance obligation."""

    __tablename__ = "finance_settlement_plans"
    __table_args__ = (
        _uuid7_check("id"),
        _sha256_check("plan_hash"),
        CheckConstraint("plan_version > 0", name="plan_version_positive"),
        CheckConstraint("jsonb_typeof(plan_inputs)='object'", name="plan_inputs_object"),
        CheckConstraint("payout_minor_units is null or payout_minor_units > 0", name="payout_positive"),
        CheckConstraint("status in ('ready','blocked','superseded','fulfilled','failed')", name="status"),
        ForeignKeyConstraint(
            ["source_instance_id", "project_id", "obligation_id"],
            [
                "finance_obligations.source_instance_id",
                "finance_obligations.project_id",
                "finance_obligations.id",
            ],
            name="fk_finance_plan_obligation",
        ),
        UniqueConstraint("obligation_id", "plan_version", name="uq_finance_plan_version"),
        UniqueConstraint("obligation_id", "id", name="uq_finance_plan_composite"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True)
    source_instance_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    project_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    obligation_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    plan_version: Mapped[int] = mapped_column(Integer, nullable=False)
    plan_hash: Mapped[str] = mapped_column(String(71), nullable=False)
    plan_inputs: Mapped[dict] = mapped_column(JSONB, nullable=False)
    rule_version_id: Mapped[UUID | None] = mapped_column(Uuid(), nullable=True)
    arrangement_version_id: Mapped[UUID | None] = mapped_column(Uuid(), nullable=True)
    destination_version_id: Mapped[UUID | None] = mapped_column(Uuid(), nullable=True)
    payout_currency: Mapped[str | None] = mapped_column(String(3), nullable=True)
    payout_minor_units: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )


class FinanceFulfillmentAuthorization(Base):
    """Immutable human Finance authorization bound to exact plan, grant, and evidence."""

    __tablename__ = "finance_fulfillment_authorizations"
    __table_args__ = (
        _uuid7_check("id"),
        _sha256_check("plan_hash"),
        _sha256_check("source_evidence_digest"),
        ForeignKeyConstraint(
            ["obligation_id", "plan_id"],
            ["finance_settlement_plans.obligation_id", "finance_settlement_plans.id"],
            name="fk_finance_auth_plan",
        ),
        UniqueConstraint("obligation_id", "plan_id", "id", name="uq_finance_auth_composite"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True)
    obligation_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    plan_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    plan_hash: Mapped[str] = mapped_column(String(71), nullable=False)
    authorizer_actor_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    authorizer_identity_link_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    authorizer_grant_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    authorization_decision_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    source_evidence_digest: Mapped[str] = mapped_column(String(71), nullable=False)
    agreement_attested: Mapped[bool] = mapped_column(Boolean, nullable=False)
    prior_fulfillment_attested: Mapped[bool] = mapped_column(Boolean, nullable=False)
    predecessor_attempt_id: Mapped[UUID | None] = mapped_column(Uuid(), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )


class FinancePointCreditIntent(Base):
    """Exact plan-bound intent for an automatic project-points credit."""

    __tablename__ = "finance_point_credit_intents"
    __table_args__ = (
        _uuid7_check("id"),
        CheckConstraint("intent_generation > 0", name="generation_positive"),
        CheckConstraint("status in ('pending','credited','canceled','failed')", name="status"),
        ForeignKeyConstraint(
            ["obligation_id", "plan_id"],
            ["finance_settlement_plans.obligation_id", "finance_settlement_plans.id"],
            name="fk_finance_credit_intent_plan",
        ),
        UniqueConstraint("obligation_id", "intent_generation", name="uq_finance_credit_intent_gen"),
        UniqueConstraint("obligation_id", "id", name="uq_finance_credit_intent_composite"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True)
    obligation_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    plan_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    intent_generation: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, server_default=text("'pending'"))
    outbox_event_id: Mapped[UUID | None] = mapped_column(Uuid(), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )


class FinancePointCredit(Base):
    """Immutable original-unit point credit; at most one per obligation."""

    __tablename__ = "finance_point_credits"
    __table_args__ = (
        _uuid7_check("id"),
        ForeignKeyConstraint(
            ["obligation_id", "plan_id"],
            ["finance_settlement_plans.obligation_id", "finance_settlement_plans.id"],
            name="fk_finance_credit_plan",
        ),
        ForeignKeyConstraint(
            ["obligation_id", "credit_intent_id"],
            ["finance_point_credit_intents.obligation_id", "finance_point_credit_intents.id"],
            name="fk_finance_credit_intent",
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True)
    obligation_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False, unique=True)
    plan_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    credit_intent_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False, unique=True)
    project_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    contributor_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    unit_code: Mapped[str] = mapped_column(String(64), nullable=False)
    quantity_text: Mapped[str] = mapped_column(String(64), nullable=False)
    credited_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )


class FinanceTransferAttempt(Base):
    """One authorized transfer attempt with immutable dispatch/cancellation guards."""

    __tablename__ = "finance_transfer_attempts"
    __table_args__ = (
        _uuid7_check("id"),
        CheckConstraint("attempt_ordinal > 0 and intent_generation > 0", name="positive_ordinals"),
        CheckConstraint("currency = 'NGN'", name="currency_ngn"),
        CheckConstraint("amount_minor_units > 0", name="amount_positive"),
        CheckConstraint(
            "status in ('pending_dispatch','dispatch_started','otp_required','pending_provider',"
            "'succeeded','failed','canceled_before_dispatch','reversed','conflict')",
            name="status",
        ),
        CheckConstraint(
            "not (status = 'canceled_before_dispatch' and dispatch_started_at is not null)",
            name="cancel_requires_no_dispatch",
        ),
        ForeignKeyConstraint(
            ["obligation_id", "plan_id", "authorization_id"],
            [
                "finance_fulfillment_authorizations.obligation_id",
                "finance_fulfillment_authorizations.plan_id",
                "finance_fulfillment_authorizations.id",
            ],
            name="fk_finance_attempt_authorization",
        ),
        UniqueConstraint("obligation_id", "attempt_ordinal", name="uq_finance_attempt_ordinal"),
        UniqueConstraint("provider_account_key", "provider_reference", name="uq_finance_attempt_provider_ref"),
        UniqueConstraint("obligation_id", "id", name="uq_finance_attempt_composite"),
        Index(
            "uq_finance_attempt_unresolved",
            "obligation_id",
            unique=True,
            postgresql_where=text(
                "status in ('pending_dispatch','dispatch_started','otp_required','pending_provider')"
            ),
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True)
    obligation_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    plan_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    authorization_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False, unique=True)
    destination_version_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    attempt_ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    provider_account_key: Mapped[str] = mapped_column(String(64), nullable=False)
    provider_reference: Mapped[str] = mapped_column(String(128), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, server_default=text("'NGN'"))
    amount_minor_units: Mapped[int] = mapped_column(BigInteger, nullable=False)
    intent_generation: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, server_default=text("'pending_dispatch'")
    )
    dispatch_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    canceled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    outbox_event_id: Mapped[UUID | None] = mapped_column(Uuid(), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )


class FinanceTransferObservation(Base):
    """Append-only dispatch, cancellation, and provider observation facts."""

    __tablename__ = "finance_transfer_observations"
    __table_args__ = (
        _uuid7_check("id"),
        _sha256_check("observation_digest"),
        CheckConstraint("observation_ordinal > 0", name="ordinal_positive"),
        CheckConstraint(
            "kind in ('dispatch_started','canceled_before_dispatch','provider_response',"
            "'webhook_event','verification_poll','otp_submitted')",
            name="kind",
        ),
        CheckConstraint("jsonb_typeof(observation_body)='object'", name="body_object"),
        ForeignKeyConstraint(
            ["obligation_id", "attempt_id"],
            ["finance_transfer_attempts.obligation_id", "finance_transfer_attempts.id"],
            name="fk_finance_observation_attempt",
        ),
        UniqueConstraint("attempt_id", "observation_ordinal", name="uq_finance_observation_ordinal"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True)
    obligation_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    attempt_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    observation_ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    provider_status: Mapped[str | None] = mapped_column(String(64), nullable=True)
    observation_body: Mapped[dict] = mapped_column(JSONB, nullable=False)
    observation_digest: Mapped[str] = mapped_column(String(71), nullable=False)
    observed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )


class FinanceProviderEventInbox(Base):
    """Deduplicated authenticated normalized provider webhook facts."""

    __tablename__ = "finance_provider_event_inbox"
    __table_args__ = (
        _uuid7_check("id"),
        _sha256_check("normalized_digest"),
        CheckConstraint("provider_key = 'paystack'", name="provider_paystack"),
        CheckConstraint("jsonb_typeof(normalized_body)='object'", name="body_object"),
        CheckConstraint("processing_status in ('received','processed','ignored','conflict')", name="status"),
        UniqueConstraint(
            "provider_key", "provider_account_key", "provider_event_key", name="uq_finance_inbox_event"
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True)
    provider_key: Mapped[str] = mapped_column(String(32), nullable=False, server_default=text("'paystack'"))
    provider_account_key: Mapped[str] = mapped_column(String(64), nullable=False)
    provider_event_key: Mapped[str] = mapped_column(String(200), nullable=False)
    event_type: Mapped[str] = mapped_column(String(120), nullable=False)
    provider_reference: Mapped[str | None] = mapped_column(String(128), nullable=True)
    normalized_body: Mapped[dict] = mapped_column(JSONB, nullable=False)
    normalized_digest: Mapped[str] = mapped_column(String(71), nullable=False)
    processing_status: Mapped[str] = mapped_column(
        String(32), nullable=False, server_default=text("'received'")
    )
    outbox_event_id: Mapped[UUID | None] = mapped_column(Uuid(), nullable=True)
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class FinanceFulfillmentEvent(Base):
    """Immutable normalized report or post-success exception emitted by Finance."""

    __tablename__ = "finance_fulfillment_events"
    __table_args__ = (
        _uuid7_check("id"),
        _sha256_check("event_digest"),
        CheckConstraint("event_kind in ('fulfillment_report','fulfillment_exception')", name="event_kind"),
        CheckConstraint(
            "(event_kind='fulfillment_report' and reported_status in ('fulfilled','failed') "
            "and exception_kind is null and prerequisite_event_id is null) or "
            "(event_kind='fulfillment_exception' and reported_status is null "
            "and exception_kind in ('provider_reversal','provider_status_conflict') "
            "and prerequisite_event_id is not null)",
            name="kind_fields_consistent",
        ),
        CheckConstraint("jsonb_typeof(event_body)='object'", name="body_object"),
        Index(
            "uq_finance_event_fulfilled_obligation",
            "obligation_id",
            unique=True,
            postgresql_where=text("event_kind='fulfillment_report' and reported_status='fulfilled'"),
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True)
    obligation_id: Mapped[UUID] = mapped_column(Uuid(), ForeignKey("finance_obligations.id"), nullable=False)
    event_kind: Mapped[str] = mapped_column(String(32), nullable=False)
    reported_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    exception_kind: Mapped[str | None] = mapped_column(String(32), nullable=True)
    prerequisite_event_id: Mapped[UUID | None] = mapped_column(
        Uuid(), ForeignKey("finance_fulfillment_events.id"), nullable=True
    )
    event_body: Mapped[dict] = mapped_column(JSONB, nullable=False)
    event_digest: Mapped[str] = mapped_column(String(71), nullable=False)
    outbox_event_id: Mapped[UUID | None] = mapped_column(Uuid(), nullable=True)
    callback_acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    callback_receipt_id: Mapped[UUID | None] = mapped_column(Uuid(), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )


class FinanceAdminOperation(Base):
    """Replay custody for Finance administrative and human authorization commands."""

    __tablename__ = "finance_admin_operations"
    __table_args__ = (
        _uuid7_check("id"),
        _sha256_check("request_digest"),
        _sha256_check("result_digest"),
        CheckConstraint("http_status between 200 and 599", name="http_status_range"),
        CheckConstraint("jsonb_typeof(response_body)='object'", name="response_object"),
        UniqueConstraint("action_id", "actor_id", "operation_key", name="uq_finance_admin_op_replay"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True)
    operation_key: Mapped[str] = mapped_column(String(200), nullable=False)
    action_id: Mapped[str] = mapped_column(String(120), nullable=False)
    actor_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    project_id: Mapped[UUID | None] = mapped_column(Uuid(), nullable=True)
    request_digest: Mapped[str] = mapped_column(String(71), nullable=False)
    result_digest: Mapped[str] = mapped_column(String(71), nullable=False)
    http_status: Mapped[int] = mapped_column(Integer, nullable=False)
    response_body: Mapped[dict] = mapped_column(JSONB, nullable=False)
    authorization_decision_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    audit_event_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )


class FinanceContributorBankAccount(Base):
    """Global per-contributor NGN bank payout account with at most one active default."""

    __tablename__ = "finance_contributor_bank_accounts"
    __table_args__ = (
        _uuid7_check("id"),
        _sha256_check("recipient_fingerprint"),
        CheckConstraint("currency = 'NGN'", name="currency_ngn"),
        CheckConstraint("provider_key = 'paystack'", name="provider_paystack"),
        CheckConstraint("account_last4 ~ '^[0-9]{4}$'", name="account_last4_digits"),
        CheckConstraint("status in ('active','revoked')", name="status"),
        CheckConstraint("not (is_default = true and status <> 'active')", name="default_requires_active"),
        Index(
            "uq_finance_contributor_default_bank",
            "source_instance_id",
            "contributor_id",
            unique=True,
            postgresql_where=text("is_default = true and status = 'active'"),
        ),
        Index(
            "uq_finance_contributor_active_bank_fingerprint",
            "source_instance_id",
            "contributor_id",
            "recipient_fingerprint",
            unique=True,
            postgresql_where=text("status = 'active'"),
        ),
        Index(
            "uq_finance_active_provider_recipient_global",
            "source_instance_id",
            "provider_key",
            "provider_recipient_id",
            unique=True,
            postgresql_where=text("status = 'active' and provider_recipient_id is not null"),
        ),
        Index(
            "ix_finance_contributor_banks_lookup",
            "source_instance_id",
            "contributor_id",
            "status",
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True)
    source_instance_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    contributor_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, server_default=text("'NGN'"))
    provider_key: Mapped[str] = mapped_column(String(32), nullable=False, server_default=text("'paystack'"))
    bank_code: Mapped[str] = mapped_column(String(20), nullable=False)
    bank_name: Mapped[str] = mapped_column(String(120), nullable=False)
    account_name: Mapped[str] = mapped_column(String(160), nullable=False)
    account_last4: Mapped[str] = mapped_column(String(4), nullable=False)
    encrypted_recipient_payload: Mapped[str] = mapped_column(Text, nullable=False)
    masked_label: Mapped[str] = mapped_column(String(160), nullable=False)
    recipient_fingerprint: Mapped[str] = mapped_column(String(71), nullable=False)
    provider_recipient_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default=text("'active'"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )
