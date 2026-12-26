from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.adapters.db.base import Base


class GovernanceSignoffRecord(Base):
    """Immutable three-way separation-of-duties governance signoff ledger (INV-08)."""

    __tablename__ = "governance_signoff_records"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "review_number",
            name="uq_governance_signoff_tenant_review_number",
        ),
        CheckConstraint(
            "review_number ~ '^ORV-[0-9]{8}-[A-Z0-9-]+$'",
            name="ck_gsr_review_number",
        ),
        CheckConstraint(
            "candidate_slug ~ '^[a-z0-9-]+$'",
            name="ck_gsr_candidate_slug",
        ),
        CheckConstraint(
            "asset_kind IN ('workflow', 'workbench', 'skill', 'knowledge_base', "
            "'extension_package', 'tool_service')",
            name="ck_gsr_asset_kind",
        ),
        CheckConstraint(
            "octet_length(btrim(engine_interface_version)) >= 3",
            name="ck_gsr_engine_interface_version",
        ),
        CheckConstraint(
            "octet_length(btrim(submitted_by)) >= 2 "
            "AND octet_length(btrim(verified_by)) >= 2 "
            "AND octet_length(btrim(decided_by)) >= 2",
            name="ck_gsr_actor_lengths",
        ),
        CheckConstraint(
            "submitted_by <> verified_by "
            "AND submitted_by <> decided_by "
            "AND verified_by <> decided_by",
            name="ck_gsr_three_way_separation",
        ),
        CheckConstraint(
            "verdict IN ('publish', 'reject', 'needs_rework')",
            name="ck_gsr_verdict",
        ),
        CheckConstraint(
            "target_kind IS NULL OR target_kind IN ('video_project', 'sv_task', 'supply_candidate')",
            name="ck_gsr_target_kind",
        ),
        CheckConstraint(
            "(target_kind IS NULL) = (target_id IS NULL)",
            name="ck_gsr_target_pair",
        ),
        CheckConstraint(
            "canonical_version IN ('legacy_strip_v1', 'strict_v2')",
            name="ck_gsr_canonical_version",
        ),
        CheckConstraint(
            "record_digest ~ '^[0-9a-f]{64}$'",
            name="ck_gsr_record_digest",
        ),
        CheckConstraint(
            "jsonb_typeof(gates) = 'object'",
            name="ck_gsr_gates_object",
        ),
        Index("ix_governance_signoff_tenant_created", "tenant_id", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid4)
    tenant_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT", name="fk_governance_signoff_tenant_id"),
        nullable=False,
    )
    review_number: Mapped[str] = mapped_column(String(64), nullable=False)
    candidate_slug: Mapped[str] = mapped_column(String(128), nullable=False)
    asset_kind: Mapped[str] = mapped_column(String(32), nullable=False)
    engine_interface_version: Mapped[str] = mapped_column(String(64), nullable=False)
    target_kind: Mapped[str | None] = mapped_column(String(32), nullable=True)
    target_id: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True), nullable=True)
    submitted_by: Mapped[str] = mapped_column(String(128), nullable=False)
    verified_by: Mapped[str] = mapped_column(String(128), nullable=False)
    decided_by: Mapped[str] = mapped_column(String(128), nullable=False)
    gates: Mapped[dict[str, bool]] = mapped_column(JSONB, nullable=False)
    verdict: Mapped[str] = mapped_column(String(24), nullable=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    canonical_version: Mapped[str] = mapped_column(
        String(24), nullable=False, server_default=text("'strict_v2'")
    )
    record_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class ScopeBackfillAuditRunRecord(Base):
    """Append-only operational audit record for each standalone scope backfill execution."""

    __tablename__ = "scope_backfill_audit_runs"
    __table_args__ = (
        CheckConstraint("mode IN ('execute')", name="ck_sbar_mode"),
        CheckConstraint("processed_count >= 0", name="ck_sbar_processed_count"),
        CheckConstraint("mapped_count >= 0", name="ck_sbar_mapped_count"),
        CheckConstraint("needs_manual_count >= 0", name="ck_sbar_needs_manual_count"),
        CheckConstraint("skipped_count >= 0", name="ck_sbar_skipped_count"),
        Index("ix_scope_backfill_audit_runs_executed_at", "executed_at"),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid4)
    executed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    mode: Mapped[str] = mapped_column(String(16), nullable=False)
    processed_count: Mapped[int] = mapped_column(Integer, nullable=False)
    mapped_count: Mapped[int] = mapped_column(Integer, nullable=False)
    needs_manual_count: Mapped[int] = mapped_column(Integer, nullable=False)
    skipped_count: Mapped[int] = mapped_column(Integer, nullable=False)
    summary: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
