"""Immutable delivery envelope ORM model (B5 / AD-7 / migration 0036)."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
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


class VideoDeliveryEnvelopeRecord(Base):
    __tablename__ = "video_delivery_envelopes"
    __table_args__ = (
        CheckConstraint("version >= 1", name="ck_vde_version_positive"),
        CheckConstraint("octet_length(content_hash) = 64", name="ck_vde_content_hash_len"),
        CheckConstraint(
            "acceptance_status IN ('pending_review', 'accepted', 'rework_required', 'rejected')",
            name="ck_vde_acceptance_status",
        ),
        UniqueConstraint("artifact_id", name="uq_vde_artifact_id"),
        UniqueConstraint("project_id", "version", name="uq_vde_project_version"),
        UniqueConstraint("project_id", "content_hash", name="uq_vde_project_content_hash"),
        Index(
            "ix_vde_tenant_project_version",
            "tenant_id",
            "project_id",
            text("version DESC"),
        ),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT", name="fk_vde_tenant_id"),
        nullable=False,
    )
    project_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("video_projects.id", ondelete="RESTRICT", name="fk_vde_project_id"),
        nullable=False,
    )
    artifact_id: Mapped[str] = mapped_column(String(128), nullable=False)
    stage_id: Mapped[str] = mapped_column(String(32), nullable=False)
    producer_role_label: Mapped[str] = mapped_column(String(128), nullable=False)
    schema_ver: Mapped[str] = mapped_column(String(64), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    supersedes_artifact_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    evidence_refs: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    known_unknowns: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    acceptance_status: Mapped[str] = mapped_column(String(32), nullable=False)
    context_pointers: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    assembly_storage_path: Mapped[str] = mapped_column(Text, nullable=False)
    ai_disclosure: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
