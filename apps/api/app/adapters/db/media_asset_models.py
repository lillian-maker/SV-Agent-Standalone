from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    Boolean,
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

_SCENE_KEYS = (
    "'product_direct', 'brand_campaign', 'influencer_remix', "
    "'live_shoot_to_video', 'brand_vlog', 'fast_mode'"
)
_ASSET_KINDS = (
    "'keyframe_image', 'thumbnail_image', 'voiceover_audio', "
    "'subtitle_track', 'video_clip', 'final_video'"
)
_STEP_KEYS = (
    "'keyframe_images', 'thumbnail_images', 'tts_audio', "
    "'seedance_clips', 'assemble_final'"
)
_STORAGE_STATUSES = "'available', 'local_only_degraded', 'missing_artifact'"
_REVIEW_VERDICTS = "'pending', 'passed', 'rejected', 'needs_revision'"
_TECHNICAL_VERDICTS = "'pass', 'warn', 'fail'"
_HUMAN_DECISIONS = "'pass', 'revise', 'reject'"
_RIGHTS_STATUSES = "'unverified', 'authorized', 'restricted', 'expired', 'revoked'"
_RENDITION_ROLES = (
    "'original', 'preview_contact_sheet', 'subtitle_sidecar', 'proxy_thumbnail'"
)
_EVENT_TYPES = (
    "'registered', 'backfilled', 'review_synced', 'tags_updated', "
    "'rights_updated', 'title_updated', 'archived', 'unarchived', 'reused'"
)


