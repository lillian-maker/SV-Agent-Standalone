"""Allow video_projects.status = 'cancelled' (OBS-02).

Revision ID: 0042_project_cancelled_status
Revises: 0041_avatar_licensing_dubbing
Create Date: 2026-12-31
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0042_project_cancelled_status"
down_revision: str | None = "0041_avatar_licensing_dubbing"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OLD_STATUSES = "'draft', 'running', 'awaiting_approval', 'completed', 'failed'"
_NEW_STATUSES = "'draft', 'running', 'awaiting_approval', 'completed', 'failed', 'cancelled'"


def upgrade() -> None:
    op.drop_constraint("ck_video_projects_status", "video_projects", type_="check")
    op.create_check_constraint(
        "ck_video_projects_status",
        "video_projects",
        f"status IN ({_NEW_STATUSES})",
    )


def downgrade() -> None:
    op.execute(
        "UPDATE video_projects SET status = 'failed' WHERE status = 'cancelled'"
    )
    op.drop_constraint("ck_video_projects_status", "video_projects", type_="check")
    op.create_check_constraint(
        "ck_video_projects_status",
        "video_projects",
        f"status IN ({_OLD_STATUSES})",
    )
