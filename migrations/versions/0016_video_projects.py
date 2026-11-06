"""Add S1-S6 video project heads and append-only project events.

Revision ID: 0016_video_projects
Revises: 0015_video_generation_inputs
Create Date: 2026-11-07
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision: str = "0016_video_projects"
down_revision: str | None = "0015_video_generation_inputs"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SCENE_KEYS = (
    "'product_direct', 'brand_campaign', 'influencer_remix', "
    "'live_shoot_to_video', 'brand_vlog', 'fast_mode'"
)
_STATUSES = "'draft', 'running', 'awaiting_approval', 'completed', 'failed'"


def upgrade() -> None:
    op.create_table(
        "video_projects",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("scene_key", sa.String(length=48), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("brief", JSONB(), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("steps", JSONB(), nullable=False),
        sa.Column("current_step_index", sa.Integer(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            f"scene_key IN ({_SCENE_KEYS})", name="ck_video_projects_scene"
        ),
        sa.CheckConstraint(f"status IN ({_STATUSES})", name="ck_video_projects_status"),
        sa.CheckConstraint(
            "current_step_index >= 0", name="ck_video_projects_step_index"
        ),
        sa.CheckConstraint("revision >= 1", name="ck_video_projects_revision"),
        sa.CheckConstraint(
            "octet_length(title) BETWEEN 1 AND 500",
            name="ck_video_projects_title_size",
        ),
    )
    op.create_table(
        "video_project_events",
        sa.Column("sequence", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column(
            "project_id",
            UUID(as_uuid=True),
            sa.ForeignKey("video_projects.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("event_type", sa.String(length=48), nullable=False),
        sa.Column("payload", JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_video_project_events_project_sequence",
        "video_project_events",
        ["project_id", "sequence"],
    )
    op.execute(
        """
        CREATE FUNCTION reject_video_project_event_mutation()
        RETURNS trigger AS $$
        BEGIN
            RAISE EXCEPTION 'video_project_events are append-only';
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER video_project_events_append_only
        BEFORE UPDATE OR DELETE ON video_project_events
        FOR EACH ROW EXECUTE FUNCTION reject_video_project_event_mutation();
        """
    )


def downgrade() -> None:
    op.execute(
        "DROP TRIGGER IF EXISTS video_project_events_append_only "
        "ON video_project_events"
    )
    op.execute("DROP FUNCTION IF EXISTS reject_video_project_event_mutation()")
    op.drop_index(
        "ix_video_project_events_project_sequence",
        table_name="video_project_events",
    )
    op.drop_table("video_project_events")
    op.drop_table("video_projects")