class MediaAssetRecord(Base):
    __tablename__ = "media_assets"
    __table_args__ = (
        CheckConstraint(f"asset_kind IN ({_ASSET_KINDS})", name="ck_media_assets_kind"),
        CheckConstraint(f"scene_key IN ({_SCENE_KEYS})", name="ck_media_assets_scene"),
        CheckConstraint(f"step_key IN ({_STEP_KEYS})", name="ck_media_assets_step_key"),
        CheckConstraint("step_revision >= 1", name="ck_media_assets_step_revision"),
        CheckConstraint("artifact_index >= 0", name="ck_media_assets_artifact_index"),
        CheckConstraint(
            f"storage_status IN ({_STORAGE_STATUSES})",
            name="ck_media_assets_storage_status",
        ),
        CheckConstraint(
            "(storage_status = 'missing_artifact' "
            "AND (sha256 IS NULL OR sha256 ~ '^[0-9a-f]{64}$') "
            "AND (size_bytes IS NULL OR size_bytes >= 0)) "
            "OR (storage_status <> 'missing_artifact' "
            "AND sha256 IS NOT NULL AND sha256 ~ '^[0-9a-f]{64}$' "
            "AND size_bytes IS NOT NULL AND size_bytes > 0)",
            name="ck_media_assets_content_integrity",
        ),
        CheckConstraint(
            "duration_seconds IS NULL OR duration_seconds >= 0",
            name="ck_media_assets_duration",
        ),
        CheckConstraint("width IS NULL OR width > 0", name="ck_media_assets_width"),
        CheckConstraint("height IS NULL OR height > 0", name="ck_media_assets_height"),
        CheckConstraint(
            "content_duplicate_of_id IS NULL OR content_duplicate_of_id <> id",
            name="ck_media_assets_no_self_duplicate",
        ),
        CheckConstraint(
            "octet_length(title) BETWEEN 1 AND 500",
            name="ck_media_assets_title_size",
        ),
        CheckConstraint(
            "jsonb_typeof(tags) = 'array'",
            name="ck_media_assets_tags_array",
        ),
        CheckConstraint(
            f"review_verdict IN ({_REVIEW_VERDICTS})",
            name="ck_media_assets_review_verdict",
        ),
        CheckConstraint(
            f"technical_verdict IS NULL OR technical_verdict IN ({_TECHNICAL_VERDICTS})",
            name="ck_media_assets_technical_verdict",
        ),
        CheckConstraint(
            f"human_review_decision IS NULL OR human_review_decision IN ({_HUMAN_DECISIONS})",
            name="ck_media_assets_human_decision",
        ),
        CheckConstraint(
            f"rights_status IN ({_RIGHTS_STATUSES})",
            name="ck_media_assets_rights_status",
        ),
        CheckConstraint(
            "rights_note IS NULL OR octet_length(rights_note) <= 1000",
            name="ck_media_assets_rights_note_size",
        ),
        UniqueConstraint(
            "source_project_id",
            "step_key",
            "step_revision",
            "asset_kind",
            "artifact_index",
            name="uq_media_assets_project_step_rev_idx",
        ),
        # Ascending B-Tree indexes support ORDER BY created_at DESC, id DESC via backward scan
        # with zero Alembic reflection drift.
        Index("ix_media_assets_tenant_created", "tenant_id", "created_at", "id"),
        Index(
            "ix_media_assets_tenant_product_created",
            "tenant_id",
            "product_id",
            "created_at",
            "id",
        ),
        Index(
            "ix_media_assets_tenant_scene_created",
            "tenant_id",
            "scene_key",
            "created_at",
            "id",
        ),
        Index(
            "ix_media_assets_tenant_review_created",
            "tenant_id",
            "review_verdict",
            "created_at",
            "id",
        ),
        Index(
            "ix_media_assets_tenant_rights_created",
            "tenant_id",
            "rights_status",
            "rights_expires_at",
            "created_at",
            "id",
        ),
        Index(
            "ix_media_assets_tenant_kind_created",
            "tenant_id",
            "asset_kind",
            "created_at",
            "id",
        ),
        Index("ix_media_assets_tenant_sha256", "tenant_id", "sha256"),
        Index("ix_media_assets_tags_gin", "tags", postgresql_using="gin"),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT", name="fk_media_assets_tenant_id"),
        nullable=False,
    )
    asset_kind: Mapped[str] = mapped_column(String(32), nullable=False)
    source_project_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey(
            "video_projects.id",
            ondelete="RESTRICT",
            name="fk_media_assets_source_project_id",
        ),
        nullable=False,
    )
    product_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey(
            "product_sources.id",
            ondelete="RESTRICT",
            name="fk_media_assets_product_id",
        ),
        nullable=True,
    )
    fact_snapshot_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey(
            "product_snapshots.id",
            ondelete="RESTRICT",
            name="fk_media_assets_fact_snapshot_id",
        ),
        nullable=True,
    )
    scene_key: Mapped[str] = mapped_column(String(48), nullable=False)
    step_key: Mapped[str] = mapped_column(String(64), nullable=False)
    step_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    artifact_index: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    provider: Mapped[str | None] = mapped_column(String(64), nullable=True)
    model: Mapped[str | None] = mapped_column(String(128), nullable=True)
    sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    size_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    mime_type: Mapped[str] = mapped_column(String(128), nullable=False)
    duration_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    width: Mapped[int | None] = mapped_column(Integer, nullable=True)
    height: Mapped[int | None] = mapped_column(Integer, nullable=True)
    has_audio: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    object_key: Mapped[str] = mapped_column(Text, nullable=False)
    storage_status: Mapped[str] = mapped_column(
        String(32), nullable=False, server_default=text("'available'")
    )
    content_duplicate_of_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey(
            "media_assets.id",
            ondelete="RESTRICT",
            name="fk_media_assets_duplicate_of_id",
        ),
        nullable=True,
    )
    source_asset_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey(
            "media_assets.id",
            ondelete="RESTRICT",
            name="fk_media_assets_source_asset_id",
        ),
        nullable=True,
    )
    title: Mapped[str] = mapped_column(Text, nullable=False)
    tags: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    review_verdict: Mapped[str] = mapped_column(
        String(24), nullable=False, server_default=text("'pending'")
    )
    technical_verdict: Mapped[str | None] = mapped_column(String(16), nullable=True)
    human_review_decision: Mapped[str | None] = mapped_column(String(16), nullable=True)
    reviewed_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    rights_status: Mapped[str] = mapped_column(
        String(24), nullable=False, server_default=text("'unverified'")
    )
    rights_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    rights_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    archived_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_by_user_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class AssetRenditionRecord(Base):
    __tablename__ = "asset_renditions"
    __table_args__ = (
        CheckConstraint(
            f"rendition_role IN ({_RENDITION_ROLES})",
            name="ck_asset_renditions_role",
        ),
        CheckConstraint(
            f"storage_status IN ({_STORAGE_STATUSES})",
            name="ck_asset_renditions_storage_status",
        ),
        CheckConstraint(
            "sha256 IS NULL OR sha256 ~ '^[0-9a-f]{64}$'",
            name="ck_asset_renditions_sha256",
        ),
        CheckConstraint(
            "size_bytes IS NULL OR size_bytes >= 0",
            name="ck_asset_renditions_size_bytes",
        ),
        UniqueConstraint(
            "asset_id",
            "rendition_role",
            name="uq_asset_renditions_asset_role",
        ),
        Index(
            "uq_asset_renditions_primary",
            "asset_id",
            unique=True,
            postgresql_where=text("is_primary = true"),
        ),
        Index(
            "ix_asset_renditions_asset_created",
            "asset_id",
            "created_at",
        ),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    asset_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("media_assets.id", ondelete="RESTRICT", name="fk_asset_renditions_asset_id"),
        nullable=False,
    )
    rendition_role: Mapped[str] = mapped_column(String(32), nullable=False)
    object_key: Mapped[str] = mapped_column(Text, nullable=False)
    sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    size_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    mime_type: Mapped[str] = mapped_column(String(128), nullable=False)
    storage_status: Mapped[str] = mapped_column(
        String(32), nullable=False, server_default=text("'available'")
    )
    duration_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    width: Mapped[int | None] = mapped_column(Integer, nullable=True)
    height: Mapped[int | None] = mapped_column(Integer, nullable=True)
    video_codec: Mapped[str | None] = mapped_column(String(32), nullable=True)
    has_audio: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    is_primary: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class MediaAssetEventRecord(Base):
    __tablename__ = "media_asset_events"
    __table_args__ = (
        CheckConstraint(
            f"event_type IN ({_EVENT_TYPES})",
            name="ck_media_asset_events_type",
        ),
        Index(
            "ix_media_asset_events_asset_sequence",
            "asset_id",
            "sequence",
        ),
    )

    sequence: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    asset_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("media_assets.id", ondelete="RESTRICT", name="fk_media_asset_events_asset_id"),
        nullable=False,
    )
    event_type: Mapped[str] = mapped_column(String(32), nullable=False)
    actor_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    payload: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
