from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.adapters.db.base import Base


class IdentityUserRecord(Base):
    """Global identity user anchor (hashes only, no raw email/phone PII)."""

    __tablename__ = "identity_users"
    __table_args__ = (
        CheckConstraint(
            "octet_length(btrim(id)) BETWEEN 1 AND 128",
            name="ck_identity_users_id_size",
        ),
        CheckConstraint(
            "status IN ('active', 'disabled', 'deleted')",
            name="ck_identity_users_status",
        ),
        CheckConstraint(
            "email_hash IS NULL OR octet_length(email_hash) = 64",
            name="ck_identity_users_email_hash_len",
        ),
        CheckConstraint(
            "phone_e164_hash IS NULL OR octet_length(phone_e164_hash) = 64",
            name="ck_identity_users_phone_hash_len",
        ),
        Index(
            "ix_identity_users_email_hash",
            "email_hash",
            postgresql_where=text("email_hash IS NOT NULL"),
        ),
    )

    id: Mapped[str] = mapped_column(String(128), primary_key=True)
    email_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    phone_e164_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("true")
    )
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, server_default=text("'active'")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class ExternalIdentityRecord(Base):
    """(issuer, subject) -> identity_users mapping. Raw subject never leaves this table."""

    __tablename__ = "external_identities"
    __table_args__ = (
        UniqueConstraint(
            "issuer",
            "subject",
            name="uq_external_identities_issuer_subject",
        ),
        CheckConstraint(
            "octet_length(btrim(issuer)) >= 8",
            name="ck_external_identities_issuer_len",
        ),
        CheckConstraint(
            "octet_length(btrim(subject)) BETWEEN 1 AND 128",
            name="ck_external_identities_subject_len",
        ),
        CheckConstraint(
            "octet_length(subject_hash) = 64",
            name="ck_external_identities_subject_hash_len",
        ),
        Index("ix_external_identities_user_id", "user_id"),
        Index("ix_external_identities_issuer_subject_hash", "issuer", "subject_hash"),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    issuer: Mapped[str] = mapped_column(String(512), nullable=False)
    subject: Mapped[str] = mapped_column(String(128), nullable=False)
    subject_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    user_id: Mapped[str] = mapped_column(
        String(128),
        ForeignKey(
            "identity_users.id",
            ondelete="RESTRICT",
            name="fk_external_identities_user_id",
        ),
        nullable=False,
    )
    linked_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class DesktopTokenRevocationRecord(Base):
    """Immediate revocation registry queried on every request (0ms cache window)."""

    __tablename__ = "desktop_token_revocations"
    __table_args__ = (
        CheckConstraint(
            "scope_type IN ('jti', 'user', 'subject')",
            name="ck_dtr_scope_type",
        ),
        CheckConstraint(
            "(scope_type = 'jti' AND jti IS NOT NULL AND octet_length(btrim(jti)) >= 1) OR "
            "(scope_type = 'user' AND user_id IS NOT NULL AND octet_length(btrim(user_id)) >= 1) OR "
            "(scope_type = 'subject' AND issuer IS NOT NULL AND subject_hash IS NOT NULL "
            "AND octet_length(subject_hash) = 64)",
            name="ck_dtr_scope_target",
        ),
        Index(
            "ix_dtr_jti",
            "jti",
            postgresql_where=text("jti IS NOT NULL"),
        ),
        Index(
            "ix_dtr_user_id",
            "user_id",
            postgresql_where=text("user_id IS NOT NULL"),
        ),
        Index(
            "ix_dtr_issuer_subject_hash",
            "issuer",
            "subject_hash",
            postgresql_where=text("issuer IS NOT NULL AND subject_hash IS NOT NULL"),
        ),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    scope_type: Mapped[str] = mapped_column(String(16), nullable=False)
    jti: Mapped[str | None] = mapped_column(String(255), nullable=True)
    user_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    issuer: Mapped[str | None] = mapped_column(String(512), nullable=True)
    subject_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    revoked_before: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    reason: Mapped[str] = mapped_column(String(64), nullable=False)
    expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class AccountDeletionTombstoneRecord(Base):
    """Permanent immutable tombstone preventing ghost resurrection (D-88.3)."""

    __tablename__ = "account_deletion_tombstones"
    __table_args__ = (
        UniqueConstraint("user_id", name="uq_account_deletion_tombstones_user_id"),
        CheckConstraint("reason = 'account_deleted'", name="ck_adt_reason"),
        CheckConstraint("permanent = true", name="ck_adt_permanent"),
        CheckConstraint("ignores_iat = true", name="ck_adt_ignores_iat"),
        CheckConstraint(
            "revoke_before_identity_delete = true",
            name="ck_adt_revoke_before_delete",
        ),
        CheckConstraint("revoked_tokens_count >= 0", name="ck_adt_revoked_count"),
        CheckConstraint("octet_length(subject_hash) = 64", name="ck_adt_subject_hash_len"),
        CheckConstraint(
            "email_hash IS NULL OR octet_length(email_hash) = 64",
            name="ck_adt_email_hash_len",
        ),
        Index("ix_adt_issuer_subject_hash", "issuer", "subject_hash"),
        Index(
            "ix_adt_email_hash",
            "email_hash",
            postgresql_where=text("email_hash IS NOT NULL"),
        ),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(128), nullable=False)
    issuer: Mapped[str] = mapped_column(String(512), nullable=False)
    subject_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    email_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    reason: Mapped[str] = mapped_column(
        String(32), nullable=False, server_default=text("'account_deleted'")
    )
    permanent: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("true")
    )
    ignores_iat: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("true")
    )
    revoke_before_identity_delete: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("true")
    )
    revoked_tokens_count: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class IdentityAuditEventRecord(Base):
    """Append-only privacy-safe identity audit log (desktop-identity-provisioning-v1 §5)."""

    __tablename__ = "identity_audit_events"
    __table_args__ = (
        CheckConstraint("octet_length(sub_hash) = 64", name="ck_iae_sub_hash_len"),
        CheckConstraint("octet_length(ip_hash) = 64", name="ck_iae_ip_hash_len"),
        CheckConstraint("octet_length(device_hash) = 64", name="ck_iae_device_hash_len"),
        CheckConstraint("octet_length(ua_hash) = 64", name="ck_iae_ua_hash_len"),
        Index("ix_iae_event_type_occurred", "event_type", "occurred_at"),
        Index("ix_iae_sub_hash_occurred", "sub_hash", "occurred_at"),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    issuer: Mapped[str] = mapped_column(String(512), nullable=False)
    sub_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    email_verified: Mapped[bool] = mapped_column(Boolean, nullable=False)
    account_id: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True), nullable=True)
    ip_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    device_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    ua_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    decision: Mapped[str] = mapped_column(String(32), nullable=False)
    reason: Mapped[str] = mapped_column(String(64), nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
