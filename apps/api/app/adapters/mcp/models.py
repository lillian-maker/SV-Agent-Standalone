"""PostgreSQL ORM models for durable MCP keys, quotes, runs, uploads, appeals, and audit logs."""

from __future__ import annotations

from datetime import datetime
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


class McpApiKeyRecord(Base):
    __tablename__ = "mcp_api_keys"
    __table_args__ = (
        UniqueConstraint("key_id", name="uq_mcp_api_keys_key_id"),
        UniqueConstraint("key_hash", name="uq_mcp_api_keys_key_hash"),
        CheckConstraint("octet_length(key_hash) = 64", name="ck_mcp_api_keys_hash_len"),
        CheckConstraint(
            "purpose IN ('external_ai_tool', 'automation', 'headless_executor', 'internal_ops')",
            name="ck_mcp_api_keys_purpose",
        ),
        CheckConstraint(
            "monthly_credit_budget >= 0 AND single_run_cap >= 0",
            name="ck_mcp_api_keys_budgets_non_negative",
        ),
        CheckConstraint(
            "source IN ('store_sync', 'dev_fake_store')",
            name="ck_mcp_api_keys_source",
        ),
        Index("ix_mcp_api_keys_tenant_revoked", "tenant_id", "revoked_at"),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    key_id: Mapped[str] = mapped_column(String(64), nullable=False)
    key_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    key_prefix: Mapped[str] = mapped_column(String(24), nullable=False)
    tenant_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT", name="fk_mcp_api_keys_tenant_id"),
        nullable=False,
    )
    billing_account_id: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True), nullable=True)
    created_by: Mapped[str] = mapped_column(String(255), nullable=False)
    purpose: Mapped[str] = mapped_column(String(32), nullable=False)
    scopes: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    read_only_cap: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    monthly_credit_budget: Mapped[int] = mapped_column(Integer, nullable=False)
    single_run_cap: Mapped[int] = mapped_column(Integer, nullable=False)
    source: Mapped[str] = mapped_column(
        String(32), nullable=False, server_default=text("'dev_fake_store'")
    )
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_reason: Mapped[str | None] = mapped_column(String(128), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class McpKeyMonthlyUsageRecord(Base):
    __tablename__ = "mcp_key_monthly_usage"
    __table_args__ = (
        UniqueConstraint("key_id", "utc_month", name="uq_mcp_key_monthly_usage_key_month"),
        CheckConstraint(
            "octet_length(utc_month) = 7",
            name="ck_mcp_key_monthly_usage_month_len",
        ),
        CheckConstraint(
            "reserved_credits >= 0 AND settled_credits >= 0",
            name="ck_mcp_key_monthly_usage_non_negative",
        ),
        Index("ix_mcp_key_monthly_usage_tenant_month", "tenant_id", "utc_month"),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT", name="fk_mcp_kmu_tenant_id"),
        nullable=False,
    )
    key_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("mcp_api_keys.key_id", ondelete="RESTRICT", name="fk_mcp_kmu_key_id"),
        nullable=False,
    )
    utc_month: Mapped[str] = mapped_column(String(7), nullable=False)
    reserved_credits: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    settled_credits: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class McpUploadRecord(Base):
    __tablename__ = "mcp_uploads"
    __table_args__ = (
        UniqueConstraint("direct_upload_id", name="uq_mcp_uploads_direct_upload_id"),
        CheckConstraint("purpose IN ('input', 'appeal')", name="ck_mcp_uploads_purpose"),
        CheckConstraint("octet_length(sha256) = 64", name="ck_mcp_uploads_sha_len"),
        CheckConstraint(
            "(purpose = 'input' AND size_bytes >= 1 AND size_bytes < 20971520) "
            "OR (purpose = 'appeal' AND size_bytes >= 1 AND size_bytes <= 5242880)",
            name="ck_mcp_uploads_size_bounds",
        ),
        Index("ix_mcp_uploads_tenant_created", "tenant_id", "created_at"),
    )

    file_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT", name="fk_mcp_uploads_tenant_id"),
        nullable=False,
    )
    direct_upload_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("direct_uploads.id", ondelete="RESTRICT", name="fk_mcp_uploads_direct_upload_id"),
        nullable=False,
    )
    purpose: Mapped[str] = mapped_column(String(16), nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    mime_type: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class McpQuoteRecord(Base):
    __tablename__ = "mcp_quotes"
    __table_args__ = (
        CheckConstraint(
            "estimated_credits >= 0 AND credit_ceiling >= estimated_credits",
            name="ck_mcp_quotes_credits_valid",
        ),
        CheckConstraint("octet_length(inputs_digest) = 64", name="ck_mcp_quotes_digest_len"),
        CheckConstraint("expires_at > created_at", name="ck_mcp_quotes_expires_after_created"),
        Index("ix_mcp_quotes_tenant_exp", "tenant_id", "expires_at"),
    )

    quote_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT", name="fk_mcp_quotes_tenant_id"),
        nullable=False,
    )
    key_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    actor_id: Mapped[str] = mapped_column(String(255), nullable=False)
    workflow_slug: Mapped[str] = mapped_column(String(64), nullable=False)
    inputs_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    inputs_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    file_ids: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    estimated_credits: Mapped[int] = mapped_column(Integer, nullable=False)
    credit_ceiling: Mapped[int] = mapped_column(Integer, nullable=False)
    sell_price_card_version: Mapped[str] = mapped_column(String(64), nullable=False)
    provisional: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("true")
    )
    exceeds_single_run_cap: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    consumed_by_run_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class McpRunRecord(Base):
    __tablename__ = "mcp_runs"
    __table_args__ = (
        UniqueConstraint("quote_id", name="uq_mcp_runs_quote_id"),
        UniqueConstraint("owned_project_id", name="uq_mcp_runs_owned_project_id"),
        CheckConstraint(
            "status IN ("
            "'queued', 'running', 'waiting_user', 'awaiting_acceptance', "
            "'accepted', 'appealing', 'waived', 'frozen_reconciliation', 'failed', 'cancelled'"
            ")",
            name="ck_mcp_runs_status",
        ),
        CheckConstraint("credit_ceiling >= 0", name="ck_mcp_runs_credit_ceiling_non_neg"),
        CheckConstraint("appeal_window_hours > 0", name="ck_mcp_runs_appeal_window_pos"),
        Index("ix_mcp_runs_tenant_created", "tenant_id", "created_at"),
        Index("ix_mcp_runs_status_deadline", "status", "appeal_deadline"),
    )

    run_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT", name="fk_mcp_runs_tenant_id"),
        nullable=False,
    )
    quote_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("mcp_quotes.quote_id", ondelete="RESTRICT", name="fk_mcp_runs_quote_id"),
        nullable=False,
    )
    workflow_slug: Mapped[str] = mapped_column(String(64), nullable=False)
    owned_project_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("video_projects.id", ondelete="RESTRICT", name="fk_mcp_runs_owned_project_id"),
        nullable=True,
    )
    target_project_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("video_projects.id", ondelete="RESTRICT", name="fk_mcp_runs_target_project_id"),
        nullable=True,
    )
    initiator_actor_id: Mapped[str] = mapped_column(String(255), nullable=False)
    key_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    credential_path: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    credit_ceiling: Mapped[int] = mapped_column(Integer, nullable=False)
    sell_price_card_version: Mapped[str] = mapped_column(String(64), nullable=False)
    provisional: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("true")
    )
    appeal_window_hours: Mapped[int] = mapped_column(Integer, nullable=False)
    appeal_deadline: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    accepted_by_actor_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    context_pointers: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class McpAppealRecord(Base):
    __tablename__ = "mcp_appeals"
    __table_args__ = (
        UniqueConstraint("run_id", name="uq_mcp_appeals_run_id"),
        CheckConstraint(
            "status IN ('open', 'upheld_waived', 'rejected_settled')",
            name="ck_mcp_appeals_status",
        ),
        CheckConstraint(
            "jsonb_typeof(file_ids) = 'array' AND jsonb_array_length(file_ids) <= 5",
            name="ck_mcp_appeals_file_count",
        ),
        Index("ix_mcp_appeals_tenant_created", "tenant_id", "created_at"),
    )

    appeal_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT", name="fk_mcp_appeals_tenant_id"),
        nullable=False,
    )
    run_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("mcp_runs.run_id", ondelete="RESTRICT", name="fk_mcp_appeals_run_id"),
        nullable=False,
    )
    appellant_actor_id: Mapped[str] = mapped_column(String(255), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    units: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    item: Mapped[str | None] = mapped_column(String(128), nullable=True)
    file_ids: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, server_default=text("'open'")
    )
    resolution_reason_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    resolution_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    resolved_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class McpAuditEventRecord(Base):
    __tablename__ = "mcp_audit_events"
    __table_args__ = (
        UniqueConstraint("sequence", name="uq_mae_sequence"),
        CheckConstraint(
            "credential_path IN ("
            "'store_api_key', 'desktop_oidc', 'dev_static_map', 'unauthenticated'"
            ")",
            name="ck_mae_credential_path",
        ),
        CheckConstraint(
            "result IN ('succeeded', 'failed', 'refused', 'rate_limited', 'revoked')",
            name="ck_mae_result",
        ),
        Index("ix_mae_tenant_occurred", "tenant_id", "occurred_at"),
        Index("ix_mae_request_id", "request_id"),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    sequence: Mapped[int] = mapped_column(
        BigInteger, Identity(always=True), nullable=False
    )
    request_id: Mapped[str] = mapped_column(String(128), nullable=False)
    actor_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    credential_path: Mapped[str] = mapped_column(String(32), nullable=False)
    credential_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    purpose: Mapped[str | None] = mapped_column(String(32), nullable=True)
    account_id: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True), nullable=True)
    tenant_id: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True), nullable=True)
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    workflow_slug: Mapped[str | None] = mapped_column(String(64), nullable=True)
    run_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    http_status: Mapped[int] = mapped_column(Integer, nullable=False)
    result: Mapped[str] = mapped_column(String(24), nullable=False)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    ip_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
