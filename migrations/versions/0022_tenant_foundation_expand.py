"""Expand schema with multi-tenant governance tables and nullable tenant_id columns.

Revision ID: 0022_tenant_foundation_expand
Revises: 0021_video_project_outbox
Create Date: 2026-12-26
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0022_tenant_foundation_expand"
down_revision = "0021_video_project_outbox"
branch_labels = None
depends_on = None

_DIRECT_TENANT_TABLES_WITH_INDEXES: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("product_sources", "ix_product_sources_tenant_retrieved", ("tenant_id", "retrieved_at")),
    ("jobs", "ix_jobs_tenant_created", ("tenant_id", "created_at")),
    ("outbox_events", "ix_outbox_events_tenant_id", ("tenant_id",)),
    ("video_projects", "ix_video_projects_tenant_created", ("tenant_id", "created_at")),
    ("video_project_outbox_events", "ix_vpoe_tenant_id", ("tenant_id",)),
    ("worker_dead_letters", "ix_wdl_tenant_id", ("tenant_id",)),
    ("video_generations", "ix_video_generations_tenant_created", ("tenant_id", "created_at")),
    ("sv_tasks", "ix_sv_tasks_tenant_updated", ("tenant_id", "updated_at")),
    ("sv_command_receipts", "ix_sv_command_receipts_tenant_id", ("tenant_id",)),
)


def upgrade() -> None:
    op.create_table(
        "tenants",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("kind", sa.String(length=24), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column(
            "status",
            sa.String(length=24),
            nullable=False,
            server_default=sa.text("'active'"),
        ),
        sa.Column("billing_account_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint("kind IN ('personal', 'organization')", name="ck_tenants_kind"),
        sa.CheckConstraint(
            "octet_length(btrim(name)) BETWEEN 1 AND 200",
            name="ck_tenants_name_size",
        ),
        sa.CheckConstraint(
            "status IN ('active', 'suspended', 'archived')",
            name="ck_tenants_status",
        ),
    )
    op.create_index(
        "uq_tenants_billing_account_id",
        "tenants",
        ["billing_account_id"],
        unique=True,
        postgresql_where=sa.text("billing_account_id IS NOT NULL"),
    )

    op.create_table(
        "org_units",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("parent_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_org_units_tenant_id",
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("tenant_id", "id", name="uq_org_units_tenant_id_id"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "parent_id"],
            ["org_units.tenant_id", "org_units.id"],
            name="fk_org_units_tenant_parent",
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint(
            "parent_id IS NULL OR parent_id <> id",
            name="ck_org_units_not_self_parent",
        ),
        sa.CheckConstraint(
            "octet_length(btrim(name)) BETWEEN 1 AND 200",
            name="ck_org_units_name_size",
        ),
    )
    op.create_index("ix_org_units_tenant_parent", "org_units", ["tenant_id", "parent_id"])

    op.create_table(
        "tenant_memberships",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", sa.String(length=128), nullable=False),
        sa.Column("role", sa.String(length=24), nullable=False),
        sa.Column(
            "status",
            sa.String(length=24),
            nullable=False,
            server_default=sa.text("'active'"),
        ),
        sa.Column("org_unit_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_tenant_memberships_tenant_id",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "org_unit_id"],
            ["org_units.tenant_id", "org_units.id"],
            name="fk_tenant_memberships_org_unit",
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint(
            "tenant_id",
            "user_id",
            name="uq_tenant_memberships_tenant_user",
        ),
        sa.CheckConstraint(
            "octet_length(btrim(user_id)) BETWEEN 1 AND 128",
            name="ck_tenant_memberships_user_id_size",
        ),
        sa.CheckConstraint(
            "role IN ('owner', 'admin', 'member', 'billing_admin')",
            name="ck_tenant_memberships_role",
        ),
        sa.CheckConstraint(
            "status IN ('active', 'disabled', 'revoked')",
            name="ck_tenant_memberships_status",
        ),
    )
    op.create_index(
        "ix_tenant_memberships_user_status",
        "tenant_memberships",
        ["user_id", "status"],
    )

    # Expand phase: add nullable tenant_id to all 10 direct-tenant business tables.
    op.add_column(
        "provider_credentials",
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    for table_name, index_name, index_cols in _DIRECT_TENANT_TABLES_WITH_INDEXES:
        op.add_column(
            table_name,
            sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        )
        op.create_index(index_name, table_name, list(index_cols))


def downgrade() -> None:
    for table_name, index_name, _index_cols in reversed(_DIRECT_TENANT_TABLES_WITH_INDEXES):
        op.drop_index(index_name, table_name=table_name)
        op.drop_column(table_name, "tenant_id")
    op.drop_column("provider_credentials", "tenant_id")

    op.drop_index("ix_tenant_memberships_user_status", table_name="tenant_memberships")
    op.drop_table("tenant_memberships")
    op.drop_index("ix_org_units_tenant_parent", table_name="org_units")
    op.drop_table("org_units")
    op.drop_index("uq_tenants_billing_account_id", table_name="tenants")
    op.drop_table("tenants")
