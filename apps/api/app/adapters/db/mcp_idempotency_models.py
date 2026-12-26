"""ORM model for tenant-scoped persistent MCP idempotency records (CF-01)."""

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.adapters.db.base import Base


class McpIdempotencyRecord(Base):
    __tablename__ = "mcp_idempotency_records"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "idempotency_key",
            name="uq_mcp_idempotency_tenant_key",
        ),
        Index("ix_mcp_idempotency_expires_at", "expires_at"),
        CheckConstraint(
            "octet_length(idempotency_key) BETWEEN 1 AND 255",
            name="ck_mcp_idempotency_key_size",
        ),
        CheckConstraint(
            "status IN ('pending', 'completed')",
            name="ck_mcp_idempotency_status",
        ),
        CheckConstraint(
            "(status = 'pending' AND run_id IS NULL AND response_payload IS NULL) "
            "OR (status = 'completed' AND run_id IS NOT NULL AND response_payload IS NOT NULL)",
            name="ck_mcp_idempotency_status_fields",
        ),
        CheckConstraint(
            "expires_at > created_at",
            name="ck_mcp_idempotency_expires_after_created",
        ),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey(
            "tenants.id",
            ondelete="RESTRICT",
            name="fk_mcp_idempotency_records_tenant_id",
        ),
        nullable=False,
    )
    idempotency_key: Mapped[str] = mapped_column(String(255), nullable=False)
    quote_id: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    run_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    response_payload: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB(none_as_null=True),
        nullable=True,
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
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
