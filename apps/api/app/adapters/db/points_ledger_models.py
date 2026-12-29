"""ORM models for tenant points accounts and append-only points ledger entries."""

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
    ForeignKey,
    Identity,
    Index,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.adapters.db.base import Base


class TenantPointsAccountRecord(Base):
    """Per-tenant synthetic credit limit and row-lock anchor for concurrent spend checks."""

    __tablename__ = "tenant_points_accounts"
    __table_args__ = (
        CheckConstraint(
            "synthetic_credit_limit IS NULL OR synthetic_credit_limit >= 0",
            name="ck_tpa_synthetic_credit_limit",
        ),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT", name="fk_tenant_points_accounts_tenant_id"),
        primary_key=True,
    )
    billing_account_id: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True), nullable=True)
    synthetic_credit_limit: Mapped[int | None] = mapped_column(Integer, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class PointsLedgerEntryRecord(Base):
    """Append-only points ledger entry (reserve / settle / release)."""

    __tablename__ = "points_ledger_entries"
    __table_args__ = (
        UniqueConstraint("sequence", name="uq_ple_sequence"),
        CheckConstraint(
            "entry_type IN ('reserve', 'settle', 'release')",
            name="ck_ple_entry_type",
        ),
        CheckConstraint(
            "scope_type IN ('video_project', 'script_generation', 'standalone')",
            name="ck_ple_scope_type",
        ),
        CheckConstraint(
            "operation IN ('text', 'image', 'video', 'tts', 'aspect_reframe', "
            "'avatar_video', 'lip_sync', 'dubbing_tts', 'translation')",
            name="ck_ple_operation",
        ),
        CheckConstraint(
            "pricing_mode IN ('synthetic', 'live')",
            name="ck_ple_pricing_mode",
        ),
        CheckConstraint(
            "pricing_kind IN ('cost', 'sell')",
            name="ck_ple_pricing_kind",
        ),
        CheckConstraint(
            "external_sync_status IN ('local_only', 'synced', 'pending_sync', 'unknown', 'sync_failed')",
            name="ck_ple_external_sync_status",
        ),
        CheckConstraint("credits >= 0", name="ck_ple_credits_non_negative"),
        CheckConstraint(
            "estimated_cost_cny >= 0",
            name="ck_ple_estimated_cost_non_negative",
        ),
        CheckConstraint(
            "cost_per_credit_cny >= 0",
            name="ck_ple_cost_per_credit_non_negative",
        ),
        CheckConstraint(
            "(scope_type = 'video_project' AND project_id IS NOT NULL) "
            "OR (scope_type = 'script_generation' AND job_id IS NOT NULL) "
            "OR (scope_type = 'standalone')",
            name="ck_ple_scope_ref",
        ),
        CheckConstraint(
            "(pricing_mode = 'synthetic' AND live_charge_applied = false) "
            "OR (pricing_mode = 'live')",
            name="ck_ple_synthetic_no_live_charge",
        ),
        CheckConstraint(
            "octet_length(btrim(idempotency_key)) BETWEEN 1 AND 128",
            name="ck_ple_idempotency_key_size",
        ),
        CheckConstraint(
            "octet_length(btrim(price_card_version)) BETWEEN 1 AND 64",
            name="ck_ple_price_card_version_size",
        ),
        CheckConstraint(
            "octet_length(btrim(reporting_mode)) BETWEEN 1 AND 24",
            name="ck_ple_reporting_mode_size",
        ),
        Index(
            "uq_ple_reserve_once",
            "tenant_id",
            "reservation_id",
            unique=True,
            postgresql_where=text("entry_type = 'reserve'"),
        ),
        Index(
            "uq_ple_terminal_once",
            "tenant_id",
            "reservation_id",
            unique=True,
            postgresql_where=text("entry_type IN ('settle', 'release')"),
        ),
        Index(
            "uq_ple_idempotency_entry",
            "tenant_id",
            "idempotency_key",
            "entry_type",
            unique=True,
        ),
        Index("ix_ple_tenant_created", "tenant_id", "created_at"),
        Index(
            "ix_ple_project_seq",
            "project_id",
            "sequence",
            postgresql_where=text("project_id IS NOT NULL"),
        ),
        Index(
            "ix_ple_job_seq",
            "job_id",
            "sequence",
            postgresql_where=text("job_id IS NOT NULL"),
        ),
        Index(
            "ix_ple_tenant_billing_created",
            "tenant_id",
            "billing_account_id",
            "created_at",
        ),
        Index(
            "ix_ple_external_sync_status",
            "external_sync_status",
            postgresql_where=text(
                "external_sync_status IN ('pending_sync', 'unknown', 'sync_failed')"
            ),
        ),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    sequence: Mapped[int] = mapped_column(
        BigInteger,
        Identity(always=True),
        nullable=False,
    )
    tenant_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT", name="fk_points_ledger_entries_tenant_id"),
        nullable=False,
    )
    billing_account_id: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True), nullable=True)
    reservation_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    entry_type: Mapped[str] = mapped_column(String(16), nullable=False)
    scope_type: Mapped[str] = mapped_column(String(32), nullable=False)
    project_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey(
            "video_projects.id",
            ondelete="RESTRICT",
            name="fk_points_ledger_entries_project_id",
        ),
        nullable=True,
    )
    job_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey(
            "jobs.id",
            ondelete="RESTRICT",
            name="fk_points_ledger_entries_job_id",
        ),
        nullable=True,
    )
    step_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    operation: Mapped[str] = mapped_column(String(16), nullable=False)
    provider: Mapped[str] = mapped_column(String(64), nullable=False)
    model: Mapped[str] = mapped_column(String(128), nullable=False)
    price_card_version: Mapped[str] = mapped_column(String(64), nullable=False)
    pricing_mode: Mapped[str] = mapped_column(String(24), nullable=False)
    live_charge_applied: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        server_default=text("false"),
    )
    credits: Mapped[int] = mapped_column(Integer, nullable=False)
    estimated_cost_cny: Mapped[Decimal] = mapped_column(Numeric(12, 6), nullable=False)
    cost_per_credit_cny: Mapped[Decimal] = mapped_column(Numeric(12, 6), nullable=False)
    units: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        server_default=text("'{}'::jsonb"),
    )
    outcome: Mapped[str] = mapped_column(String(32), nullable=False)
    reason_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    attempt_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey(
            "video_project_submit_attempts.id",
            ondelete="RESTRICT",
            name="fk_points_ledger_entries_attempt_id",
        ),
        nullable=True,
    )
    reconciliation_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey(
            "video_project_reconciliations.id",
            ondelete="RESTRICT",
            name="fk_points_ledger_entries_reconciliation_id",
        ),
        nullable=True,
    )
    reporting_mode: Mapped[str] = mapped_column(
        String(24),
        nullable=False,
        server_default=text("'local_only'"),
    )
    entry_metadata: Mapped[dict[str, Any]] = mapped_column(
        "metadata",
        JSONB,
        nullable=False,
        server_default=text("'{}'::jsonb"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    pricing_kind: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        server_default=text("'cost'"),
    )
    sell_price_card_version: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
    )
    provisional: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        server_default=text("false"),
    )
    external_reservation_id: Mapped[str | None] = mapped_column(
        String(128),
        nullable=True,
    )
    external_sync_status: Mapped[str] = mapped_column(
        String(24),
        nullable=False,
        server_default=text("'local_only'"),
    )


