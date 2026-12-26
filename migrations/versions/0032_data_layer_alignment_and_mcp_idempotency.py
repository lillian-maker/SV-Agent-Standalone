"""Add 10 missing query indexes (CONCURRENTLY) and mcp_idempotency_records table.

M3-4 (TODO-P1-22 / TECH-008 / CF-01).
Parented on M3-2's 0031_media_asset_library.
Historical 25 `alembic check` drifts are closed purely in ORM metadata without DDL changes.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0032_data_align_mcp_idempotency"
down_revision: str | None = "0031_media_asset_library"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_CONCURRENT_INDEXES: tuple[tuple[str, str], ...] = (
    (
        "ix_jobs_tenant_state_created",
        (
            "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_jobs_tenant_state_created "
            "ON jobs (tenant_id, state, created_at)"
        ),
    ),
    (
        "ix_jobs_tenant_result_id",
        (
            "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_jobs_tenant_result_id "
            "ON jobs (tenant_id, result_id) WHERE result_id IS NOT NULL"
        ),
    ),
    (
        "ix_video_projects_tenant_status_created",
        (
            "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_video_projects_tenant_status_created "
            "ON video_projects (tenant_id, status, created_at)"
        ),
    ),
    (
        "ix_script_generations_snapshot_id",
        (
            "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_script_generations_snapshot_id "
            "ON script_generations (snapshot_id)"
        ),
    ),
    (
        "ix_script_versions_parent_version_id",
        (
            "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_script_versions_parent_version_id "
            "ON script_versions (parent_version_id) WHERE parent_version_id IS NOT NULL"
        ),
    ),
    (
        "ix_storyboard_versions_snapshot_id",
        (
            "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_storyboard_versions_snapshot_id "
            "ON storyboard_versions (snapshot_id)"
        ),
    ),
    (
        "ix_video_generations_tenant_status_created",
        (
            "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_video_generations_tenant_status_created "
            "ON video_generations (tenant_id, status, created_at)"
        ),
    ),
    (
        "ix_sv_tool_runs_task_run_status",
        (
            "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_sv_tool_runs_task_run_status "
            "ON sv_tool_runs (task_id, run_id, status)"
        ),
    ),
    (
        "ix_sv_approval_requests_task_run_created",
        (
            "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_sv_approval_requests_task_run_created "
            "ON sv_approval_requests (task_id, run_id, created_at)"
        ),
    ),
    (
        "ix_sv_runtime_lineage_links_task_run",
        (
            "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_sv_runtime_lineage_links_task_run "
            "ON sv_runtime_lineage_links (task_id, run_id)"
        ),
    ),
)


def upgrade() -> None:
    op.create_table(
        "mcp_idempotency_records",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "tenant_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "tenants.id",
                ondelete="RESTRICT",
                name="fk_mcp_idempotency_records_tenant_id",
            ),
            nullable=False,
        ),
        sa.Column("idempotency_key", sa.String(length=255), nullable=False),
        sa.Column("quote_id", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("run_id", sa.String(length=64), nullable=True),
        sa.Column("response_payload", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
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
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "tenant_id",
            "idempotency_key",
            name="uq_mcp_idempotency_tenant_key",
        ),
        sa.CheckConstraint(
            "octet_length(idempotency_key) BETWEEN 1 AND 255",
            name="ck_mcp_idempotency_key_size",
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'completed')",
            name="ck_mcp_idempotency_status",
        ),
        sa.CheckConstraint(
            "(status = 'pending' AND run_id IS NULL AND response_payload IS NULL) "
            "OR (status = 'completed' AND run_id IS NOT NULL AND response_payload IS NOT NULL)",
            name="ck_mcp_idempotency_status_fields",
        ),
        sa.CheckConstraint(
            "expires_at > created_at",
            name="ck_mcp_idempotency_expires_after_created",
        ),
    )
    op.create_index(
        "ix_mcp_idempotency_expires_at",
        "mcp_idempotency_records",
        ["expires_at"],
    )

    with op.get_context().autocommit_block():
        for _index_name, create_sql in _CONCURRENT_INDEXES:
            op.execute(create_sql)


def downgrade() -> None:
    with op.get_context().autocommit_block():
        for index_name, _create_sql in reversed(_CONCURRENT_INDEXES):
            op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {index_name}")

    op.drop_index("ix_mcp_idempotency_expires_at", table_name="mcp_idempotency_records")
    op.drop_table("mcp_idempotency_records")
