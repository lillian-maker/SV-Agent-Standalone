"""Add the video generation head, append-only events and artifact receipt.

Revision ID: 0014_video_generations
Revises: 0013_provider_credentials
Create Date: 2026-11-06
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision: str = "0014_video_generations"
down_revision: str | None = "0013_provider_credentials"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SCENE_KEYS = (
    "'product_direct', 'brand_campaign', 'influencer_remix', "
    "'live_shoot_to_video', 'brand_vlog', 'fast_mode'"
)
_STATUSES = "'queued', 'submitted', 'running', 'succeeded', 'failed', 'cancelled'"
_MODELS = (
    "'minimax-video-h3', 'kling-video-v3', 'kling-video-v4', "
    "'kling-video-motion-control-v3.0', 'pixverse-video-c1'"
)


def upgrade() -> None:
    op.create_table(
        "video_generations",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("idempotency_key", sa.String(length=255), nullable=False),
        sa.Column("input_digest", sa.String(length=64), nullable=False),
        sa.Column("scene_key", sa.String(length=48), nullable=False),
        sa.Column("prompt", sa.Text(), nullable=False),
        sa.Column("requested_model", sa.String(length=100)),
        sa.Column("model", sa.String(length=100), nullable=False),
        sa.Column("fallback_model", sa.String(length=100), nullable=False),
        sa.Column("duration_seconds", sa.Integer(), nullable=False),
        sa.Column("resolution", sa.String(length=16), nullable=False),
        sa.Column("aspect_ratio", sa.String(length=16), nullable=False),
        sa.Column("audio", sa.Boolean(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("provider", sa.String(length=32)),
        sa.Column("provider_task_id", sa.String(length=255)),
        sa.Column("artifact", JSONB()),
        sa.Column("error_code", sa.String(length=64)),
        sa.Column("error_message", sa.Text()),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("idempotency_key", name="uq_video_generations_idempotency"),
        sa.CheckConstraint(
            f"scene_key IN ({_SCENE_KEYS})", name="ck_video_generations_scene"
        ),
        sa.CheckConstraint(
            f"status IN ({_STATUSES})", name="ck_video_generations_status"
        ),
        sa.CheckConstraint(f"model IN ({_MODELS})", name="ck_video_generations_model"),
        sa.CheckConstraint(
            f"fallback_model IN ({_MODELS})",
            name="ck_video_generations_fallback_model",
        ),
        sa.CheckConstraint(
            "duration_seconds > 0", name="ck_video_generations_duration"
        ),
        sa.CheckConstraint("revision >= 1", name="ck_video_generations_revision"),
        sa.CheckConstraint(
            "octet_length(prompt) BETWEEN 1 AND 20000",
            name="ck_video_generations_prompt_size",
        ),
    )
    op.create_table(
        "video_generation_events",
        sa.Column("sequence", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column(
            "generation_id",
            UUID(as_uuid=True),
            sa.ForeignKey("video_generations.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("event_type", sa.String(length=48), nullable=False),
        sa.Column("payload", JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_video_generation_events_generation_sequence",
        "video_generation_events",
        ["generation_id", "sequence"],
    )
    op.execute(
        """
        CREATE FUNCTION reject_video_generation_event_mutation()
        RETURNS trigger AS $$
        BEGIN
            RAISE EXCEPTION 'video_generation_events are append-only';
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER video_generation_events_append_only
        BEFORE UPDATE OR DELETE ON video_generation_events
        FOR EACH ROW EXECUTE FUNCTION reject_video_generation_event_mutation();
        """
    )


def downgrade() -> None:
    op.execute(
        "DROP TRIGGER IF EXISTS video_generation_events_append_only "
        "ON video_generation_events"
    )
    op.execute("DROP FUNCTION IF EXISTS reject_video_generation_event_mutation()")
    op.drop_index(
        "ix_video_generation_events_generation_sequence",
        table_name="video_generation_events",
    )
    op.drop_table("video_generation_events")
    op.drop_table("video_generations")