class CreditWaiverEntryRecord(Base):
    """Append-only credit waiver / daily-cap freeze record (B4 / Q2).

    Preserves M3-1 points_ledger_entries immutability & uq_ple_terminal_once while
    recording seller-side non-charging waivers for unqualified technical failures.
    """

    __tablename__ = "credit_waiver_entries"
    __table_args__ = (
        UniqueConstraint("sequence", name="uq_cwe_sequence"),
        CheckConstraint("credits >= 0", name="ck_cwe_credits_non_negative"),
        CheckConstraint(
            "waiver_status IN ('waived', 'frozen_daily_cap', 'reinstated')",
            name="ck_cwe_waiver_status",
        ),
        CheckConstraint(
            "external_sync_status IN ('local_only', 'synced', 'pending_sync', 'unknown', 'sync_failed')",
            name="ck_cwe_external_sync_status",
        ),
        Index(
            "ix_cwe_project_seq",
            "project_id",
            "sequence",
            postgresql_where=text("project_id IS NOT NULL"),
        ),
        Index("ix_cwe_tenant_created", "tenant_id", "created_at"),
        Index("ix_cwe_tenant_orig_seq", "tenant_id", "original_reservation_id", "sequence"),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    sequence: Mapped[int] = mapped_column(
        BigInteger,
        Identity(always=True),
        nullable=False,
    )
    tenant_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT", name="fk_credit_waiver_entries_tenant_id"),
        nullable=False,
    )
    billing_account_id: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True), nullable=True)
    original_reservation_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    project_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey(
            "video_projects.id",
            ondelete="RESTRICT",
            name="fk_credit_waiver_entries_project_id",
        ),
        nullable=True,
    )
    credits: Mapped[int] = mapped_column(Integer, nullable=False)
    price_card_version: Mapped[str] = mapped_column(String(64), nullable=False)
    waiver_status: Mapped[str] = mapped_column(
        String(24),
        nullable=False,
        server_default=text("'waived'"),
    )
    waiver_reason_code: Mapped[str] = mapped_column(String(64), nullable=False)
    external_sync_status: Mapped[str] = mapped_column(
        String(24),
        nullable=False,
        server_default=text("'local_only'"),
    )
    entry_metadata: Mapped[dict[str, Any]] = mapped_column(
        "metadata",
        JSONB,
        nullable=False,
        server_default=text("'{}'::jsonb"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
