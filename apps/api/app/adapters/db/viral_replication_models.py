"""ORM models for B7 viral replication jobs, immutable contracts, artifacts, and outbox (AD-10)."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.adapters.db.base import Base


class ViralReplicationJobRecord(Base):
    """Direct tenant-owned viral replication job head (B7 / AD-10)."""

    __tablename__ = "viral_replication_jobs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('draft', 'decomposing', 'decomposed', 'contract_frozen', "
            "'adapting', 'adapted', 'failed', 'cancelled', 'reconciling')",
            name="ck_vrj_status",
        ),
        CheckConstraint(
            "target_duration_seconds IN (15, 30)",
            name="ck_vrj_target_duration",
        ),
        CheckConstraint(
            "octet_length(reference_sha256) = 64",
            name="ck_vrj_reference_sha256",
        ),
        UniqueConstraint(
            "tenant_id",
            "idempotency_key",
            name="uq_vrj_tenant_idempotency",
        ),
        Index("ix_vrj_tenant_updated_id", "tenant_id", "updated_at", "id"),
        Index("ix_vrj_upload_status", "reference_upload_id", "status"),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT", name="fk_vrj_tenant_id"),
        nullable=False,
    )
    reference_upload_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("direct_uploads.id", ondelete="RESTRICT", name="fk_vrj_reference_upload_id"),
        nullable=False,
    )
    reference_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    reference_duration_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    product_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("product_sources.id", ondelete="RESTRICT", name="fk_vrj_product_id"),
        nullable=True,
    )
    snapshot_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("product_snapshots.id", ondelete="RESTRICT", name="fk_vrj_snapshot_id"),
        nullable=True,
    )
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, server_default=text("'draft'")
    )
    primary_mechanism: Mapped[str | None] = mapped_column(String(64), nullable=True)
    selected_component: Mapped[str | None] = mapped_column(String(64), nullable=True)
    target_duration_seconds: Mapped[int] = mapped_column(Integer, nullable=False)
    aspect_ratio: Mapped[str] = mapped_column(String(16), nullable=False)
    language: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default=text("'zh-CN'")
    )
    sell_price_card_version: Mapped[str] = mapped_column(String(64), nullable=False)
    rights_declaration: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    # Minimal anti-copy fingerprints ONLY (normalized n-gram hashes, time ranges, dHashes,
    # deterministic audio fingerprint). Raw transcript / OCR text is NEVER stored here.
    source_fingerprints: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    originality_report: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    decompose_reservation_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), nullable=True
    )
    decompose_idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    decompose_credits: Mapped[int | None] = mapped_column(Integer, nullable=True)
    adapt_reservation_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), nullable=True
    )
    adapt_idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    adapt_credits: Mapped[int | None] = mapped_column(Integer, nullable=True)
    script_generation_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey(
            "script_generations.id",
            ondelete="RESTRICT",
            name="fk_vrj_script_generation_id",
        ),
        nullable=True,
    )
    script_version_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey(
            "script_versions.id",
            ondelete="RESTRICT",
            name="fk_vrj_script_version_id",
        ),
        nullable=True,
    )
    storyboard_version_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey(
            "storyboard_versions.id",
            ondelete="RESTRICT",
            name="fk_vrj_storyboard_version_id",
        ),
        nullable=True,
    )
    video_project_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey(
            "video_projects.id",
            ondelete="RESTRICT",
            name="fk_vrj_video_project_id",
        ),
        nullable=True,
    )
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_detail: Mapped[str | None] = mapped_column(String(500), nullable=True)
    idempotency_key: Mapped[str] = mapped_column(String(255), nullable=False)
    created_by_user_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ViralReplicationContractRecord(Base):
    """Immutable frozen replication contract (DB trigger forbids UPDATE and DELETE)."""

    __tablename__ = "viral_replication_contracts"
    __table_args__ = (
        UniqueConstraint("job_id", name="uq_vrc_job_id"),
        CheckConstraint("octet_length(content_digest) = 64", name="ck_vrc_content_digest"),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    job_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("viral_replication_jobs.id", ondelete="RESTRICT", name="fk_vrc_job_id"),
        nullable=False,
    )
    primary_mechanism: Mapped[str] = mapped_column(String(64), nullable=False)
    selected_component: Mapped[str] = mapped_column(String(64), nullable=False)
    frozen_components: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    execution_budget: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    rights_declaration: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    stop_conditions: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    selected_fact_ids: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    excluded_fact_ids: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    unsupported_claims: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    content_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    artifact_payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    frozen_by_user_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    frozen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ViralReplicationArtifactRecord(Base):
    """Append-only canonical viral replication artifacts (DB trigger forbids UPDATE/DELETE)."""

    __tablename__ = "viral_replication_artifacts"
    __table_args__ = (
        UniqueConstraint("job_id", "artifact_type", "version", name="uq_vra_job_type_version"),
        CheckConstraint("version >= 1", name="ck_vra_version"),
        CheckConstraint("octet_length(content_digest) = 64", name="ck_vra_content_digest"),
        CheckConstraint(
            "artifact_type IN ('reference_bundle', 'decomposition_map', 'pattern_hypothesis', "
            "'replication_plan', 'fact_map', 'replication_contract', 'adaptation_package', "
            "'media_integrity_record', 'replication_finding')",
            name="ck_vra_artifact_type",
        ),
        Index("ix_vra_job_type", "job_id", "artifact_type", "version"),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    job_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("viral_replication_jobs.id", ondelete="RESTRICT", name="fk_vra_job_id"),
        nullable=False,
    )
    artifact_type: Mapped[str] = mapped_column(String(48), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    schema_version: Mapped[str] = mapped_column(String(64), nullable=False)
    content_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ViralReplicationOutboxEventRecord(Base):
    """Durable transactional outbox for async viral replication decompose/adapt dispatch."""

    __tablename__ = "viral_replication_outbox_events"
    __table_args__ = (
        UniqueConstraint("job_id", "event_type", name="uq_vroe_job_event_type"),
        CheckConstraint(
            "event_type IN ('viral_replication.decompose.v1', 'viral_replication.adapt.v1')",
            name="ck_vroe_event_type",
        ),
        CheckConstraint(
            "delivery_state IN ('pending', 'leased', 'published', 'dead')",
            name="ck_vroe_delivery_state",
        ),
        CheckConstraint("delivery_attempt_count >= 0", name="ck_vroe_attempt_count"),
        Index(
            "ix_vroe_due",
            "delivery_state",
            "next_attempt_at",
            postgresql_where=text("delivery_state IN ('pending', 'leased')"),
        ),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT", name="fk_vroe_tenant_id"),
        nullable=False,
    )
    job_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("viral_replication_jobs.id", ondelete="RESTRICT", name="fk_vroe_job_id"),
        nullable=False,
    )
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    task_name: Mapped[str] = mapped_column(String(128), nullable=False)
    delivery_state: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default=text("'pending'")
    )
    delivery_attempt_count: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    lease_token: Mapped[str | None] = mapped_column(String(64), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    dead_letter_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    dead_lettered_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    last_error_detail: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
