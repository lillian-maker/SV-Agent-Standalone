from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.adapters.db.base import Base


class WebSessionRecord(Base):
    """Server-side web BFF session store (hashes only, zero raw tokens/SIDs)."""

    __tablename__ = "web_sessions"
    __table_args__ = (
        UniqueConstraint("session_id_hash", name="uq_web_sessions_sid_hash"),
        CheckConstraint(
            "octet_length(session_id_hash) = 64",
            name="ck_web_sessions_sid_hash_len",
        ),
        CheckConstraint(
            "octet_length(csrf_salt) >= 16",
            name="ck_web_sessions_csrf_salt_len",
        ),
        CheckConstraint(
            "auth_method IN ('oidc_pkce', 'launch_ticket')",
            name="ck_web_sessions_auth_method",
        ),
        CheckConstraint(
            "octet_length(ip_hash) = 64",
            name="ck_web_sessions_ip_hash_len",
        ),
        CheckConstraint(
            "octet_length(ua_hash) = 64",
            name="ck_web_sessions_ua_hash_len",
        ),
        CheckConstraint(
            "idle_expires_at <= absolute_expires_at",
            name="ck_web_sessions_idle_le_abs",
        ),
        Index(
            "ix_web_sessions_user_active",
            "user_id",
            "last_seen_at",
            postgresql_where=text("revoked_at IS NULL"),
        ),
        Index("ix_web_sessions_expires", "absolute_expires_at"),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    session_id_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    user_id: Mapped[str] = mapped_column(
        String(128),
        ForeignKey(
            "identity_users.id",
            ondelete="RESTRICT",
            name="fk_web_sessions_user_id",
        ),
        nullable=False,
    )
    current_tenant_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey(
            "tenants.id",
            ondelete="RESTRICT",
            name="fk_web_sessions_current_tenant_id",
        ),
        nullable=False,
    )
    csrf_salt: Mapped[str] = mapped_column(String(64), nullable=False)
    display_name: Mapped[str] = mapped_column(String(120), nullable=False)
    email_masked: Mapped[str | None] = mapped_column(String(128), nullable=True)
    auth_method: Mapped[str] = mapped_column(String(24), nullable=False)
    ip_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    ua_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    idle_expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    absolute_expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    revoked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    revoked_reason: Mapped[str | None] = mapped_column(String(64), nullable=True)
    rotated_to_session_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), nullable=True
    )


class WebLaunchTicketRedemptionRecord(Base):
    """Atomic single-use ledger preventing replay of D13 launch tickets (B1)."""

    __tablename__ = "web_launch_ticket_redemptions"
    __table_args__ = (
        UniqueConstraint(
            "issuer",
            "audience",
            "jti_hash",
            name="uq_wltr_iss_aud_jti",
        ),
        CheckConstraint(
            "octet_length(jti_hash) = 64",
            name="ck_wltr_jti_hash_len",
        ),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    issuer: Mapped[str] = mapped_column(String(128), nullable=False)
    audience: Mapped[str] = mapped_column(String(128), nullable=False)
    jti_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    user_id: Mapped[str] = mapped_column(
        String(128),
        ForeignKey(
            "identity_users.id",
            ondelete="RESTRICT",
            name="fk_wltr_user_id",
        ),
        nullable=False,
    )
    tenant_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey(
            "tenants.id",
            ondelete="RESTRICT",
            name="fk_wltr_tenant_id",
        ),
        nullable=False,
    )
    ticket_expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    redeemed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
