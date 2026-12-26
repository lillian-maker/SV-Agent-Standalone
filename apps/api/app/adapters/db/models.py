from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.adapters.db.base import Base


class ProductSourceRecord(Base):
    __tablename__ = "product_sources"
    __table_args__ = (
        Index(
            "uq_product_sources_tenant_schema_org_url",
            "tenant_id",
            "source_url",
            unique=True,
            postgresql_where=text(
                "source_type = 'schema_org_url' AND source_url IS NOT NULL"
            ),
        ),
        Index("ix_product_sources_tenant_retrieved", "tenant_id", "retrieved_at"),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT", name="fk_product_sources_tenant_id"),
        nullable=False,
    )
    source_type: Mapped[str] = mapped_column(String(32), nullable=False)
    source_url: Mapped[str | None] = mapped_column(Text)
    retrieved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    content_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    raw_payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    parse_status: Mapped[str] = mapped_column(String(32), nullable=False)
    error_code: Mapped[str | None] = mapped_column(String(64))


class ProductSnapshotRecord(Base):
    __tablename__ = "product_snapshots"
    __table_args__ = (
        Index("ix_product_snapshots_source_created", "source_id", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    source_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("product_sources.id", ondelete="RESTRICT"), nullable=False
    )
    title: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    category_path: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    images: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    price_amount: Mapped[Decimal | None] = mapped_column(Numeric(18, 4))
    price_currency: Mapped[str | None] = mapped_column(String(3))
    canonical_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ProductFactRecord(Base):
    __tablename__ = "product_facts"
    __table_args__ = (
        CheckConstraint(
            "evidence_kind IN ('user_assertion', 'source_field')",
            name="ck_product_facts_evidence_kind",
        ),
        CheckConstraint(
            "(operation_key IS NULL AND operation_input_digest IS NULL) "
            "OR (operation_key IS NOT NULL AND operation_input_digest IS NOT NULL)",
            name="ck_product_facts_operation_metadata",
        ),
        CheckConstraint(
            "claim_type <> 'promotion' OR rem_promotion_value_is_valid(value)",
            name="ck_product_facts_promotion_value",
        ),
        Index("ix_product_facts_snapshot", "snapshot_id"),
        Index(
            "uq_product_facts_snapshot_operation_key",
            "snapshot_id",
            "operation_key",
            unique=True,
            postgresql_where=text("operation_key IS NOT NULL"),
        ),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    snapshot_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("product_snapshots.id", ondelete="RESTRICT"), nullable=False
    )
    claim_type: Mapped[str] = mapped_column(String(64), nullable=False)
    claim: Mapped[str] = mapped_column(Text, nullable=False)
    value: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    evidence_kind: Mapped[str] = mapped_column(String(32), nullable=False)
    evidence_locator: Mapped[str] = mapped_column(Text, nullable=False)
    evidence_excerpt: Mapped[str] = mapped_column(Text, nullable=False)
    confidence: Mapped[Decimal] = mapped_column(Numeric(5, 4), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    operation_key: Mapped[str | None] = mapped_column(String(255))
    operation_input_digest: Mapped[str | None] = mapped_column(String(64))


class JobRecord(Base):
    __tablename__ = "jobs"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "job_type",
            "idempotency_key",
            name="uq_job_tenant_idempotency",
        ),
        Index("ix_jobs_tenant_created", "tenant_id", "created_at"),
        Index("ix_jobs_tenant_state_created", "tenant_id", "state", "created_at"),
        Index(
            "ix_jobs_tenant_result_id",
            "tenant_id",
            "result_id",
            postgresql_where=text("result_id IS NOT NULL"),
        ),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT", name="fk_jobs_tenant_id"),
        nullable=False,
    )
    job_type: Mapped[str] = mapped_column(String(32), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(255), nullable=False)
    state: Mapped[str] = mapped_column(String(32), nullable=False)
    input_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_code: Mapped[str | None] = mapped_column(String(64))
    error_detail: Mapped[str | None] = mapped_column(Text)
    result_id: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class OutboxEventRecord(Base):
    __tablename__ = "outbox_events"
    __table_args__ = (
        UniqueConstraint("job_id", "event_type", name="uq_outbox_events_job_type"),
        CheckConstraint(
            "event_type = 'job.dispatch.v1'",
            name="ck_outbox_events_type",
        ),
        CheckConstraint(
            "delivery_state IN ('pending', 'leased', 'published', 'dead')",
            name="ck_outbox_events_delivery_state",
        ),
        CheckConstraint(
            "delivery_attempt_count >= 0",
            name="ck_outbox_events_attempt_count",
        ),
        CheckConstraint(
            "manual_retry_count >= 0",
            name="ck_outbox_events_manual_retry_count",
        ),
        CheckConstraint(
            "(delivery_state = 'pending' AND lease_token IS NULL "
            "AND lease_expires_at IS NULL AND published_at IS NULL "
            "AND dead_letter_code IS NULL AND dead_lettered_at IS NULL) "
            "OR (delivery_state = 'leased' AND lease_token IS NOT NULL "
            "AND lease_expires_at IS NOT NULL AND published_at IS NULL "
            "AND dead_letter_code IS NULL AND dead_lettered_at IS NULL) "
            "OR (delivery_state = 'published' AND lease_token IS NULL "
            "AND lease_expires_at IS NULL AND published_at IS NOT NULL "
            "AND dead_letter_code IS NULL AND dead_lettered_at IS NULL) "
            "OR (delivery_state = 'dead' AND lease_token IS NULL "
            "AND lease_expires_at IS NULL AND published_at IS NULL "
            "AND dead_letter_code IS NOT NULL AND dead_lettered_at IS NOT NULL)",
            name="ck_outbox_events_delivery_fields",
        ),
        Index("ix_outbox_events_due", "delivery_state", "available_at", "id"),
        Index("ix_outbox_events_tenant_id", "tenant_id"),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT", name="fk_outbox_events_tenant_id"),
        nullable=False,
    )
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    job_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("jobs.id", ondelete="RESTRICT"), nullable=False
    )
    task_name: Mapped[str] = mapped_column(String(128), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    payload_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    delivery_state: Mapped[str] = mapped_column(String(16), nullable=False)
    delivery_attempt_count: Mapped[int] = mapped_column(Integer, nullable=False)
    delivery_cycle_started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    manual_retry_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_manual_retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    lease_token: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True))
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    dead_letter_code: Mapped[str | None] = mapped_column(String(64))
    dead_lettered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error_code: Mapped[str | None] = mapped_column(String(64))
    last_error_detail: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class JobEventRecord(Base):
    __tablename__ = "job_events"
    __table_args__ = (
        CheckConstraint("attempt_count >= 0", name="ck_job_events_attempt_count"),
        Index("ix_job_events_timeline", "job_id", "event_sequence"),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    job_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("jobs.id", ondelete="RESTRICT"), nullable=False
    )
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    from_state: Mapped[str | None] = mapped_column(String(32))
    to_state: Mapped[str] = mapped_column(String(32), nullable=False)
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False)
    error_code: Mapped[str | None] = mapped_column(String(64))
    error_detail: Mapped[str | None] = mapped_column(Text)
    event_sequence: Mapped[int] = mapped_column(
        BigInteger, nullable=False, server_default=text("nextval('job_event_sequence')")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class ImportAttemptRecord(Base):
    __tablename__ = "import_attempts"
    __table_args__ = (
        CheckConstraint(
            "stage IN ('started', 'parsed', 'succeeded', 'failed')",
            name="ck_import_attempts_stage",
        ),
        CheckConstraint("attempt_token >= 1", name="ck_import_attempts_token"),
        Index("ix_import_attempts_job", "job_id", "attempt_sequence"),
        Index("ix_import_attempts_source", "source_id", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    job_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("jobs.id", ondelete="RESTRICT"), nullable=False
    )
    source_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("product_sources.id", ondelete="RESTRICT"),
        nullable=False,
    )
    attempt_token: Mapped[int] = mapped_column(Integer, nullable=False)
    stage: Mapped[str] = mapped_column(String(16), nullable=False)
    source_url_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    resolution_digest: Mapped[str | None] = mapped_column(String(64))
    response_digest: Mapped[str | None] = mapped_column(String(64))
    snapshot_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("product_snapshots.id", ondelete="RESTRICT")
    )
    error_code: Mapped[str | None] = mapped_column(String(64))
    attempt_sequence: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
        server_default=text("nextval('import_attempt_sequence')"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class ScriptGenerationRecord(Base):
    __tablename__ = "script_generations"
    __table_args__ = (
        Index("ix_script_generations_snapshot_id", "snapshot_id"),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    snapshot_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("product_snapshots.id", ondelete="RESTRICT"), nullable=False
    )
    selected_fact_ids: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    excluded_fact_ids: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    configuration: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    pattern_key: Mapped[str] = mapped_column(String(64), nullable=False)
    pattern_version: Mapped[str] = mapped_column(String(32), nullable=False)
    provider: Mapped[str] = mapped_column(String(64), nullable=False)
    model: Mapped[str] = mapped_column(String(128), nullable=False)
    prompt_contract_version: Mapped[str] = mapped_column(String(32), nullable=False)
    input_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class ScriptVersionRecord(Base):
    __tablename__ = "script_versions"
    __table_args__ = (
        UniqueConstraint(
            "parent_version_id",
            "operation_key",
            name="uq_script_versions_parent_operation",
        ),
        CheckConstraint(
            "(revision_kind IS NULL AND actor_kind IS NULL AND reason_code IS NULL "
            "AND operation_key IS NULL AND operation_input_digest IS NULL) "
            "OR (revision_kind IS NOT NULL AND actor_kind IS NOT NULL "
            "AND reason_code IS NOT NULL AND operation_key IS NOT NULL "
            "AND operation_input_digest IS NOT NULL "
            "AND revision_kind = 'fact_rebind' AND actor_kind = 'local_operator' "
            "AND reason_code = 'fact_rebind')",
            name="ck_script_versions_fact_rebind_provenance",
        ),
        CheckConstraint(
            "canonical_version IN ('legacy_strip_v1', 'strict_v2')",
            name="ck_script_versions_canonical_version",
        ),
        Index("ix_script_versions_generation", "generation_id", "created_at"),
        Index(
            "ix_script_versions_parent_version_id",
            "parent_version_id",
            postgresql_where=text("parent_version_id IS NOT NULL"),
        ),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    generation_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("script_generations.id", ondelete="RESTRICT"), nullable=False
    )
    parent_version_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("script_versions.id", ondelete="RESTRICT")
    )
    draft: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    validation_report: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    revision_kind: Mapped[str | None] = mapped_column(String(32))
    actor_kind: Mapped[str | None] = mapped_column(String(32))
    reason_code: Mapped[str | None] = mapped_column(String(64))
    operation_key: Mapped[str | None] = mapped_column(String(255))
    operation_input_digest: Mapped[str | None] = mapped_column(String(64))
    canonical_version: Mapped[str] = mapped_column(
        String(24), nullable=False, server_default=text("'legacy_strip_v1'")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class StoryboardVersionRecord(Base):
    __tablename__ = "storyboard_versions"
    __table_args__ = (
        UniqueConstraint(
            "script_version_id",
            "operation_key",
            name="uq_storyboard_version_operation",
        ),
        CheckConstraint(
            "canonical_version IN ('legacy_strip_v1', 'strict_v2')",
            name="ck_storyboard_versions_canonical_version",
        ),
        Index("ix_storyboard_versions_snapshot_id", "snapshot_id"),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    script_version_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("script_versions.id", ondelete="RESTRICT"),
        nullable=False,
    )
    snapshot_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("product_snapshots.id", ondelete="RESTRICT"),
        nullable=False,
    )
    selected_fact_ids: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    excluded_fact_ids: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    pattern_key: Mapped[str] = mapped_column(String(64), nullable=False)
    pattern_version: Mapped[str] = mapped_column(String(32), nullable=False)
    phase_sequence: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    draft: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    validation_report: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    preflight_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    storyboard_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    preview_contract_version: Mapped[str] = mapped_column(String(32), nullable=False)
    canonical_version: Mapped[str] = mapped_column(
        String(24), nullable=False, server_default=text("'legacy_strip_v1'")
    )
    operation_key: Mapped[str] = mapped_column(String(255), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class StoryboardApprovalEventRecord(Base):
    __tablename__ = "storyboard_approval_events"
    __table_args__ = (
        CheckConstraint(
            "decision IN ('approved', 'rejected')",
            name="ck_storyboard_approval_event_decision",
        ),
        UniqueConstraint(
            "storyboard_id",
            "operation_key",
            name="uq_storyboard_approval_event_operation",
        ),
        Index(
            "ix_storyboard_approval_events_latest",
            "storyboard_id",
            "event_sequence",
        ),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    storyboard_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("storyboard_versions.id", ondelete="RESTRICT"),
        nullable=False,
    )
    decision: Mapped[str] = mapped_column(String(16), nullable=False)
    reason: Mapped[str | None] = mapped_column(Text)
    storyboard_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    preflight_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    approval_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    validation_report: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    operation_key: Mapped[str] = mapped_column(String(255), nullable=False)
    event_sequence: Mapped[int] = mapped_column(BigInteger, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
