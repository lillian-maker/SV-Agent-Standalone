"""Add Studio direct uploads, PG rate limits, SSE leases, idempotency, and budget overrides (B3).

Revision ID: 0035_studio_uploads_limits_cap
Revises: 0034_shots_and_multiclip
Create Date: 2026-12-27
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0035_studio_uploads_limits_cap"
down_revision = "0034_shots_and_multiclip"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "video_projects",
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "video_projects",
        sa.Column(
            "context_pointers",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
    )
    op.create_index(
        "ix_video_projects_tenant_updated_id",
        "video_projects",
        ["tenant_id", sa.text("updated_at DESC"), sa.text("id DESC")],
    )

    op.create_table(
        "direct_uploads",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("object_key", sa.Text(), nullable=False),
        sa.Column("filename", sa.String(length=180), nullable=False),
        sa.Column("declared_content_type", sa.String(length=128), nullable=False),
        sa.Column("declared_size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("max_size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("purpose", sa.String(length=32), nullable=False),
        sa.Column("storage_backend", sa.String(length=16), nullable=False),
        sa.Column("signature_nonce", sa.String(length=64), nullable=False),
        sa.Column(
            "status",
            sa.String(length=16),
            nullable=False,
            server_default=sa.text("'initiated'"),
        ),
        sa.Column("actual_size_bytes", sa.BigInteger(), nullable=True),
        sa.Column("verified_mime_type", sa.String(length=128), nullable=True),
        sa.Column("sha256", sa.String(length=64), nullable=True),
        sa.Column("width", sa.Integer(), nullable=True),
        sa.Column("height", sa.Integer(), nullable=True),
        sa.Column("duration_seconds", sa.Float(), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_direct_uploads_tenant_id",
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("object_key", name="uq_direct_uploads_object_key"),
        sa.CheckConstraint(
            "purpose IN ('product_image', 'reference_video', 'shot_media')",
            name="ck_direct_uploads_purpose",
        ),
        sa.CheckConstraint(
            "storage_backend IN ('local', 'cos')",
            name="ck_direct_uploads_backend",
        ),
        sa.CheckConstraint(
            "status IN ('initiated', 'uploaded', 'verified', 'rejected', 'expired')",
            name="ck_direct_uploads_status",
        ),
        sa.CheckConstraint(
            "declared_size_bytes >= 1 AND max_size_bytes >= declared_size_bytes",
            name="ck_direct_uploads_sizes",
        ),
        sa.CheckConstraint(
            "actual_size_bytes IS NULL OR actual_size_bytes >= 0",
            name="ck_direct_uploads_actual_size",
        ),
        sa.CheckConstraint(
            "sha256 IS NULL OR octet_length(sha256) = 64",
            name="ck_direct_uploads_sha256",
        ),
    )
    op.create_index(
        "ix_direct_uploads_tenant_status",
        "direct_uploads",
        ["tenant_id", "status", "expires_at"],
    )

    op.create_table(
        "tenant_rate_limit_windows",
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("bucket_key", sa.String(length=64), nullable=False),
        sa.Column("window_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "count",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_trlw_tenant_id",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("tenant_id", "bucket_key", "window_start"),
        sa.CheckConstraint("count >= 0", name="ck_trlw_count_non_negative"),
    )
    op.create_index(
        "ix_trlw_expires_at",
        "tenant_rate_limit_windows",
        ["expires_at"],
    )

    op.create_table(
        "tenant_sse_connections",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("session_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("client_ip_hash", sa.String(length=64), nullable=False),
        sa.Column("connected_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_tsse_tenant_id",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["video_projects.id"],
            name="fk_tsse_project_id",
            ondelete="RESTRICT",
        ),
    )
    op.create_index(
        "ix_tsse_tenant_expires",
        "tenant_sse_connections",
        ["tenant_id", "expires_at"],
    )
    op.create_index(
        "ix_tsse_project",
        "tenant_sse_connections",
        ["project_id"],
    )

    op.create_table(
        "studio_idempotency_records",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("operation", sa.String(length=64), nullable=False),
        sa.Column("idempotency_key", sa.String(length=255), nullable=False),
        sa.Column("request_digest", sa.String(length=64), nullable=False),
        sa.Column("response_status", sa.Integer(), nullable=False),
        sa.Column(
            "response_body",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_studio_idem_tenant_id",
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint(
            "tenant_id",
            "operation",
            "idempotency_key",
            name="uq_studio_idem_tenant_op_key",
        ),
        sa.CheckConstraint(
            "request_digest ~ '^[0-9a-f]{64}$'",
            name="ck_studio_idem_digest",
        ),
    )
    op.create_index(
        "ix_studio_idem_expires_at",
        "studio_idempotency_records",
        ["expires_at"],
    )

    op.create_table(
        "video_project_budget_overrides",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("confirmed_by_user_id", sa.String(length=128), nullable=False),
        sa.Column("confirmed_by_role", sa.String(length=32), nullable=False),
        sa.Column("previous_max_video_seconds", sa.Float(), nullable=False),
        sa.Column("new_max_video_seconds", sa.Float(), nullable=False),
        sa.Column("previous_max_credits", sa.Integer(), nullable=False),
        sa.Column("new_max_credits", sa.Integer(), nullable=False),
        sa.Column("previous_max_paid_submits", sa.Integer(), nullable=False),
        sa.Column("new_max_paid_submits", sa.Integer(), nullable=False),
        sa.Column("estimated_additional_credits", sa.Integer(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("idempotency_key", sa.String(length=255), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["video_projects.id"],
            name="fk_vpbo_project_id",
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint(
            "project_id",
            "idempotency_key",
            name="uq_vpbo_project_idempotency",
        ),
        sa.CheckConstraint(
            "new_max_video_seconds >= previous_max_video_seconds "
            "AND new_max_credits >= previous_max_credits "
            "AND new_max_paid_submits >= previous_max_paid_submits",
            name="ck_vpbo_monotonic_widen",
        ),
        sa.CheckConstraint(
            "estimated_additional_credits >= 0",
            name="ck_vpbo_estimated_credits_non_negative",
        ),
    )
    op.create_index(
        "ix_vpbo_project_created",
        "video_project_budget_overrides",
        ["project_id", sa.text("created_at DESC"), sa.text("id DESC")],
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION guard_vpbo_immutable()
        RETURNS trigger AS $$
        BEGIN
            RAISE EXCEPTION 'video_project_budget_overrides is append-only';
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_vpbo_immutable
        BEFORE UPDATE OR DELETE ON video_project_budget_overrides
        FOR EACH ROW
        EXECUTE FUNCTION guard_vpbo_immutable();
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_vpbo_immutable ON video_project_budget_overrides")
    op.execute("DROP FUNCTION IF EXISTS guard_vpbo_immutable()")
    op.drop_index("ix_vpbo_project_created", table_name="video_project_budget_overrides")
    op.drop_table("video_project_budget_overrides")
    op.drop_index("ix_studio_idem_expires_at", table_name="studio_idempotency_records")
    op.drop_table("studio_idempotency_records")
    op.drop_index("ix_tsse_project", table_name="tenant_sse_connections")
    op.drop_index("ix_tsse_tenant_expires", table_name="tenant_sse_connections")
    op.drop_table("tenant_sse_connections")
    op.drop_index("ix_trlw_expires_at", table_name="tenant_rate_limit_windows")
    op.drop_table("tenant_rate_limit_windows")
    op.drop_index("ix_direct_uploads_tenant_status", table_name="direct_uploads")
    op.drop_table("direct_uploads")
    op.drop_index("ix_video_projects_tenant_updated_id", table_name="video_projects")
    op.drop_column("video_projects", "context_pointers")
    op.drop_column("video_projects", "archived_at")
