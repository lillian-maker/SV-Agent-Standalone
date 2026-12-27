"""Add web_sessions and web_launch_ticket_redemptions governance tables (B1 / ADR 0018).

Revision ID: 0033_web_sessions_and_tickets
Revises: 0032_data_align_mcp_idempotency
Create Date: 2026-12-27
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0033_web_sessions_and_tickets"
down_revision = "0032_data_align_mcp_idempotency"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "web_sessions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("session_id_hash", sa.String(length=64), nullable=False),
        sa.Column("user_id", sa.String(length=128), nullable=False),
        sa.Column("current_tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("csrf_salt", sa.String(length=64), nullable=False),
        sa.Column("display_name", sa.String(length=120), nullable=False),
        sa.Column("email_masked", sa.String(length=128), nullable=True),
        sa.Column("auth_method", sa.String(length=24), nullable=False),
        sa.Column("ip_hash", sa.String(length=64), nullable=False),
        sa.Column("ua_hash", sa.String(length=64), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "last_seen_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("idle_expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("absolute_expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_reason", sa.String(length=64), nullable=True),
        sa.Column("rotated_to_session_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["identity_users.id"],
            name="fk_web_sessions_user_id",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["current_tenant_id"],
            ["tenants.id"],
            name="fk_web_sessions_current_tenant_id",
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("session_id_hash", name="uq_web_sessions_sid_hash"),
        sa.CheckConstraint(
            "octet_length(session_id_hash) = 64",
            name="ck_web_sessions_sid_hash_len",
        ),
        sa.CheckConstraint(
            "octet_length(csrf_salt) >= 16",
            name="ck_web_sessions_csrf_salt_len",
        ),
        sa.CheckConstraint(
            "auth_method IN ('oidc_pkce', 'launch_ticket')",
            name="ck_web_sessions_auth_method",
        ),
        sa.CheckConstraint(
            "octet_length(ip_hash) = 64",
            name="ck_web_sessions_ip_hash_len",
        ),
        sa.CheckConstraint(
            "octet_length(ua_hash) = 64",
            name="ck_web_sessions_ua_hash_len",
        ),
        sa.CheckConstraint(
            "idle_expires_at <= absolute_expires_at",
            name="ck_web_sessions_idle_le_abs",
        ),
    )
    op.create_index(
        "ix_web_sessions_user_active",
        "web_sessions",
        ["user_id", "last_seen_at"],
        postgresql_where=sa.text("revoked_at IS NULL"),
    )
    op.create_index(
        "ix_web_sessions_expires",
        "web_sessions",
        ["absolute_expires_at"],
    )

    op.create_table(
        "web_launch_ticket_redemptions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("issuer", sa.String(length=128), nullable=False),
        sa.Column("audience", sa.String(length=128), nullable=False),
        sa.Column("jti_hash", sa.String(length=64), nullable=False),
        sa.Column("user_id", sa.String(length=128), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("ticket_expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "redeemed_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["identity_users.id"],
            name="fk_wltr_user_id",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_wltr_tenant_id",
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint(
            "issuer",
            "audience",
            "jti_hash",
            name="uq_wltr_iss_aud_jti",
        ),
        sa.CheckConstraint(
            "octet_length(jti_hash) = 64",
            name="ck_wltr_jti_hash_len",
        ),
    )


def downgrade() -> None:
    op.drop_table("web_launch_ticket_redemptions")
    op.drop_index("ix_web_sessions_expires", table_name="web_sessions")
    op.drop_index("ix_web_sessions_user_active", table_name="web_sessions")
    op.drop_table("web_sessions")
