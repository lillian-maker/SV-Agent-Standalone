"""Bind video projects to immutable product fact snapshots.

Revision ID: 0026_video_project_fact_binding
Revises: 0024_tenant_constraints_contract
Create Date: 2026-12-26
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0026_video_project_fact_binding"
# Temporarily targets 0024 during parallel development with M2-3 (0025_identity_bearer_governance).
# After M2-3 merges into sv/M2-integration, rebase and repoint down_revision to
# "0025_identity_bearer_governance", then re-run upgrade -> downgrade -> upgrade.
down_revision = "0024_tenant_constraints_contract"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "video_projects",
        sa.Column("product_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.add_column(
        "video_projects",
        sa.Column("fact_snapshot_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.add_column(
        "video_projects",
        sa.Column(
            "fact_binding_mode",
            sa.String(length=24),
            nullable=False,
            server_default=sa.text("'legacy_unbound'"),
        ),
    )
    op.add_column(
        "video_projects",
        sa.Column(
            "selected_fact_ids",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
    )
    op.add_column(
        "video_projects",
        sa.Column(
            "excluded_fact_ids",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
    )

    op.create_foreign_key(
        "fk_video_projects_product_id",
        "video_projects",
        "product_sources",
        ["product_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_foreign_key(
        "fk_video_projects_fact_snapshot_id",
        "video_projects",
        "product_snapshots",
        ["fact_snapshot_id"],
        ["id"],
        ondelete="RESTRICT",
    )

    op.create_check_constraint(
        "ck_video_projects_fact_binding_mode",
        "video_projects",
        "fact_binding_mode IN ('bound', 'exempt', 'legacy_unbound')",
    )
    op.create_check_constraint(
        "ck_video_projects_fact_ids_arrays",
        "video_projects",
        "jsonb_typeof(selected_fact_ids) = 'array' AND jsonb_typeof(excluded_fact_ids) = 'array'",
    )
    op.create_check_constraint(
        "ck_video_projects_fact_binding_consistency",
        "video_projects",
        "(fact_binding_mode = 'bound' AND product_id IS NOT NULL "
        "AND fact_snapshot_id IS NOT NULL AND jsonb_array_length(selected_fact_ids) >= 1) "
        "OR (fact_binding_mode IN ('exempt', 'legacy_unbound') "
        "AND product_id IS NULL AND fact_snapshot_id IS NULL)",
    )

    op.create_index(
        "ix_video_projects_tenant_snapshot",
        "video_projects",
        ["tenant_id", "fact_snapshot_id"],
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION guard_video_projects_fact_binding_immutable()
        RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF NEW.product_id IS DISTINCT FROM OLD.product_id
               OR NEW.fact_snapshot_id IS DISTINCT FROM OLD.fact_snapshot_id
               OR NEW.fact_binding_mode IS DISTINCT FROM OLD.fact_binding_mode
               OR NEW.selected_fact_ids IS DISTINCT FROM OLD.selected_fact_ids
               OR NEW.excluded_fact_ids IS DISTINCT FROM OLD.excluded_fact_ids THEN
                RAISE EXCEPTION 'video_projects fact binding columns are immutable';
            END IF;
            RETURN NEW;
        END;
        $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_video_projects_fact_binding_immutable
        BEFORE UPDATE ON video_projects
        FOR EACH ROW
        EXECUTE FUNCTION guard_video_projects_fact_binding_immutable()
        """
    )


def downgrade() -> None:
    op.execute(
        "DROP TRIGGER IF EXISTS trg_video_projects_fact_binding_immutable ON video_projects"
    )
    op.execute("DROP FUNCTION IF EXISTS guard_video_projects_fact_binding_immutable()")
    op.drop_index("ix_video_projects_tenant_snapshot", table_name="video_projects")
    op.drop_constraint(
        "ck_video_projects_fact_binding_consistency",
        "video_projects",
        type_="check",
    )
    op.drop_constraint(
        "ck_video_projects_fact_ids_arrays",
        "video_projects",
        type_="check",
    )
    op.drop_constraint(
        "ck_video_projects_fact_binding_mode",
        "video_projects",
        type_="check",
    )
    op.drop_constraint(
        "fk_video_projects_fact_snapshot_id",
        "video_projects",
        type_="foreignkey",
    )
    op.drop_constraint(
        "fk_video_projects_product_id",
        "video_projects",
        type_="foreignkey",
    )
    op.drop_column("video_projects", "excluded_fact_ids")
    op.drop_column("video_projects", "selected_fact_ids")
    op.drop_column("video_projects", "fact_binding_mode")
    op.drop_column("video_projects", "fact_snapshot_id")
    op.drop_column("video_projects", "product_id")
