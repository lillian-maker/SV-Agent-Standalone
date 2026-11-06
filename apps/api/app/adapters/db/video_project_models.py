from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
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
_STATUSES = "'draft', 'running', 'awaiting_approval', 'completed', 'failed'"


class VideoProjectRecord(Base):
    __tablename__ = "video_projects"
    __table_args__ = (
        CheckConstraint(f"scene_key IN ({_SCENE_KEYS})", name="ck_video_projects_scene"),
        CheckConstraint(f"status IN ({_STATUSES})", name="ck_video_projects_status"),
        CheckConstraint("current_step_index >= 0", name="ck_video_projects_step_index"),
        CheckConstraint("revision >= 1", name="ck_video_projects_revision"),
        CheckConstraint(
            "octet_length(title) BETWEEN 1 AND 500",
            name="ck_video_projects_title_size",
        ),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    scene_key: Mapped[str] = mapped_column(String(48), nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    brief: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    steps: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False)
    current_step_index: Mapped[int] = mapped_column(Integer, nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class VideoProjectEventRecord(Base):
    __tablename__ = "video_project_events"
    __table_args__ = (
        Index(
            "ix_video_project_events_project_sequence",
            "project_id",
            "sequence",
        ),
    )

    sequence: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    project_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("video_projects.id", ondelete="RESTRICT"),
        nullable=False,
    )
    event_type: Mapped[str] = mapped_column(String(48), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
