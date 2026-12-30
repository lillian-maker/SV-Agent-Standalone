"""ORM models for video project shots, append-only shot versions, and stream events."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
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
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.adapters.db.base import Base

_SHOT_STATUSES = "'pending', 'generating', 'succeeded', 'failed', 'cancelled', 'reconciling'"
_TRANSITIONS = "'none', 'fade', 'dissolve', 'wipe_left', 'slide_left'"
_SHOT_KINDS = "'standard_gen', 'avatar_talking_head', 'product_holding_live'"
_OWNER_SCOPES = "'platform', 'tenant'"


class VideoProjectShotRecord(Base):
    __tablename__ = "video_project_shots"
    __table_args__ = (
        CheckConstraint("position >= 1", name="ck_vps_position"),
        CheckConstraint(
            "duration_seconds BETWEEN 1 AND 15",
            name="ck_vps_duration_seconds",
        ),
        CheckConstraint(
            f"transition_type IN ({_TRANSITIONS})",
            name="ck_vps_transition_type",
        ),
        CheckConstraint(
            "transition_duration_seconds >= 0 AND transition_duration_seconds <= 1.00",
            name="ck_vps_transition_duration",
        ),
        CheckConstraint(
            "jsonb_typeof(bound_fact_ids) = 'array'",
            name="ck_vps_bound_fact_ids_array",
        ),
        CheckConstraint(f"status IN ({_SHOT_STATUSES})", name="ck_vps_status"),
        CheckConstraint(
            "current_version_number >= 0",
            name="ck_vps_current_version_number",
        ),
        CheckConstraint(f"shot_kind IN ({_SHOT_KINDS})", name="ck_vps_shot_kind"),
        CheckConstraint(
            f"avatar_owner_scope IS NULL OR avatar_owner_scope IN ({_OWNER_SCOPES})",
            name="ck_vps_avatar_owner_scope",
        ),
        CheckConstraint(
            f"voice_owner_scope IS NULL OR voice_owner_scope IN ({_OWNER_SCOPES})",
            name="ck_vps_voice_owner_scope",
        ),
        Index("ix_vps_project_position", "project_id", "position"),
        Index(
            "uq_vps_active_position",
            "project_id",
            "position",
            unique=True,
            postgresql_where=text("archived_at IS NULL"),
        ),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    project_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("video_projects.id", ondelete="RESTRICT", name="fk_vps_project_id"),
        nullable=False,
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    source_storyboard_shot_index: Mapped[int | None] = mapped_column(Integer, nullable=True)
    visual_prompt: Mapped[str] = mapped_column(Text, nullable=False)
    voiceover_text: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"))
    caption_text: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"))
    duration_seconds: Mapped[int] = mapped_column(Integer, nullable=False)
    transition_type: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default=text("'none'")
    )
    transition_duration_seconds: Mapped[Decimal] = mapped_column(
        Numeric(4, 2), nullable=False, server_default=text("0.50")
    )
    bound_fact_ids: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, server_default=text("'pending'")
    )
    current_version_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey(
            "video_project_shot_versions.id",
            ondelete="RESTRICT",
            name="fk_vps_current_version_id",
            use_alter=True,
        ),
        nullable=True,
    )
    current_version_number: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    invalidated_downstream: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    shot_kind: Mapped[str] = mapped_column(
        String(32), nullable=False, server_default=text("'standard_gen'")
    )
    avatar_asset_id: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True), nullable=True)
    avatar_owner_scope: Mapped[str | None] = mapped_column(String(16), nullable=True)
    voice_asset_id: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True), nullable=True)
    voice_owner_scope: Mapped[str | None] = mapped_column(String(16), nullable=True)
    locale: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default=text("'zh-CN'")
    )
    target_region: Mapped[str | None] = mapped_column(String(16), nullable=True)
    lip_sync_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class VideoProjectShotVersionRecord(Base):
    __tablename__ = "video_project_shot_versions"
    __table_args__ = (
        UniqueConstraint("shot_id", "version_number", name="uq_vpsv_shot_version"),
        UniqueConstraint("idempotency_key", name="uq_vpsv_idempotency_key"),
        CheckConstraint("version_number >= 1", name="ck_vpsv_version_number"),
        CheckConstraint(f"status IN ({_SHOT_STATUSES})", name="ck_vpsv_status"),
        CheckConstraint(
            "duration_seconds BETWEEN 1 AND 15",
            name="ck_vpsv_duration_seconds",
        ),
        CheckConstraint(
            "requested_provider_duration_seconds IS NULL "
            "OR requested_provider_duration_seconds >= 1",
            name="ck_vpsv_provider_duration",
        ),
        CheckConstraint(
            "jsonb_typeof(bound_fact_ids_snapshot) = 'array'",
            name="ck_vpsv_bound_facts_array",
        ),
        CheckConstraint(
            "jsonb_typeof(degraded_fields) = 'array'",
            name="ck_vpsv_degraded_fields_array",
        ),
        CheckConstraint(
            "input_digest ~ '^[0-9a-f]{64}$'",
            name="ck_vpsv_input_digest",
        ),
        CheckConstraint(
            "octet_length(idempotency_key) BETWEEN 1 AND 128",
            name="ck_vpsv_idempotency_key_size",
        ),
        CheckConstraint(
            "credits_reserved >= 0 AND credits_settled >= 0 AND credits_released >= 0",
            name="ck_vpsv_credits_non_negative",
        ),
        CheckConstraint(f"shot_kind IN ({_SHOT_KINDS})", name="ck_vpsv_shot_kind"),
        CheckConstraint(
            f"avatar_owner_scope IS NULL OR avatar_owner_scope IN ({_OWNER_SCOPES})",
            name="ck_vpsv_avatar_owner_scope",
        ),
        CheckConstraint(
            f"voice_owner_scope IS NULL OR voice_owner_scope IN ({_OWNER_SCOPES})",
            name="ck_vpsv_voice_owner_scope",
        ),
        Index("ix_vpsv_project_status", "project_id", "status"),
        Index(
            "uq_vpsv_shot_active",
            "shot_id",
            unique=True,
            postgresql_where=text("status IN ('pending', 'generating', 'reconciling')"),
        ),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    shot_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("video_project_shots.id", ondelete="RESTRICT", name="fk_vpsv_shot_id"),
        nullable=False,
    )
    project_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("video_projects.id", ondelete="RESTRICT", name="fk_vpsv_project_id"),
        nullable=False,
    )
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    prompt_snapshot: Mapped[str] = mapped_column(Text, nullable=False)
    voiceover_snapshot: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"))
    caption_snapshot: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"))
    duration_seconds: Mapped[int] = mapped_column(Integer, nullable=False)
    requested_provider_duration_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    bound_fact_ids_snapshot: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    model: Mapped[str | None] = mapped_column(String(128), nullable=True)
    resolution: Mapped[str | None] = mapped_column(String(32), nullable=True)
    aspect_ratio: Mapped[str | None] = mapped_column(String(16), nullable=True)
    seed: Mapped[int | None] = mapped_column(Integer, nullable=True)
    consistency_mode: Mapped[str] = mapped_column(
        String(32), nullable=False, server_default=text("'text_only'")
    )
    degraded_fields: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    input_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    keyframe_storage_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    keyframe_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    clip_storage_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    clip_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    clip_duration_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    tts_storage_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    tts_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    tts_duration_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    credits_reserved: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    credits_settled: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    credits_released: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    regenerate_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    shared_artifact_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey(
            "batch_shared_artifacts.id",
            ondelete="RESTRICT",
            name="fk_vpsv_shared_artifact_id",
            use_alter=True,
        ),
        nullable=True,
    )
    is_shared_consumer: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    crop_anchor: Mapped[str | None] = mapped_column(String(16), nullable=True)
    shot_kind: Mapped[str] = mapped_column(
        String(32), nullable=False, server_default=text("'standard_gen'")
    )
    avatar_asset_id: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True), nullable=True)
    avatar_owner_scope: Mapped[str | None] = mapped_column(String(16), nullable=True)
    voice_asset_id: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True), nullable=True)
    voice_owner_scope: Mapped[str | None] = mapped_column(String(16), nullable=True)
    locale: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default=text("'zh-CN'")
    )
    target_region: Mapped[str | None] = mapped_column(String(16), nullable=True)
    lip_sync_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    lip_sync_storage_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    lip_sync_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    execution_lease_token: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), nullable=True
    )
    execution_lease_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class VideoProjectStreamEventRecord(Base):
    __tablename__ = "video_project_stream_events"
    __table_args__ = (
        CheckConstraint("sequence >= 1", name="ck_vpse_sequence"),
        CheckConstraint("octet_length(event_type) BETWEEN 1 AND 48", name="ck_vpse_event_type"),
    )

    project_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("video_projects.id", ondelete="RESTRICT", name="fk_vpse_project_id"),
        primary_key=True,
    )
    sequence: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    event_type: Mapped[str] = mapped_column(String(48), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
