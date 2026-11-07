"""Add controlled source and live-footage assets for video projects.

Revision ID: 0019_video_project_assets
Revises: 0018_tencent_vod_aigc_provider
Create Date: 2026-11-08
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision: str = "0019_video_project_assets"
down_revision: str | None = "0018_tencent_vod_aigc_provider"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_ASSET_KINDS = "'source_video', 'live_footage'"


def upgrade() -> None:
    op.create_table(
        "video_project_assets",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "project_id",
            UUID(as_uuid=True),
            sa.ForeignKey("video_projects.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("storage_path", sa.Text(), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("mime_type", sa.String(length=128), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("duration_seconds", sa.Float(), nullable=True),
        sa.Column("width", sa.Integer(), nullable=True),
        sa.Column("height", sa.Integer(), nullable=True),
        sa.Column("video_codec", sa.String(length=32), nullable=True),
        sa.Column("has_audio", sa.Boolean(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            f"kind IN ({_ASSET_KINDS})",
            name="ck_video_project_assets_kind",
        ),
        sa.CheckConstraint(
            "octet_length(sha256) = 64",
            name="ck_video_project_assets_sha256",
        ),
        sa.CheckConstraint(
            "size_bytes > 0",
            name="ck_video_project_assets_size",
        ),
        sa.UniqueConstraint(
            "project_id",
            "kind",
            "sha256",
            name="uq_video_project_assets_project_kind_sha",
        ),
    )
    op.create_index(
        "ix_video_project_assets_project_created",
        "video_project_assets",
        ["project_id", "created_at"],
    )
    op.execute(
        """
        CREATE FUNCTION reject_video_project_asset_mutation()
        RETURNS trigger AS $$
        BEGIN
            RAISE EXCEPTION 'video_project_assets are append-only';
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER video_project_assets_append_only
        BEFORE UPDATE OR DELETE ON video_project_assets
        FOR EACH ROW EXECUTE FUNCTION reject_video_project_asset_mutation();
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS video_project_assets_append_only ON video_project_assets")
    op.execute("DROP FUNCTION IF EXISTS reject_video_project_asset_mutation()")
    op.drop_index(
        "ix_video_project_assets_project_created",
        table_name="video_project_assets",
    )
    op.drop_table("video_project_assets")
