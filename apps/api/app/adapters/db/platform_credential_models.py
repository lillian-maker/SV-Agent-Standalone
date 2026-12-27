"""Global governance ORM model for platform-managed provider credentials (B4 / AD-6).

SECURITY INVARIANTS:
- NO tenant_id column (global platform governance table, registered in GOVERNANCE_TABLES).
- NO key_last4 column (impossible to leak even the last 4 chars of platform credentials).
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, Integer, String, Text, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.adapters.db.base import Base


class PlatformManagedCredentialRecord(Base):
    __tablename__ = "platform_managed_credentials"

    provider_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    base_url: Mapped[str] = mapped_column(String(512), nullable=False)
    model: Mapped[str] = mapped_column(String(128), nullable=False)
    encrypted_api_key: Mapped[str] = mapped_column(Text, nullable=False)
    enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    revision: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("1")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
