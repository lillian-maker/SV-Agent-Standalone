"""Add first/last frame, reference media and motion inputs to video generations.

Revision ID: 0015_video_generation_inputs
Revises: 0014_video_generations
Create Date: 2026-11-06
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0015_video_generation_inputs"
down_revision: str | None = "0014_video_generations"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "video_generations",
        sa.Column(
            "inputs",
            JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
    )


def downgrade() -> None:
    op.drop_column("video_generations", "inputs")
