"""Add durable MCP key registry, monthly usage, uploads, quotes, runs, appeals, and audit tables (B6 / AD-5).

Stage 1 hangs cleanly on 0036_delivery_envelopes_ctx; Stage 2 reparents down_revision to B4's
0037_credits_sell_card_managed after B4 merges.

Revision ID: 0038_mcp_real_runs_auth_audit
Revises: 0036_delivery_envelopes_ctx
Create Date: 2026-12-28
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0038_mcp_real_runs_auth_audit"
down_revision = "0036_delivery_envelopes_ctx"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "mcp_api_keys",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("key_id", sa.String(length=64), nullable=False),
        sa.Column("key_hash", sa.String(length=64), nullable=False),
        sa.Column("key_prefix", sa.String(length=24), nullable=False),
        sa.Column(
            "tenant_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("tenants.id", ondelete="RESTRICT", name="fk_mcp_api_keys_tenant_id"),
            nullable=False,
        ),
        sa.Column("billing_account_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("created_by", sa.String(length=255), nullable=False),
        sa.Column("purpose", sa.String(length=32), nullable=False),
        sa.Column(
            "scopes",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column(
            "read_only_cap",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column("monthly_credit_budget", sa.Integer(), nullable=False),
        sa.Column("single_run_cap", sa.Integer(), nullable=False),
        sa.Column(
            "source",
            sa.String(length=32),
            nullable=False,
            server_default=sa.text("'dev_fake_store'"),
        ),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_reason", sa.String(length=128), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.UniqueConstraint("key_id", name="uq_mcp_api_keys_key_id"),
        sa.UniqueConstraint("key_hash", name="uq_mcp_api_keys_key_hash"),
        sa.CheckConstraint("octet_length(key_hash) = 64", name="ck_mcp_api_keys_hash_len"),
        sa.CheckConstraint(
            "purpose IN ('external_ai_tool', 'automation', 'headless_executor', 'internal_ops')",
            name="ck_mcp_api_keys_purpose",
        ),
        sa.CheckConstraint(
            "monthly_credit_budget >= 0 AND single_run_cap >= 0",
            name="ck_mcp_api_keys_budgets_non_negative",
        ),
        sa.CheckConstraint(
            "source IN ('store_sync', 'dev_fake_store')",
            name="ck_mcp_api_keys_source",
        ),
    )
    op.create_index(
        "ix_mcp_api_keys_tenant_revoked",
        "mcp_api_keys",
        ["tenant_id", "revoked_at"],
    )

    op.create_table(
        "mcp_key_monthly_usage",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "tenant_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("tenants.id", ondelete="RESTRICT", name="fk_mcp_kmu_tenant_id"),
            nullable=False,
        ),
        sa.Column(
            "key_id",
            sa.String(length=64),
            sa.ForeignKey("mcp_api_keys.key_id", ondelete="RESTRICT", name="fk_mcp_kmu_key_id"),
            nullable=False,
        ),
        sa.Column("utc_month", sa.String(length=7), nullable=False),
        sa.Column(
            "reserved_credits",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column(
            "settled_credits",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.UniqueConstraint("key_id", "utc_month", name="uq_mcp_key_monthly_usage_key_month"),
        sa.CheckConstraint(
            "octet_length(utc_month) = 7",
            name="ck_mcp_key_monthly_usage_month_len",
        ),
        sa.CheckConstraint(
            "reserved_credits >= 0 AND settled_credits >= 0",
            name="ck_mcp_key_monthly_usage_non_negative",
        ),
    )
    op.create_index(
        "ix_mcp_key_monthly_usage_tenant_month",
        "mcp_key_monthly_usage",
        ["tenant_id", "utc_month"],
    )

    op.create_table(
        "mcp_uploads",
        sa.Column("file_id", sa.String(length=64), primary_key=True),
        sa.Column(
            "tenant_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("tenants.id", ondelete="RESTRICT", name="fk_mcp_uploads_tenant_id"),
            nullable=False,
        ),
        sa.Column(
            "direct_upload_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "direct_uploads.id",
                ondelete="RESTRICT",
                name="fk_mcp_uploads_direct_upload_id",
            ),
            nullable=False,
        ),
        sa.Column("purpose", sa.String(length=16), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("mime_type", sa.String(length=64), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.UniqueConstraint("direct_upload_id", name="uq_mcp_uploads_direct_upload_id"),
        sa.CheckConstraint("purpose IN ('input', 'appeal')", name="ck_mcp_uploads_purpose"),
        sa.CheckConstraint("octet_length(sha256) = 64", name="ck_mcp_uploads_sha_len"),
        sa.CheckConstraint(
            "(purpose = 'input' AND size_bytes >= 1 AND size_bytes < 20971520) "
            "OR (purpose = 'appeal' AND size_bytes >= 1 AND size_bytes <= 5242880)",
            name="ck_mcp_uploads_size_bounds",
        ),
    )
    op.create_index(
        "ix_mcp_uploads_tenant_created",
        "mcp_uploads",
        ["tenant_id", "created_at"],
    )

    op.create_table(
        "mcp_quotes",
        sa.Column("quote_id", sa.String(length=64), primary_key=True),
        sa.Column(
            "tenant_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("tenants.id", ondelete="RESTRICT", name="fk_mcp_quotes_tenant_id"),
            nullable=False,
        ),
        sa.Column("key_id", sa.String(length=64), nullable=True),
        sa.Column("actor_id", sa.String(length=255), nullable=False),
        sa.Column("workflow_slug", sa.String(length=64), nullable=False),
        sa.Column("inputs_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("inputs_digest", sa.String(length=64), nullable=False),
        sa.Column(
            "file_ids",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("estimated_credits", sa.Integer(), nullable=False),
        sa.Column("credit_ceiling", sa.Integer(), nullable=False),
        sa.Column("sell_price_card_version", sa.String(length=64), nullable=False),
        sa.Column(
            "provisional",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("true"),
        ),
        sa.Column(
            "exceeds_single_run_cap",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column("consumed_by_run_id", sa.String(length=64), nullable=True),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint(
            "estimated_credits >= 0 AND credit_ceiling >= estimated_credits",
            name="ck_mcp_quotes_credits_valid",
        ),
        sa.CheckConstraint("octet_length(inputs_digest) = 64", name="ck_mcp_quotes_digest_len"),
        sa.CheckConstraint(
            "expires_at > created_at",
            name="ck_mcp_quotes_expires_after_created",
        ),
    )
    op.create_index("ix_mcp_quotes_tenant_exp", "mcp_quotes", ["tenant_id", "expires_at"])

    op.create_table(
        "mcp_runs",
        sa.Column("run_id", sa.String(length=64), primary_key=True),
        sa.Column(
            "tenant_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("tenants.id", ondelete="RESTRICT", name="fk_mcp_runs_tenant_id"),
            nullable=False,
        ),
        sa.Column(
            "quote_id",
            sa.String(length=64),
            sa.ForeignKey("mcp_quotes.quote_id", ondelete="RESTRICT", name="fk_mcp_runs_quote_id"),
            nullable=False,
        ),
        sa.Column("workflow_slug", sa.String(length=64), nullable=False),
        sa.Column(
            "owned_project_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "video_projects.id",
                ondelete="RESTRICT",
                name="fk_mcp_runs_owned_project_id",
            ),
            nullable=True,
        ),
        sa.Column(
            "target_project_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "video_projects.id",
                ondelete="RESTRICT",
                name="fk_mcp_runs_target_project_id",
            ),
            nullable=True,
        ),
        sa.Column("initiator_actor_id", sa.String(length=255), nullable=False),
        sa.Column("key_id", sa.String(length=64), nullable=True),
        sa.Column("credential_path", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("credit_ceiling", sa.Integer(), nullable=False),
        sa.Column("sell_price_card_version", sa.String(length=64), nullable=False),
        sa.Column(
            "provisional",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("true"),
        ),
        sa.Column("appeal_window_hours", sa.Integer(), nullable=False),
        sa.Column("appeal_deadline", sa.DateTime(timezone=True), nullable=True),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("accepted_by_actor_id", sa.String(length=255), nullable=True),
        sa.Column(
            "context_pointers",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.UniqueConstraint("quote_id", name="uq_mcp_runs_quote_id"),
        sa.UniqueConstraint("owned_project_id", name="uq_mcp_runs_owned_project_id"),
        sa.CheckConstraint(
            "status IN ("
            "'queued', 'running', 'waiting_user', 'awaiting_acceptance', "
            "'accepted', 'appealing', 'waived', 'frozen_reconciliation', 'failed', 'cancelled'"
            ")",
            name="ck_mcp_runs_status",
        ),
        sa.CheckConstraint("credit_ceiling >= 0", name="ck_mcp_runs_credit_ceiling_non_neg"),
        sa.CheckConstraint("appeal_window_hours > 0", name="ck_mcp_runs_appeal_window_pos"),
    )
    op.create_index("ix_mcp_runs_tenant_created", "mcp_runs", ["tenant_id", "created_at"])
    op.create_index("ix_mcp_runs_status_deadline", "mcp_runs", ["status", "appeal_deadline"])

    op.create_table(
        "mcp_appeals",
        sa.Column("appeal_id", sa.String(length=64), primary_key=True),
        sa.Column(
            "tenant_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("tenants.id", ondelete="RESTRICT", name="fk_mcp_appeals_tenant_id"),
            nullable=False,
        ),
        sa.Column(
            "run_id",
            sa.String(length=64),
            sa.ForeignKey("mcp_runs.run_id", ondelete="RESTRICT", name="fk_mcp_appeals_run_id"),
            nullable=False,
        ),
        sa.Column("appellant_actor_id", sa.String(length=255), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column(
            "units",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("item", sa.String(length=128), nullable=True),
        sa.Column(
            "file_ids",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column(
            "status",
            sa.String(length=32),
            nullable=False,
            server_default=sa.text("'open'"),
        ),
        sa.Column("resolution_reason_code", sa.String(length=64), nullable=True),
        sa.Column("resolution_note", sa.Text(), nullable=True),
        sa.Column("resolved_by", sa.String(length=255), nullable=True),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.UniqueConstraint("run_id", name="uq_mcp_appeals_run_id"),
        sa.CheckConstraint(
            "status IN ('open', 'upheld_waived', 'rejected_settled')",
            name="ck_mcp_appeals_status",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(file_ids) = 'array' AND jsonb_array_length(file_ids) <= 5",
            name="ck_mcp_appeals_file_count",
        ),
    )
    op.create_index("ix_mcp_appeals_tenant_created", "mcp_appeals", ["tenant_id", "created_at"])

    op.create_table(
        "mcp_audit_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("sequence", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("request_id", sa.String(length=128), nullable=False),
        sa.Column("actor_id", sa.String(length=255), nullable=True),
        sa.Column("credential_path", sa.String(length=32), nullable=False),
        sa.Column("credential_id", sa.String(length=128), nullable=True),
        sa.Column("purpose", sa.String(length=32), nullable=True),
        sa.Column("account_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("action", sa.String(length=64), nullable=False),
        sa.Column("workflow_slug", sa.String(length=64), nullable=True),
        sa.Column("run_id", sa.String(length=64), nullable=True),
        sa.Column("http_status", sa.Integer(), nullable=False),
        sa.Column("result", sa.String(length=24), nullable=False),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("ip_hash", sa.String(length=64), nullable=True),
        sa.Column(
            "occurred_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.UniqueConstraint("sequence", name="uq_mae_sequence"),
        sa.CheckConstraint(
            "credential_path IN ("
            "'store_api_key', 'desktop_oidc', 'dev_static_map', 'unauthenticated'"
            ")",
            name="ck_mae_credential_path",
        ),
        sa.CheckConstraint(
            "result IN ('succeeded', 'failed', 'refused', 'rate_limited', 'revoked')",
            name="ck_mae_result",
        ),
    )
    op.create_index("ix_mae_tenant_occurred", "mcp_audit_events", ["tenant_id", "occurred_at"])
    op.create_index("ix_mae_request_id", "mcp_audit_events", ["request_id"])

    op.execute(
        """
        CREATE OR REPLACE FUNCTION prevent_mcp_audit_mutation()
        RETURNS TRIGGER AS $$
        BEGIN
            RAISE EXCEPTION 'mcp_audit_events is append-only and immutable';
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_mae_append_only
        BEFORE UPDATE OR DELETE ON mcp_audit_events
        FOR EACH ROW
        EXECUTE FUNCTION prevent_mcp_audit_mutation();
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_mae_append_only ON mcp_audit_events;")
    op.execute("DROP FUNCTION IF EXISTS prevent_mcp_audit_mutation();")
    op.drop_index("ix_mae_request_id", table_name="mcp_audit_events")
    op.drop_index("ix_mae_tenant_occurred", table_name="mcp_audit_events")
    op.drop_table("mcp_audit_events")

    op.drop_index("ix_mcp_appeals_tenant_created", table_name="mcp_appeals")
    op.drop_table("mcp_appeals")

    op.drop_index("ix_mcp_runs_status_deadline", table_name="mcp_runs")
    op.drop_index("ix_mcp_runs_tenant_created", table_name="mcp_runs")
    op.drop_table("mcp_runs")

    op.drop_index("ix_mcp_quotes_tenant_exp", table_name="mcp_quotes")
    op.drop_table("mcp_quotes")

    op.drop_index("ix_mcp_uploads_tenant_created", table_name="mcp_uploads")
    op.drop_table("mcp_uploads")

    op.drop_index("ix_mcp_key_monthly_usage_tenant_month", table_name="mcp_key_monthly_usage")
    op.drop_table("mcp_key_monthly_usage")

    op.drop_index("ix_mcp_api_keys_tenant_revoked", table_name="mcp_api_keys")
    op.drop_table("mcp_api_keys")
