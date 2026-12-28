"""ORM models for Studio direct uploads, rate limits, SSE leases, idempotency, and cap overrides (B3)."""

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


class DirectUploadRecord(Base):
    __tablename__ = "direct_uploads"
    __table_args__ = (
        CheckConstraint(
            "purpose IN ('product_image', 'reference_video', 'shot_media')",
            name="ck_direct_uploads_purpose",
        ),
        CheckConstraint(
            "storage_backend IN ('local', 'cos')",
            name="ck_direct_uploads_backend",
        ),
        CheckConstraint(
            "status IN ('initiated', 'uploaded', 'verified', 'rejected', 'expired', 'purging', 'purged')",
            name="ck_direct_uploads_status",
        ),
        CheckConstraint(
            "declared_size_bytes >= 1 AND max_size_bytes >= declared_size_bytes",
            name="ck_direct_uploads_sizes",
        ),
        CheckConstraint(
            "actual_size_bytes IS NULL OR actual_size_bytes >= 0",
            name="ck_direct_uploads_actual_size",
        ),
        CheckConstraint(
            "sha256 IS NULL OR octet_length(sha256) = 64",
            name="ck_direct_uploads_sha256",
        ),
        UniqueConstraint("object_key", name="uq_direct_uploads_object_key"),
        Index("ix_direct_uploads_tenant_status", "tenant_id", "status", "expires_at"),
        Index("ix_direct_uploads_purge_due", "purpose", "status", "purge_after"),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT", name="fk_direct_uploads_tenant_id"),
        nullable=False,
    )
    object_key: Mapped[str] = mapped_column(Text, nullable=False)
    filename: Mapped[str] = mapped_column(String(180), nullable=False)
    declared_content_type: Mapped[str] = mapped_column(String(128), nullable=False)
    declared_size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    max_size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    purpose: Mapped[str] = mapped_column(String(32), nullable=False)
    storage_backend: Mapped[str] = mapped_column(String(16), nullable=False)
    signature_nonce: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default=text("'initiated'")
    )
    actual_size_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    verified_mime_type: Mapped[str | None] = mapped_column(String(128), nullable=True)
    sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    width: Mapped[int | None] = mapped_column(Integer, nullable=True)
    height: Mapped[int | None] = mapped_column(Integer, nullable=True)
    duration_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    purge_after: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    purged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    purge_deferred_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class TenantRateLimitWindowRecord(Base):
    __tablename__ = "tenant_rate_limit_windows"
    __table_args__ = (
        CheckConstraint("count >= 0", name="ck_trlw_count_non_negative"),
        Index("ix_trlw_expires_at", "expires_at"),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT", name="fk_trlw_tenant_id"),
        primary_key=True,
    )
    bucket_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    window_start: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), primary_key=True
    )
    count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class TenantSseConnectionRecord(Base):
    __tablename__ = "tenant_sse_connections"
    __table_args__ = (
        CheckConstraint(
            "(project_id IS NOT NULL) <> (batch_id IS NOT NULL)",
            name="ck_tsse_target_xor",
        ),
        Index("ix_tsse_tenant_expires", "tenant_id", "expires_at"),
        Index("ix_tsse_project", "project_id"),
        Index("ix_tsse_batch", "batch_id"),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT", name="fk_tsse_tenant_id"),
        nullable=False,
    )
    project_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("video_projects.id", ondelete="RESTRICT", name="fk_tsse_project_id"),
        nullable=True,
    )
    batch_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("video_batches.id", ondelete="RESTRICT", name="fk_tsse_batch_id"),
        nullable=True,
    )
    session_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    client_ip_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    connected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    heartbeat_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class StudioIdempotencyRecord(Base):
    __tablename__ = "studio_idempotency_records"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "operation",
            "idempotency_key",
            name="uq_studio_idem_tenant_op_key",
        ),
        CheckConstraint("request_digest ~ '^[0-9a-f]{64}$'", name="ck_studio_idem_digest"),
        Index("ix_studio_idem_expires_at", "expires_at"),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT", name="fk_studio_idem_tenant_id"),
        nullable=False,
    )
    operation: Mapped[str] = mapped_column(String(64), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(255), nullable=False)
    request_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    response_status: Mapped[int] = mapped_column(Integer, nullable=False)
    response_body: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class VideoProjectBudgetOverrideRecord(Base):
    __tablename__ = "video_project_budget_overrides"
    __table_args__ = (
        UniqueConstraint(
            "project_id",
            "idempotency_key",
            name="uq_vpbo_project_idempotency",
        ),
        CheckConstraint(
            "new_max_video_seconds >= previous_max_video_seconds "
            "AND new_max_credits >= previous_max_credits "
            "AND new_max_paid_submits >= previous_max_paid_submits",
            name="ck_vpbo_monotonic_widen",
        ),
        CheckConstraint(
            "estimated_additional_credits >= 0",
            name="ck_vpbo_estimated_credits_non_negative",
        ),
        Index("ix_vpbo_project_created", "project_id", text("created_at DESC"), text("id DESC")),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    project_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("video_projects.id", ondelete="RESTRICT", name="fk_vpbo_project_id"),
        nullable=False,
    )
    confirmed_by_user_id: Mapped[str] = mapped_column(String(128), nullable=False)
    confirmed_by_role: Mapped[str] = mapped_column(String(32), nullable=False)
    previous_max_video_seconds: Mapped[float] = mapped_column(Float, nullable=False)
    new_max_video_seconds: Mapped[float] = mapped_column(Float, nullable=False)
    previous_max_credits: Mapped[int] = mapped_column(Integer, nullable=False)
    new_max_credits: Mapped[int] = mapped_column(Integer, nullable=False)
    previous_max_paid_submits: Mapped[int] = mapped_column(Integer, nullable=False)
    new_max_paid_submits: Mapped[int] = mapped_column(Integer, nullable=False)
    estimated_additional_credits: Mapped[int] = mapped_column(Integer, nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(255), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
