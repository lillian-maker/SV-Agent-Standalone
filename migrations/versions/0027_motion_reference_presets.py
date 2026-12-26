"""Add tenant-scoped motion_reference_presets table (M2-5 / PROD-009 / DEC-M2-02).

Revision ID: 0027_motion_reference_presets
Revises: 0026_video_project_fact_binding
Create Date: 2026-12-26
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0027_motion_reference_presets"
down_revision: str | None = "0026_video_project_fact_binding"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "motion_reference_presets",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("preset_key", sa.String(length=128), nullable=False),
        sa.Column("label", sa.String(length=160), nullable=False),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column("object_key", sa.String(length=512), nullable=False),
        sa.Column("storage_scope", sa.String(length=16), nullable=False, server_default="tenant"),
        sa.Column("duration_seconds", sa.Float(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default="true"),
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
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint(
            "tenant_id",
            "preset_key",
            name="uq_motion_reference_presets_tenant_key",
        ),
        sa.CheckConstraint(
            "length(btrim(object_key)) > 0 AND object_key !~* '^https?://'",
            name="ck_mrp_object_key_no_url",
        ),
        sa.CheckConstraint(
            "storage_scope IN ('tenant', 'raw')",
            name="ck_mrp_storage_scope",
        ),
        sa.CheckConstraint(
            "duration_seconds > 0",
            name="ck_mrp_duration_positive",
        ),
    )
    op.create_index(
        "ix_motion_reference_presets_tenant_active",
        "motion_reference_presets",
        ["tenant_id", "is_active"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_motion_reference_presets_tenant_active",
        table_name="motion_reference_presets",
    )
    op.drop_table("motion_reference_presets")
