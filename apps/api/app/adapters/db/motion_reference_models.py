from __future__ import annotations

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.adapters.db.base import Base


class MotionReferencePresetRecord(Base):
    __tablename__ = "motion_reference_presets"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "preset_key",
            name="uq_motion_reference_presets_tenant_key",
        ),
        CheckConstraint(
            "length(btrim(object_key)) > 0 AND object_key !~* '^https?://'",
            name="ck_mrp_object_key_no_url",
        ),
        CheckConstraint(
            "storage_scope IN ('tenant', 'raw')",
            name="ck_mrp_storage_scope",
        ),
        CheckConstraint(
            "duration_seconds > 0",
            name="ck_mrp_duration_positive",
        ),
        Index(
            "ix_motion_reference_presets_tenant_active",
            "tenant_id",
            "is_active",
        ),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid4)
    tenant_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    preset_key: Mapped[str] = mapped_column(String(128), nullable=False)
    label: Mapped[str] = mapped_column(String(160), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    object_key: Mapped[str] = mapped_column(String(512), nullable=False)
    storage_scope: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        default="tenant",
        server_default="tenant",
    )
    duration_seconds: Mapped[float] = mapped_column(Float, nullable=False)
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default="true",
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
