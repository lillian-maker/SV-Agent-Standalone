from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    Boolean,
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

_SCENE_KEYS = (
    "'product_direct', 'brand_campaign', 'influencer_remix', "
    "'live_shoot_to_video', 'brand_vlog', 'fast_mode'"
)
_STATUSES = "'queued', 'submitted', 'running', 'succeeded', 'failed', 'cancelled'"
_MODELS = (
    "'minimax-video-h3', 'kling-video-v3', 'kling-video-v4', "
    "'kling-video-motion-control-v3.0', 'pixverse-video-c1'"
)


class VideoGenerationRecord(Base):
    __tablename__ = "video_generations"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "idempotency_key",
            name="uq_video_generations_tenant_idempotency",
        ),
        Index("ix_video_generations_tenant_created", "tenant_id", "created_at"),
        Index(
            "ix_video_generations_tenant_status_created",
            "tenant_id",
            "status",
            "created_at",
        ),
        CheckConstraint(f"scene_key IN ({_SCENE_KEYS})", name="ck_video_generations_scene"),
        CheckConstraint(f"status IN ({_STATUSES})", name="ck_video_generations_status"),
        CheckConstraint(f"model IN ({_MODELS})", name="ck_video_generations_model"),
        CheckConstraint(
            f"fallback_model IN ({_MODELS})",
            name="ck_video_generations_fallback_model",
        ),
        CheckConstraint("duration_seconds > 0", name="ck_video_generations_duration"),
        CheckConstraint("revision >= 1", name="ck_video_generations_revision"),
        CheckConstraint(
            "octet_length(prompt) BETWEEN 1 AND 20000",
            name="ck_video_generations_prompt_size",
        ),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT", name="fk_video_generations_tenant_id"),
        nullable=False,
    )
    idempotency_key: Mapped[str] = mapped_column(String(255), nullable=False)
    input_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    scene_key: Mapped[str] = mapped_column(String(48), nullable=False)
    prompt: Mapped[str] = mapped_column(Text, nullable=False)
    requested_model: Mapped[str | None] = mapped_column(String(100))
    model: Mapped[str] = mapped_column(String(100), nullable=False)
    fallback_model: Mapped[str] = mapped_column(String(100), nullable=False)
    duration_seconds: Mapped[int] = mapped_column(Integer, nullable=False)
    resolution: Mapped[str] = mapped_column(String(16), nullable=False)
    aspect_ratio: Mapped[str] = mapped_column(String(16), nullable=False)
    audio: Mapped[bool] = mapped_column(Boolean, nullable=False)
    inputs: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    provider: Mapped[str | None] = mapped_column(String(32))
    provider_task_id: Mapped[str | None] = mapped_column(String(255))
    artifact: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    error_code: Mapped[str | None] = mapped_column(String(64))
    error_message: Mapped[str | None] = mapped_column(Text)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class VideoGenerationEventRecord(Base):
    __tablename__ = "video_generation_events"
    __table_args__ = (
        Index(
            "ix_video_generation_events_generation_sequence",
            "generation_id",
            "sequence",
        ),
    )

    sequence: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    generation_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("video_generations.id", ondelete="RESTRICT"),
        nullable=False,
    )
    event_type: Mapped[str] = mapped_column(String(48), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
