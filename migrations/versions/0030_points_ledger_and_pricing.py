"""Add tenant_points_accounts, append-only points_ledger_entries, and extend text/confirm_charged.

Revision ID: 0030_points_ledger_and_pricing
Revises: 0029_tighten_sv_task_head_guard
Create Date: 2026-12-26
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0030_points_ledger_and_pricing"
down_revision: str | None = "0029_tighten_sv_task_head_guard"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "tenant_points_accounts",
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("billing_account_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("synthetic_credit_limit", sa.Integer(), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "synthetic_credit_limit IS NULL OR synthetic_credit_limit >= 0",
            name="ck_tpa_synthetic_credit_limit",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_tenant_points_accounts_tenant_id",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("tenant_id"),
    )

    op.create_table(
        "points_ledger_entries",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "sequence",
            sa.BigInteger(),
            sa.Identity(always=True),
            nullable=False,
        ),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("billing_account_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("reservation_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("entry_type", sa.String(length=16), nullable=False),
        sa.Column("scope_type", sa.String(length=32), nullable=False),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("job_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("step_key", sa.String(length=64), nullable=True),
        sa.Column("operation", sa.String(length=16), nullable=False),
        sa.Column("provider", sa.String(length=64), nullable=False),
        sa.Column("model", sa.String(length=128), nullable=False),
        sa.Column("price_card_version", sa.String(length=64), nullable=False),
        sa.Column("pricing_mode", sa.String(length=24), nullable=False),
        sa.Column(
            "live_charge_applied",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column("credits", sa.Integer(), nullable=False),
        sa.Column("estimated_cost_cny", sa.Numeric(precision=12, scale=6), nullable=False),
        sa.Column("cost_per_credit_cny", sa.Numeric(precision=12, scale=6), nullable=False),
        sa.Column(
            "units",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("outcome", sa.String(length=32), nullable=False),
        sa.Column("reason_code", sa.String(length=64), nullable=True),
        sa.Column("attempt_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("reconciliation_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "reporting_mode",
            sa.String(length=24),
            server_default=sa.text("'local_only'"),
            nullable=False,
        ),
        sa.Column(
            "metadata",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "entry_type IN ('reserve', 'settle', 'release')",
            name="ck_ple_entry_type",
        ),
        sa.CheckConstraint(
            "scope_type IN ('video_project', 'script_generation', 'standalone')",
            name="ck_ple_scope_type",
        ),
        sa.CheckConstraint(
            "operation IN ('text', 'image', 'video', 'tts')",
            name="ck_ple_operation",
        ),
        sa.CheckConstraint(
            "pricing_mode IN ('synthetic', 'live')",
            name="ck_ple_pricing_mode",
        ),
        sa.CheckConstraint("credits >= 0", name="ck_ple_credits_non_negative"),
        sa.CheckConstraint(
            "estimated_cost_cny >= 0",
            name="ck_ple_estimated_cost_non_negative",
        ),
        sa.CheckConstraint(
            "cost_per_credit_cny >= 0",
            name="ck_ple_cost_per_credit_non_negative",
        ),
        sa.CheckConstraint(
            "(scope_type = 'video_project' AND project_id IS NOT NULL) "
            "OR (scope_type = 'script_generation' AND job_id IS NOT NULL) "
            "OR (scope_type = 'standalone')",
            name="ck_ple_scope_ref",
        ),
        sa.CheckConstraint(
            "(pricing_mode = 'synthetic' AND live_charge_applied = false) "
            "OR (pricing_mode = 'live')",
            name="ck_ple_synthetic_no_live_charge",
        ),
        sa.CheckConstraint(
            "octet_length(btrim(idempotency_key)) BETWEEN 1 AND 128",
            name="ck_ple_idempotency_key_size",
        ),
        sa.CheckConstraint(
            "octet_length(btrim(price_card_version)) BETWEEN 1 AND 64",
            name="ck_ple_price_card_version_size",
        ),
        sa.CheckConstraint(
            "octet_length(btrim(reporting_mode)) BETWEEN 1 AND 24",
            name="ck_ple_reporting_mode_size",
        ),
        sa.ForeignKeyConstraint(
            ["attempt_id"],
            ["video_project_submit_attempts.id"],
            name="fk_points_ledger_entries_attempt_id",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["job_id"],
            ["jobs.id"],
            name="fk_points_ledger_entries_job_id",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["video_projects.id"],
            name="fk_points_ledger_entries_project_id",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["reconciliation_id"],
            ["video_project_reconciliations.id"],
            name="fk_points_ledger_entries_reconciliation_id",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_points_ledger_entries_tenant_id",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("sequence", name="uq_ple_sequence"),
    )
    op.create_index(
        "uq_ple_reserve_once",
        "points_ledger_entries",
        ["tenant_id", "reservation_id"],
        unique=True,
        postgresql_where=sa.text("entry_type = 'reserve'"),
    )
    op.create_index(
        "uq_ple_terminal_once",
        "points_ledger_entries",
        ["tenant_id", "reservation_id"],
        unique=True,
        postgresql_where=sa.text("entry_type IN ('settle', 'release')"),
    )
    op.create_index(
        "uq_ple_idempotency_entry",
        "points_ledger_entries",
        ["tenant_id", "idempotency_key", "entry_type"],
        unique=True,
    )
    op.create_index(
        "ix_ple_tenant_created",
        "points_ledger_entries",
        ["tenant_id", "created_at"],
    )
    op.create_index(
        "ix_ple_project_seq",
        "points_ledger_entries",
        ["project_id", "sequence"],
        postgresql_where=sa.text("project_id IS NOT NULL"),
    )
    op.create_index(
        "ix_ple_job_seq",
        "points_ledger_entries",
        ["job_id", "sequence"],
        postgresql_where=sa.text("job_id IS NOT NULL"),
    )
    op.create_index(
        "ix_ple_tenant_billing_created",
        "points_ledger_entries",
        ["tenant_id", "billing_account_id", "created_at"],
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION rem_reject_points_ledger_mutation()
        RETURNS TRIGGER AS $$
        BEGIN
            RAISE EXCEPTION 'points_ledger_entries is append-only; % is forbidden', TG_OP;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_points_ledger_entries_append_only
        BEFORE UPDATE OR DELETE ON points_ledger_entries
        FOR EACH ROW EXECUTE FUNCTION rem_reject_points_ledger_mutation();
        """
    )

    # Expand M1-3 submit attempts constraints for text LLM and reconciled_charged.
    op.drop_constraint("ck_vpsa_operation", "video_project_submit_attempts", type_="check")
    op.create_check_constraint(
        "ck_vpsa_operation",
        "video_project_submit_attempts",
        "operation IN ('video', 'image', 'tts', 'text')",
    )
    op.drop_constraint("ck_vpsa_status", "video_project_submit_attempts", type_="check")
    op.create_check_constraint(
        "ck_vpsa_status",
        "video_project_submit_attempts",
        "status IN ('attempting', 'accepted', 'rejected_not_charged', "
        "'unreconciled', 'reconciled_attached', 'reconciled_not_charged', "
        "'reconciled_charged')",
    )
    op.create_index(
        "uq_vpsa_active_text",
        "video_project_submit_attempts",
        ["project_id", "step_key", "input_digest"],
        unique=True,
        postgresql_where=sa.text(
            "operation = 'text' AND status IN ('attempting', 'unreconciled')"
        ),
    )

    # Expand M1-3 reconciliations constraints for text and confirm_charged (Q4=A).
    op.drop_constraint("ck_vpr_operation", "video_project_reconciliations", type_="check")
    op.create_check_constraint(
        "ck_vpr_operation",
        "video_project_reconciliations",
        "operation IN ('video', 'image', 'tts', 'text')",
    )
    op.drop_constraint("ck_vpr_resolution", "video_project_reconciliations", type_="check")
    op.create_check_constraint(
        "ck_vpr_resolution",
        "video_project_reconciliations",
        "resolution IN ('attach_task_id', 'confirm_not_charged', 'confirm_charged')",
    )
    op.drop_constraint("ck_vpr_attach_task_id", "video_project_reconciliations", type_="check")
    op.create_check_constraint(
        "ck_vpr_attach_task_id",
        "video_project_reconciliations",
        "(resolution = 'attach_task_id' "
        " AND operation IN ('video', 'image') "
        " AND external_task_id IS NOT NULL "
        " AND octet_length(external_task_id) BETWEEN 1 AND 128) "
        "OR (resolution IN ('confirm_not_charged', 'confirm_charged') "
        " AND external_task_id IS NULL)",
    )


