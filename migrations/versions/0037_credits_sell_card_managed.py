"""B4: sell price card lock, ledger sync columns, credit waivers & platform credentials.

Revision ID: 0037_credits_sell_card_managed
Revises: 0035_studio_uploads_limits_cap
Create Date: 2026-12-28

Note: revision 0036 is reserved for B5; during integration merge this revision's
``down_revision`` will be reparented onto B5's 0036 head and round-trip re-verified.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0037_credits_sell_card_managed"
down_revision = "0035_studio_uploads_limits_cap"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 1. Expand video_projects with immutable-at-create sell price card version.
    op.add_column(
        "video_projects",
        sa.Column("sell_price_card_version", sa.String(length=64), nullable=True),
    )

    # 2. Expand points_ledger_entries for sell vs cost pricing and external sync state.
    op.add_column(
        "points_ledger_entries",
        sa.Column(
            "pricing_kind",
            sa.String(length=16),
            nullable=False,
            server_default=sa.text("'cost'"),
        ),
    )
    op.add_column(
        "points_ledger_entries",
        sa.Column("sell_price_card_version", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "points_ledger_entries",
        sa.Column(
            "provisional",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
    )
    op.add_column(
        "points_ledger_entries",
        sa.Column("external_reservation_id", sa.String(length=128), nullable=True),
    )
    op.add_column(
        "points_ledger_entries",
        sa.Column(
            "external_sync_status",
            sa.String(length=24),
            nullable=False,
            server_default=sa.text("'local_only'"),
        ),
    )
    op.create_check_constraint(
        "ck_ple_pricing_kind",
        "points_ledger_entries",
        "pricing_kind IN ('cost', 'sell')",
    )
    op.create_check_constraint(
        "ck_ple_external_sync_status",
        "points_ledger_entries",
        "external_sync_status IN ('local_only', 'synced', 'pending_sync', 'unknown', 'sync_failed')",
    )
    op.create_index(
        "ix_ple_external_sync_status",
        "points_ledger_entries",
        ["external_sync_status"],
        postgresql_where=sa.text(
            "external_sync_status IN ('pending_sync', 'unknown', 'sync_failed')"
        ),
    )

    # 3. Append-only credit waiver / daily-cap freeze table (direct tenant table).
    op.create_table(
        "credit_waiver_entries",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "sequence",
            sa.BigInteger(),
            sa.Identity(always=True),
            nullable=False,
        ),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("billing_account_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("original_reservation_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("credits", sa.Integer(), nullable=False),
        sa.Column("price_card_version", sa.String(length=64), nullable=False),
        sa.Column(
            "waiver_status",
            sa.String(length=24),
            nullable=False,
            server_default=sa.text("'waived'"),
        ),
        sa.Column("waiver_reason_code", sa.String(length=64), nullable=False),
        sa.Column(
            "external_sync_status",
            sa.String(length=24),
            nullable=False,
            server_default=sa.text("'local_only'"),
        ),
        sa.Column(
            "metadata",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("sequence", name="uq_cwe_sequence"),
        sa.UniqueConstraint(
            "tenant_id",
            "original_reservation_id",
            name="uq_cwe_tenant_orig_reservation",
        ),
        sa.CheckConstraint("credits >= 0", name="ck_cwe_credits_non_negative"),
        sa.CheckConstraint(
            "waiver_status IN ('waived', 'frozen_daily_cap')",
            name="ck_cwe_waiver_status",
        ),
        sa.CheckConstraint(
            "external_sync_status IN ('local_only', 'synced', 'pending_sync', 'unknown', 'sync_failed')",
            name="ck_cwe_external_sync_status",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            ondelete="RESTRICT",
            name="fk_credit_waiver_entries_tenant_id",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["video_projects.id"],
            ondelete="RESTRICT",
            name="fk_credit_waiver_entries_project_id",
        ),
    )
    op.create_index(
        "ix_cwe_project_seq",
        "credit_waiver_entries",
        ["project_id", "sequence"],
        postgresql_where=sa.text("project_id IS NOT NULL"),
    )
    op.create_index(
        "ix_cwe_tenant_created",
        "credit_waiver_entries",
        ["tenant_id", "created_at"],
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION prevent_credit_waiver_mutation()
        RETURNS TRIGGER AS $$
        BEGIN
            RAISE EXCEPTION 'credit_waiver_entries is append-only; UPDATE and DELETE are forbidden';
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_cwe_append_only
        BEFORE UPDATE OR DELETE ON credit_waiver_entries
        FOR EACH ROW
        EXECUTE FUNCTION prevent_credit_waiver_mutation();
        """
    )

    # 4. Global governance table for platform-managed credentials (no tenant_id, no key_last4).
    op.create_table(
        "platform_managed_credentials",
        sa.Column("provider_key", sa.String(length=64), nullable=False),
        sa.Column("base_url", sa.String(length=512), nullable=False),
        sa.Column("model", sa.String(length=128), nullable=False),
        sa.Column("encrypted_api_key", sa.Text(), nullable=False),
        sa.Column(
            "enabled",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column(
            "revision",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("1"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.PrimaryKeyConstraint("provider_key"),
    )


def downgrade() -> None:
    op.drop_table("platform_managed_credentials")
    op.execute("DROP TRIGGER IF EXISTS trg_cwe_append_only ON credit_waiver_entries")
    op.execute("DROP FUNCTION IF EXISTS prevent_credit_waiver_mutation()")
    op.drop_index("ix_cwe_tenant_created", table_name="credit_waiver_entries")
    op.drop_index("ix_cwe_project_seq", table_name="credit_waiver_entries")
    op.drop_table("credit_waiver_entries")

    op.drop_index("ix_ple_external_sync_status", table_name="points_ledger_entries")
    op.drop_constraint("ck_ple_external_sync_status", "points_ledger_entries", type_="check")
    op.drop_constraint("ck_ple_pricing_kind", "points_ledger_entries", type_="check")
    op.drop_column("points_ledger_entries", "external_sync_status")
    op.drop_column("points_ledger_entries", "external_reservation_id")
    op.drop_column("points_ledger_entries", "provisional")
    op.drop_column("points_ledger_entries", "sell_price_card_version")
    op.drop_column("points_ledger_entries", "pricing_kind")

    op.drop_column("video_projects", "sell_price_card_version")
