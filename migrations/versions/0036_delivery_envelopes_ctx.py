"""Add immutable video_delivery_envelopes and context_pointers guard trigger (B5 / AD-7).

Revision ID: 0036_delivery_envelopes_ctx
Revises: 0035_studio_uploads_limits_cap
Create Date: 2026-12-28
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0036_delivery_envelopes_ctx"
down_revision = "0035_studio_uploads_limits_cap"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "video_delivery_envelopes",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "tenant_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("tenants.id", ondelete="RESTRICT", name="fk_vde_tenant_id"),
            nullable=False,
        ),
        sa.Column(
            "project_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("video_projects.id", ondelete="RESTRICT", name="fk_vde_project_id"),
            nullable=False,
        ),
        sa.Column("artifact_id", sa.String(length=128), nullable=False),
        sa.Column("stage_id", sa.String(length=32), nullable=False),
        sa.Column("producer_role_label", sa.String(length=128), nullable=False),
        sa.Column("schema_ver", sa.String(length=64), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("supersedes_artifact_id", sa.String(length=128), nullable=True),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column(
            "evidence_refs",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column(
            "known_unknowns",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("acceptance_status", sa.String(length=32), nullable=False),
        sa.Column(
            "context_pointers",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("assembly_storage_path", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("version >= 1", name="ck_vde_version_positive"),
        sa.CheckConstraint("octet_length(content_hash) = 64", name="ck_vde_content_hash_len"),
        sa.CheckConstraint(
            "acceptance_status IN ('pending_review', 'accepted', 'rework_required', 'rejected')",
            name="ck_vde_acceptance_status",
        ),
        sa.UniqueConstraint("artifact_id", name="uq_vde_artifact_id"),
        sa.UniqueConstraint("project_id", "version", name="uq_vde_project_version"),
        sa.UniqueConstraint("project_id", "content_hash", name="uq_vde_project_content_hash"),
    )
    op.create_index(
        "ix_vde_tenant_project_version",
        "video_delivery_envelopes",
        ["tenant_id", "project_id", sa.text("version DESC")],
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION rem_guard_vde_immutable()
        RETURNS TRIGGER AS $$
        BEGIN
            RAISE EXCEPTION 'video_delivery_envelopes is append-only and immutable';
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_vde_immutable
        BEFORE UPDATE OR DELETE ON video_delivery_envelopes
        FOR EACH ROW
        EXECUTE FUNCTION rem_guard_vde_immutable();
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION rem_guard_video_projects_ctx_immutable()
        RETURNS TRIGGER AS $$
        BEGIN
            IF OLD.context_pointers IS DISTINCT FROM NEW.context_pointers THEN
                RAISE EXCEPTION 'video_projects.context_pointers is immutable after insert';
            END IF;
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_video_projects_ctx_immutable
        BEFORE UPDATE ON video_projects
        FOR EACH ROW
        EXECUTE FUNCTION rem_guard_video_projects_ctx_immutable();
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_video_projects_ctx_immutable ON video_projects;")
    op.execute("DROP FUNCTION IF EXISTS rem_guard_video_projects_ctx_immutable();")
    op.execute("DROP TRIGGER IF EXISTS trg_vde_immutable ON video_delivery_envelopes;")
    op.execute("DROP FUNCTION IF EXISTS rem_guard_vde_immutable();")
    op.drop_index("ix_vde_tenant_project_version", table_name="video_delivery_envelopes")
    op.drop_table("video_delivery_envelopes")
