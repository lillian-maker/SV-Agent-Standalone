from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.adapters.db.base import Base


class TenantRecord(Base):
    """Governance tenant root (aligned with Sage D-70 / D-86 #6 / D-88.2)."""

    __tablename__ = "tenants"
    __table_args__ = (
        CheckConstraint("kind IN ('personal', 'organization')", name="ck_tenants_kind"),
        CheckConstraint(
            "octet_length(btrim(name)) BETWEEN 1 AND 200",
            name="ck_tenants_name_size",
        ),
        CheckConstraint(
            "status IN ('active', 'suspended', 'archived')",
            name="ck_tenants_status",
        ),
        Index(
            "uq_tenants_billing_account_id",
            "billing_account_id",
            unique=True,
            postgresql_where=text("billing_account_id IS NOT NULL"),
        ),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    kind: Mapped[str] = mapped_column(String(24), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, server_default=text("'active'")
    )
    billing_account_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class OrgUnitRecord(Base):
    """Minimal organization tree inside a tenant (no permissions or business state)."""

    __tablename__ = "org_units"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_org_units_tenant_id_id"),
        ForeignKeyConstraint(
            ("tenant_id", "parent_id"),
            ("org_units.tenant_id", "org_units.id"),
            name="fk_org_units_tenant_parent",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "parent_id IS NULL OR parent_id <> id",
            name="ck_org_units_not_self_parent",
        ),
        CheckConstraint(
            "octet_length(btrim(name)) BETWEEN 1 AND 200",
            name="ck_org_units_name_size",
        ),
        Index("ix_org_units_tenant_parent", "tenant_id", "parent_id"),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT", name="fk_org_units_tenant_id"),
        nullable=False,
    )
    parent_id: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True), nullable=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class TenantMembershipRecord(Base):
    """Membership binding an external user_id to a tenant governance role."""

    __tablename__ = "tenant_memberships"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "user_id",
            name="uq_tenant_memberships_tenant_user",
        ),
        ForeignKeyConstraint(
            ("tenant_id", "org_unit_id"),
            ("org_units.tenant_id", "org_units.id"),
            name="fk_tenant_memberships_org_unit",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "octet_length(btrim(user_id)) BETWEEN 1 AND 128",
            name="ck_tenant_memberships_user_id_size",
        ),
        CheckConstraint(
            "role IN ('owner', 'admin', 'member', 'billing_admin')",
            name="ck_tenant_memberships_role",
        ),
        CheckConstraint(
            "status IN ('active', 'disabled', 'revoked')",
            name="ck_tenant_memberships_status",
        ),
        Index("ix_tenant_memberships_user_status", "user_id", "status"),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT", name="fk_tenant_memberships_tenant_id"),
        nullable=False,
    )
    user_id: Mapped[str] = mapped_column(String(128), nullable=False)
    role: Mapped[str] = mapped_column(String(24), nullable=False)
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, server_default=text("'active'")
    )
    org_unit_id: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