def downgrade() -> None:
    op.drop_constraint("ck_vpr_attach_task_id", "video_project_reconciliations", type_="check")
    op.create_check_constraint(
        "ck_vpr_attach_task_id",
        "video_project_reconciliations",
        "(resolution = 'attach_task_id' "
        " AND operation IN ('video', 'image') "
        " AND external_task_id IS NOT NULL "
        " AND octet_length(external_task_id) BETWEEN 1 AND 128) "
        "OR (resolution = 'confirm_not_charged' AND external_task_id IS NULL)",
    )
    op.drop_constraint("ck_vpr_resolution", "video_project_reconciliations", type_="check")
    op.create_check_constraint(
        "ck_vpr_resolution",
        "video_project_reconciliations",
        "resolution IN ('attach_task_id', 'confirm_not_charged')",
    )
    op.drop_constraint("ck_vpr_operation", "video_project_reconciliations", type_="check")
    op.create_check_constraint(
        "ck_vpr_operation",
        "video_project_reconciliations",
        "operation IN ('video', 'image', 'tts')",
    )

    op.drop_index("uq_vpsa_active_text", table_name="video_project_submit_attempts")
    op.drop_constraint("ck_vpsa_status", "video_project_submit_attempts", type_="check")
    op.create_check_constraint(
        "ck_vpsa_status",
        "video_project_submit_attempts",
        "status IN ('attempting', 'accepted', 'rejected_not_charged', "
        "'unreconciled', 'reconciled_attached', 'reconciled_not_charged')",
    )
    op.drop_constraint("ck_vpsa_operation", "video_project_submit_attempts", type_="check")
    op.create_check_constraint(
        "ck_vpsa_operation",
        "video_project_submit_attempts",
        "operation IN ('video', 'image', 'tts')",
    )

    op.execute(
        "DROP TRIGGER IF EXISTS trg_points_ledger_entries_append_only ON points_ledger_entries;"
    )
    op.execute("DROP FUNCTION IF EXISTS rem_reject_points_ledger_mutation();")

    op.drop_index("ix_ple_tenant_billing_created", table_name="points_ledger_entries")
    op.drop_index("ix_ple_job_seq", table_name="points_ledger_entries")
    op.drop_index("ix_ple_project_seq", table_name="points_ledger_entries")
    op.drop_index("ix_ple_tenant_created", table_name="points_ledger_entries")
    op.drop_index("uq_ple_idempotency_entry", table_name="points_ledger_entries")
    op.drop_index("uq_ple_terminal_once", table_name="points_ledger_entries")
    op.drop_index("uq_ple_reserve_once", table_name="points_ledger_entries")
    op.drop_table("points_ledger_entries")
    op.drop_table("tenant_points_accounts")
