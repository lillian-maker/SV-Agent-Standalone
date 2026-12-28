"""ORM models for batch variants, shared artifacts, batch SSE events, and tenant quotas (B8 / ADR 0028)."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.adapters.db.base import Base

_BATCH_STATUSES = (
    "'pending', 'running', 'paused_insufficient_credits', "
    "'completed', 'partial_completed', 'failed', 'cancelling', 'cancelled'"
)
_SHARED_KINDS = "'tts', 'video_clip', 'keyframe'"
_SHARED_STATUSES = "'pending', 'generating', 'succeeded', 'failed', 'cancelled', 'reconciling'"


class VideoBatchRecord(Base):
    __tablename__ = "video_batches"
    __table_args__ = (
        CheckConstraint(f"status IN ({_BATCH_STATUSES})", name="ck_vb_status"),
        CheckConstraint(
            "target_duration_seconds IN (15, 30)", name="ck_vb_target_duration"
        ),
        CheckConstraint("variant_count >= 1", name="ck_vb_variant_count"),
        CheckConstraint(
            "estimated_credits >= 0 AND gross_credits_without_sharing >= 0",
            name="ck_vb_credits_non_negative",
        ),
        CheckConstraint(
            "latest_stream_event_seq >= 0", name="ck_vb_stream_event_seq"
        ),
        Index(
            "ix_vb_tenant_updated_id",
            "tenant_id",
            text("updated_at DESC"),
            text("id DESC"),
        ),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT", name="fk_vb_tenant_id"),
        nullable=False,
    )
    product_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("product_sources.id", ondelete="RESTRICT", name="fk_vb_product_id"),
        nullable=False,
    )
    fact_snapshot_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("product_snapshots.id", ondelete="RESTRICT", name="fk_vb_fact_snapshot_id"),
        nullable=False,
    )
    title: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, server_default=text("'pending'")
    )
    pause_reason: Mapped[str | None] = mapped_column(String(64), nullable=True)
    target_duration_seconds: Mapped[int] = mapped_column(Integer, nullable=False)
    quality_tier: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default=text("'standard'")
    )
    voice_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    variant_count: Mapped[int] = mapped_column(Integer, nullable=False)
    estimated_credits: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    gross_credits_without_sharing: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    sell_price_card_version: Mapped[str] = mapped_column(String(64), nullable=False)
    latest_stream_event_seq: Mapped[int] = mapped_column(
        BigInteger, nullable=False, server_default=text("0")
    )
    created_by_user_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(255), nullable=True)
    batch_spec: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    cancel_requested_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class BatchSharedArtifactRecord(Base):
    __tablename__ = "batch_shared_artifacts"
    __table_args__ = (
        UniqueConstraint(
            "batch_id",
            "artifact_kind",
            "input_digest",
            name="uq_bsa_batch_kind_digest",
        ),
        CheckConstraint(f"artifact_kind IN ({_SHARED_KINDS})", name="ck_bsa_kind"),
        CheckConstraint(f"status IN ({_SHARED_STATUSES})", name="ck_bsa_status"),
        CheckConstraint("input_digest ~ '^[0-9a-f]{64}$'", name="ck_bsa_input_digest"),
        CheckConstraint("credits_charged >= 0", name="ck_bsa_credits_charged"),
        CheckConstraint("shared_across_count >= 1", name="ck_bsa_shared_count"),
        Index("ix_bsa_owner_project", "owner_project_id"),
        Index("ix_bsa_tenant_batch", "tenant_id", "batch_id"),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT", name="fk_bsa_tenant_id"),
        nullable=False,
    )
    batch_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("video_batches.id", ondelete="RESTRICT", name="fk_bsa_batch_id"),
        nullable=False,
    )
    artifact_kind: Mapped[str] = mapped_column(String(24), nullable=False)
    input_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    owner_project_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("video_projects.id", ondelete="RESTRICT", name="fk_bsa_owner_project_id"),
        nullable=False,
    )
    owner_shot_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("video_project_shots.id", ondelete="RESTRICT", name="fk_bsa_owner_shot_id"),
        nullable=True,
    )
    owner_shot_version_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey(
            "video_project_shot_versions.id",
            ondelete="RESTRICT",
            name="fk_bsa_owner_shot_ver_id",
        ),
        nullable=True,
    )
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, server_default=text("'pending'")
    )
    storage_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    duration_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    credits_charged: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    reservation_id: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True), nullable=True)
    shared_across_count: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("1")
    )
    consumer_project_ids: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class VideoBatchStreamEventRecord(Base):
    __tablename__ = "video_batch_stream_events"
    __table_args__ = (
        CheckConstraint("sequence >= 1", name="ck_vbse_sequence"),
        CheckConstraint("octet_length(event_type) BETWEEN 1 AND 64", name="ck_vbse_event_type"),
    )

    batch_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("video_batches.id", ondelete="RESTRICT", name="fk_vbse_batch_id"),
        primary_key=True,
    )
    sequence: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class TenantQuotaPolicyRecord(Base):
    """Append-only per-tenant quota override history (latest sequence wins)."""

    __tablename__ = "tenant_quota_policies"
    __table_args__ = (
        UniqueConstraint("tenant_id", "sequence", name="uq_tqp_tenant_sequence"),
        CheckConstraint("sequence >= 1", name="ck_tqp_sequence_positive"),
        CheckConstraint(
            "(daily_credit_limit IS NULL OR daily_credit_limit >= 0) "
            "AND (monthly_credit_limit IS NULL OR monthly_credit_limit >= 0) "
            "AND (single_run_credit_limit IS NULL OR single_run_credit_limit >= 0) "
            "AND (batch_credit_limit IS NULL OR batch_credit_limit >= 0) "
            "AND (max_variants_per_batch IS NULL OR max_variants_per_batch >= 1) "
            "AND (max_concurrent_projects IS NULL OR max_concurrent_projects >= 1) "
            "AND (max_concurrent_shots IS NULL OR max_concurrent_shots >= 1)",
            name="ck_tqp_limits_bounds",
        ),
        Index(
            "ix_tqp_tenant_seq_desc",
            "tenant_id",
            text("sequence DESC"),
        ),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT", name="fk_tqp_tenant_id"),
        nullable=False,
    )
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    quota_timezone: Mapped[str | None] = mapped_column(String(64), nullable=True)
    daily_credit_limit: Mapped[int | None] = mapped_column(Integer, nullable=True)
    monthly_credit_limit: Mapped[int | None] = mapped_column(Integer, nullable=True)
    single_run_credit_limit: Mapped[int | None] = mapped_column(Integer, nullable=True)
    batch_credit_limit: Mapped[int | None] = mapped_column(Integer, nullable=True)
    max_variants_per_batch: Mapped[int | None] = mapped_column(Integer, nullable=True)
    max_concurrent_projects: Mapped[int | None] = mapped_column(Integer, nullable=True)
    max_concurrent_shots: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source: Mapped[str] = mapped_column(
        String(32), nullable=False, server_default=text("'tenant_override'")
    )
    updated_by: Mapped[str] = mapped_column(String(128), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class TenantQuotaAuditEventRecord(Base):
    """Append-only audit trail for every tenant quota policy override."""

    __tablename__ = "tenant_quota_audit_events"
    __table_args__ = (
        Index("ix_tqae_tenant_created", "tenant_id", text("created_at DESC")),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT", name="fk_tqae_tenant_id"),
        nullable=False,
    )
    policy_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("tenant_quota_policies.id", ondelete="RESTRICT", name="fk_tqae_policy_id"),
        nullable=False,
    )
    actor_id: Mapped[str] = mapped_column(String(128), nullable=False)
    actor_channel: Mapped[str] = mapped_column(String(32), nullable=False)
    action: Mapped[str] = mapped_column(String(48), nullable=False)
    previous_policy: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    new_policy: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
