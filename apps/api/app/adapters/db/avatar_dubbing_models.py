"""ORM models for avatar/voice licensing, append-only audit trail, and fact translations (B9 / AD-12)."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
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

_SUBJECT_TYPES = "'avatar_likeness', 'voice'"
_SOURCE_KINDS = "'platform_stock_licensed', 'vendor_consented_actor', 'tenant_verified_upload'"
_RIGHTS_STATUSES = "'unverified', 'authorized', 'restricted', 'expired', 'revoked'"
_CONSENT_METHODS = "'subject_live_recording', 'vendor_hosted_consent', 'written_and_oral'"
_REVIEW_STATUSES = "'pending', 'approved', 'rejected'"
_FACT_STATUSES = "'proposed', 'confirmed', 'rejected', 'locked'"
_TRANSLATION_ORIGINS = "'machine_draft', 'human_entered', 'human_edited'"


class PlatformLicensedTalentAssetRecord(Base):
    """Global governance table for platform-licensed stock avatars and voices (tenant read-only)."""

    __tablename__ = "platform_licensed_talent_assets"
    __table_args__ = (
        UniqueConstraint("asset_code", name="uq_plta_asset_code"),
        CheckConstraint(f"subject_type IN ({_SUBJECT_TYPES})", name="ck_plta_subject_type"),
        CheckConstraint(f"source_kind IN ({_SOURCE_KINDS})", name="ck_plta_source_kind"),
        CheckConstraint(f"rights_status IN ({_RIGHTS_STATUSES})", name="ck_plta_rights_status"),
        CheckConstraint(f"consent_method IN ({_CONSENT_METHODS})", name="ck_plta_consent_method"),
        CheckConstraint(f"review_status IN ({_REVIEW_STATUSES})", name="ck_plta_review_status"),
        Index("ix_plta_subject_review_rights", "subject_type", "review_status", "rights_status"),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    asset_code: Mapped[str] = mapped_column(String(64), nullable=False)
    subject_type: Mapped[str] = mapped_column(String(24), nullable=False)
    source_kind: Mapped[str] = mapped_column(String(32), nullable=False)
    provider_catalog_ref: Mapped[str] = mapped_column(String(128), nullable=False)
    display_label: Mapped[str] = mapped_column(String(128), nullable=False)
    supported_locales: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    allowed_shot_kinds: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    allowed_uses: Mapped[list[str]] = mapped_column(
        JSONB,
        nullable=False,
        server_default=text("'[\"commercial_ad\",\"ecommerce_product\"]'::jsonb"),
    )
    allowed_regions: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    excluded_regions: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    rights_status: Mapped[str] = mapped_column(
        String(24), nullable=False, server_default=text("'unverified'")
    )
    rights_effective_from: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    rights_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    consent_proof_ref: Mapped[str | None] = mapped_column(String(128), nullable=True)
    consent_policy_version: Mapped[str] = mapped_column(String(32), nullable=False)
    consent_method: Mapped[str] = mapped_column(String(32), nullable=False)
    consent_subject_matches_footage: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    review_status: Mapped[str] = mapped_column(
        String(24), nullable=False, server_default=text("'pending'")
    )
    actor_age_verified_adult: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    ai_disclosure_required: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("true")
    )
    created_by: Mapped[str] = mapped_column(String(128), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class TenantLicensedTalentAssetRecord(Base):
    """Direct tenant-owned avatar/voice license table (uploads disabled in B9; CLI/fixture only)."""

    __tablename__ = "tenant_licensed_talent_assets"
    __table_args__ = (
        UniqueConstraint("tenant_id", "asset_code", name="uq_tlta_tenant_asset_code"),
        CheckConstraint(f"subject_type IN ({_SUBJECT_TYPES})", name="ck_tlta_subject_type"),
        CheckConstraint(f"source_kind IN ({_SOURCE_KINDS})", name="ck_tlta_source_kind"),
        CheckConstraint(f"rights_status IN ({_RIGHTS_STATUSES})", name="ck_tlta_rights_status"),
        CheckConstraint(f"consent_method IN ({_CONSENT_METHODS})", name="ck_tlta_consent_method"),
        CheckConstraint(f"review_status IN ({_REVIEW_STATUSES})", name="ck_tlta_review_status"),
        Index(
            "ix_tlta_tenant_subject_review",
            "tenant_id",
            "subject_type",
            "review_status",
            "rights_status",
        ),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT", name="fk_tlta_tenant_id"),
        nullable=False,
    )
    asset_code: Mapped[str] = mapped_column(String(64), nullable=False)
    subject_type: Mapped[str] = mapped_column(String(24), nullable=False)
    source_kind: Mapped[str] = mapped_column(String(32), nullable=False)
    provider_catalog_ref: Mapped[str] = mapped_column(String(128), nullable=False)
    display_label: Mapped[str] = mapped_column(String(128), nullable=False)
    supported_locales: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    allowed_shot_kinds: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    allowed_uses: Mapped[list[str]] = mapped_column(
        JSONB,
        nullable=False,
        server_default=text("'[\"commercial_ad\",\"ecommerce_product\"]'::jsonb"),
    )
    allowed_regions: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    excluded_regions: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    rights_status: Mapped[str] = mapped_column(
        String(24), nullable=False, server_default=text("'unverified'")
    )
    rights_effective_from: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    rights_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    consent_proof_ref: Mapped[str | None] = mapped_column(String(128), nullable=True)
    consent_policy_version: Mapped[str] = mapped_column(String(32), nullable=False)
    consent_method: Mapped[str] = mapped_column(String(32), nullable=False)
    consent_subject_matches_footage: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    review_status: Mapped[str] = mapped_column(
        String(24), nullable=False, server_default=text("'pending'")
    )
    actor_age_verified_adult: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    ai_disclosure_required: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("true")
    )
    created_by: Mapped[str] = mapped_column(String(128), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class TalentLicenseAuditEventRecord(Base):
    """Append-only governance audit log for talent licenses & AI disclosure opt-outs.

    No tenant-readable HTTP endpoint exists in B9 (per Q-T1 approval).
    """

    __tablename__ = "talent_license_audit_events"
    __table_args__ = (
        CheckConstraint("owner_scope IN ('platform', 'tenant')", name="ck_tlae_owner_scope"),
        Index("ix_tlae_asset_created", "asset_id", text("created_at DESC")),
        Index("ix_tlae_tenant_created", "tenant_id", text("created_at DESC")),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT", name="fk_tlae_tenant_id"),
        nullable=True,
    )
    owner_scope: Mapped[str] = mapped_column(String(16), nullable=False)
    asset_id: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True), nullable=True)
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    outcome: Mapped[str] = mapped_column(String(32), nullable=False)
    reason_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    actor_id: Mapped[str] = mapped_column(String(128), nullable=False)
    actor_channel: Mapped[str] = mapped_column(String(32), nullable=False)
    details: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ProductFactTranslationRecord(Base):
    """Append-only localized product fact translations tied to immutable source_claim_sha256."""

    __tablename__ = "product_fact_translations"
    __table_args__ = (
        UniqueConstraint("fact_id", "locale", "version", name="uq_pft_fact_locale_version"),
        CheckConstraint("version >= 1", name="ck_pft_version_positive"),
        CheckConstraint(f"status IN ({_FACT_STATUSES})", name="ck_pft_status"),
        CheckConstraint(f"origin IN ({_TRANSLATION_ORIGINS})", name="ck_pft_origin"),
        CheckConstraint(
            "source_claim_sha256 ~ '^[0-9a-f]{64}$'",
            name="ck_pft_source_claim_sha256",
        ),
        Index("ix_pft_snapshot_locale", "snapshot_id", "locale"),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    fact_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("product_facts.id", ondelete="RESTRICT", name="fk_pft_fact_id"),
        nullable=False,
    )
    snapshot_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("product_snapshots.id", ondelete="RESTRICT", name="fk_pft_snapshot_id"),
        nullable=False,
    )
    locale: Mapped[str] = mapped_column(String(16), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    source_claim_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    translated_claim: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default=text("'proposed'")
    )
    origin: Mapped[str] = mapped_column(String(24), nullable=False)
    translated_by: Mapped[str] = mapped_column(String(128), nullable=False)
    confirmed_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
