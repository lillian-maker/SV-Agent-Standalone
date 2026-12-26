"""Expand 6-dim scope, canonical versioning, terminal failed runs, promotion unlock, and signoffs.

Revision ID: 0028_scope_canonical_signoff
Revises: 0027_motion_reference_presets
Create Date: 2026-12-26
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0028_scope_canonical_signoff"
down_revision: str | None = "0027_motion_reference_presets"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_STRICT_CHANNELS_SQL = (
    "'amazon', 'shopify', 'tiktok_shop', 'meta_ads', 'tiktok_ads', "
    "'google_ads', 'youtube', 'instagram', 'reddit'"
)

_CANONICAL_VERSION_TABLES: tuple[tuple[str, str], ...] = (
    ("sv_task_revisions", "ck_sv_task_revisions_canonical_version"),
    ("sv_command_receipts", "ck_sv_command_receipts_canonical_version"),
    ("sv_task_events", "ck_sv_task_events_canonical_version"),
    ("sv_run_plans", "ck_sv_run_plans_canonical_version"),
    ("sv_artifacts", "ck_sv_artifacts_canonical_version"),
    ("sv_runtime_lineage_links", "ck_sv_runtime_lineage_canonical_version"),
    ("sv_tool_run_events", "ck_sv_tool_run_events_canonical_version"),
    ("sv_decision_events", "ck_sv_decision_events_canonical_version"),
    ("script_versions", "ck_script_versions_canonical_version"),
    ("storyboard_versions", "ck_storyboard_versions_canonical_version"),
)

_NEW_TASK_HEAD_GUARD = """
CREATE OR REPLACE FUNCTION rem_guard_sv_task_head() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'sv task heads cannot be deleted';
    END IF;
    IF NEW.id IS DISTINCT FROM OLD.id
       OR NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
       OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
        RAISE EXCEPTION 'sv task identity is immutable';
    END IF;
    IF NEW.updated_at < OLD.updated_at THEN
        RAISE EXCEPTION 'sv task updated_at cannot move backwards';
    END IF;
    IF NEW.current_revision = OLD.current_revision
       AND NEW.summary IS NOT DISTINCT FROM OLD.summary
       AND NEW.active_run_id IS DISTINCT FROM OLD.active_run_id THEN
        RETURN NEW;
    END IF;
    IF NEW.current_revision <> OLD.current_revision + 1 THEN
        RAISE EXCEPTION 'sv task revision must advance by one';
    END IF;
    RETURN NEW;
END;
$$;
"""

_PREVIOUS_TASK_HEAD_GUARD = """
CREATE OR REPLACE FUNCTION rem_guard_sv_task_head() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'sv task heads cannot be deleted';
    END IF;
    IF NEW.id IS DISTINCT FROM OLD.id
       OR NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
       OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
        RAISE EXCEPTION 'sv task identity is immutable';
    END IF;
    IF NEW.current_revision <> OLD.current_revision + 1 THEN
        RAISE EXCEPTION 'sv task revision must advance by one';
    END IF;
    IF NEW.updated_at < OLD.updated_at THEN
        RAISE EXCEPTION 'sv task updated_at cannot move backwards';
    END IF;
    RETURN NEW;
END;
$$;
"""

_NEW_RUN_HEAD_GUARD = """
CREATE OR REPLACE FUNCTION rem_guard_sv_run_head() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'sv run heads cannot be deleted';
    END IF;
    IF OLD.state = 'failed' THEN
        RAISE EXCEPTION 'failed sv runs are terminal';
    END IF;
    IF NEW.id IS DISTINCT FROM OLD.id
       OR NEW.task_id IS DISTINCT FROM OLD.task_id
       OR NEW.task_revision IS DISTINCT FROM OLD.task_revision
       OR NEW.supersedes_run_id IS DISTINCT FROM OLD.supersedes_run_id
       OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
        RAISE EXCEPTION 'sv run intent is immutable';
    END IF;
    IF NEW.revision <> OLD.revision + 1 THEN
        RAISE EXCEPTION 'sv run revision must advance by one';
    END IF;
    IF NEW.updated_at < OLD.updated_at THEN
        RAISE EXCEPTION 'sv run updated_at cannot move backwards';
    END IF;
    RETURN NEW;
END;
$$;
"""

_PREVIOUS_RUN_HEAD_GUARD = """
CREATE OR REPLACE FUNCTION rem_guard_sv_run_head() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'sv run heads cannot be deleted';
    END IF;
    IF NEW.id IS DISTINCT FROM OLD.id
       OR NEW.task_id IS DISTINCT FROM OLD.task_id
       OR NEW.task_revision IS DISTINCT FROM OLD.task_revision
       OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
        RAISE EXCEPTION 'sv run intent is immutable';
    END IF;
    IF NEW.revision <> OLD.revision + 1 THEN
        RAISE EXCEPTION 'sv run revision must advance by one';
    END IF;
    IF NEW.updated_at < OLD.updated_at THEN
        RAISE EXCEPTION 'sv run updated_at cannot move backwards';
    END IF;
    RETURN NEW;
END;
$$;
"""

_NEW_PROMOTION_VALUE_FUNCTION = """
CREATE OR REPLACE FUNCTION rem_promotion_value_is_valid(value jsonb) RETURNS boolean
LANGUAGE plpgsql IMMUTABLE AS $$
DECLARE
    kind text;
    market text;
    channel text;
    currency text;
    tz text;
    percent numeric;
    amount numeric;
    starts_at timestamptz;
    ends_at timestamptz;
BEGIN
    IF jsonb_typeof(value) <> 'object'
       OR value->>'schema_version' <> 'promotion-v1' THEN
        RETURN false;
    END IF;
    market := value->>'market';
    channel := value->>'channel';
    tz := value->>'timezone';
    IF market IS NULL
       OR market !~ '^[A-Z]{2}$'
       OR market IN ('UK', 'EU', 'GLOBAL')
       OR channel IS NULL
       OR channel NOT IN (
           'amazon', 'shopify', 'tiktok_shop', 'meta_ads', 'tiktok_ads',
           'google_ads', 'youtube', 'instagram', 'reddit'
       )
       OR tz IS NULL
       OR tz !~ '^[A-Za-z0-9_/+.-]{1,64}$' THEN
        RETURN false;
    END IF;
    IF EXISTS (
        SELECT 1
        FROM jsonb_object_keys(value) AS key
        WHERE key NOT IN (
            'schema_version', 'kind', 'percent', 'amount', 'currency',
            'market', 'channel', 'timezone', 'effective_from', 'effective_to'
        )
    )
       OR value->>'effective_from' !~ '(Z|[+-][0-9]{2}:[0-9]{2})$'
       OR value->>'effective_to' !~ '(Z|[+-][0-9]{2}:[0-9]{2})$' THEN
        RETURN false;
    END IF;
    kind := value->>'kind';
    starts_at := (value->>'effective_from')::timestamptz;
    ends_at := (value->>'effective_to')::timestamptz;
    IF starts_at >= ends_at THEN
        RETURN false;
    END IF;
    IF kind = 'percent_off' THEN
        percent := (value->>'percent')::numeric;
        RETURN percent IS NOT NULL AND percent > 0 AND percent <= 100
            AND NOT (value ? 'amount') AND NOT (value ? 'currency');
    ELSIF kind = 'amount_off' THEN
        amount := (value->>'amount')::numeric;
        currency := value->>'currency';
        IF amount IS NULL OR amount <= 0
           OR currency IS NULL OR currency !~ '^[A-Z]{3}$'
           OR (value ? 'percent') THEN
            RETURN false;
        END IF;
        IF currency IN (
            'BIF', 'CLP', 'DJF', 'GNF', 'ISK', 'JPY', 'KMF', 'KRW', 'PYG',
            'RWF', 'UGX', 'VND', 'VUV', 'XAF', 'XOF', 'XPF'
        ) AND amount <> trunc(amount) THEN
            RETURN false;
        END IF;
        RETURN true;
    END IF;
    RETURN false;
EXCEPTION WHEN others THEN
    RETURN false;
END;
$$;
"""

_PREVIOUS_PROMOTION_VALUE_FUNCTION = """
CREATE OR REPLACE FUNCTION rem_promotion_value_is_valid(value jsonb) RETURNS boolean
LANGUAGE plpgsql IMMUTABLE AS $$
DECLARE
    kind text;
    percent numeric;
    amount numeric;
    starts_at timestamptz;
    ends_at timestamptz;
BEGIN
    IF jsonb_typeof(value) <> 'object'
       OR value->>'schema_version' <> 'promotion-v1'
       OR value->>'market' <> 'US'
       OR value->>'channel' <> 'tiktok_shop'
       OR value->>'timezone' <> 'America/Los_Angeles' THEN
        RETURN false;
    END IF;
    IF EXISTS (
        SELECT 1
        FROM jsonb_object_keys(value) AS key
        WHERE key NOT IN (
            'schema_version', 'kind', 'percent', 'amount', 'currency',
            'market', 'channel', 'timezone', 'effective_from', 'effective_to'
        )
    )
       OR value->>'effective_from' !~ '(Z|[+-][0-9]{2}:[0-9]{2})$'
       OR value->>'effective_to' !~ '(Z|[+-][0-9]{2}:[0-9]{2})$' THEN
        RETURN false;
    END IF;
    kind := value->>'kind';
    starts_at := (value->>'effective_from')::timestamptz;
    ends_at := (value->>'effective_to')::timestamptz;
    IF starts_at >= ends_at THEN
        RETURN false;
    END IF;
    IF kind = 'percent_off' THEN
        percent := (value->>'percent')::numeric;
        RETURN percent IS NOT NULL AND percent > 0 AND percent <= 100
            AND NOT (value ? 'amount') AND NOT (value ? 'currency');
    ELSIF kind = 'amount_off' THEN
        amount := (value->>'amount')::numeric;
        RETURN amount IS NOT NULL AND amount > 0 AND value->>'currency' = 'USD'
            AND NOT (value ? 'percent');
    END IF;
    RETURN false;
EXCEPTION WHEN others THEN
    RETURN false;
END;
$$;
"""


def upgrade() -> None:
    # 1. Immutable three-way separation-of-duties governance signoff ledger.
    op.create_table(
        "governance_signoff_records",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("review_number", sa.String(length=64), nullable=False),
        sa.Column("candidate_slug", sa.String(length=128), nullable=False),
        sa.Column("asset_kind", sa.String(length=32), nullable=False),
        sa.Column("engine_interface_version", sa.String(length=64), nullable=False),
        sa.Column("target_kind", sa.String(length=32), nullable=True),
        sa.Column("target_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("submitted_by", sa.String(length=128), nullable=False),
        sa.Column("verified_by", sa.String(length=128), nullable=False),
        sa.Column("decided_by", sa.String(length=128), nullable=False),
        sa.Column("gates", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("verdict", sa.String(length=24), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column(
            "canonical_version",
            sa.String(length=24),
            nullable=False,
            server_default=sa.text("'strict_v2'"),
        ),
        sa.Column("record_digest", sa.String(length=64), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_governance_signoff_tenant_id",
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint(
            "tenant_id",
            "review_number",
            name="uq_governance_signoff_tenant_review_number",
        ),
        sa.CheckConstraint(
            "review_number ~ '^ORV-[0-9]{8}-[A-Z0-9-]+$'",
            name="ck_gsr_review_number",
        ),
        sa.CheckConstraint(
            "candidate_slug ~ '^[a-z0-9-]+$'",
            name="ck_gsr_candidate_slug",
        ),
        sa.CheckConstraint(
            "asset_kind IN ('workflow', 'workbench', 'skill', 'knowledge_base', "
            "'extension_package', 'tool_service')",
            name="ck_gsr_asset_kind",
        ),
        sa.CheckConstraint(
            "octet_length(btrim(engine_interface_version)) >= 3",
            name="ck_gsr_engine_interface_version",
        ),
        sa.CheckConstraint(
            "octet_length(btrim(submitted_by)) >= 2 "
            "AND octet_length(btrim(verified_by)) >= 2 "
            "AND octet_length(btrim(decided_by)) >= 2",
            name="ck_gsr_actor_lengths",
        ),
        sa.CheckConstraint(
            "submitted_by <> verified_by "
            "AND submitted_by <> decided_by "
            "AND verified_by <> decided_by",
            name="ck_gsr_three_way_separation",
        ),
        sa.CheckConstraint(
            "verdict IN ('publish', 'reject', 'needs_rework')",
            name="ck_gsr_verdict",
        ),
        sa.CheckConstraint(
            "target_kind IS NULL OR target_kind IN ('video_project', 'sv_task', 'supply_candidate')",
            name="ck_gsr_target_kind",
        ),
        sa.CheckConstraint(
            "(target_kind IS NULL) = (target_id IS NULL)",
            name="ck_gsr_target_pair",
        ),
        sa.CheckConstraint(
            "canonical_version IN ('legacy_strip_v1', 'strict_v2')",
            name="ck_gsr_canonical_version",
        ),
        sa.CheckConstraint(
            "record_digest ~ '^[0-9a-f]{64}$'",
            name="ck_gsr_record_digest",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(gates) = 'object'",
            name="ck_gsr_gates_object",
        ),
    )
    op.create_index(
        "ix_governance_signoff_tenant_created",
        "governance_signoff_records",
        ["tenant_id", "created_at"],
    )
    op.execute(
        """
        CREATE TRIGGER trg_governance_signoff_records_immutable
        BEFORE UPDATE OR DELETE ON governance_signoff_records
        FOR EACH ROW EXECUTE FUNCTION rem_reject_immutable_row()
        """
    )

    # 2. Append-only audit table for standalone scope backfill runs (no backfill inside migration).
    op.create_table(
        "scope_backfill_audit_runs",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "executed_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("mode", sa.String(length=16), nullable=False),
        sa.Column("processed_count", sa.Integer(), nullable=False),
        sa.Column("mapped_count", sa.Integer(), nullable=False),
        sa.Column("needs_manual_count", sa.Integer(), nullable=False),
        sa.Column("skipped_count", sa.Integer(), nullable=False),
        sa.Column("summary", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.CheckConstraint("mode IN ('execute')", name="ck_sbar_mode"),
        sa.CheckConstraint("processed_count >= 0", name="ck_sbar_processed_count"),
        sa.CheckConstraint("mapped_count >= 0", name="ck_sbar_mapped_count"),
        sa.CheckConstraint("needs_manual_count >= 0", name="ck_sbar_needs_manual_count"),
        sa.CheckConstraint("skipped_count >= 0", name="ck_sbar_skipped_count"),
    )
    op.create_index(
        "ix_scope_backfill_audit_runs_executed_at",
        "scope_backfill_audit_runs",
        ["executed_at"],
    )
    op.execute(
        """
        CREATE TRIGGER trg_scope_backfill_audit_runs_immutable
        BEFORE UPDATE OR DELETE ON scope_backfill_audit_runs
        FOR EACH ROW EXECUTE FUNCTION rem_reject_immutable_row()
        """
    )

    # 3. Canonical JSON version columns across all 10 digest-bearing tables (O(1) metadata DDL).
    for table_name, check_name in _CANONICAL_VERSION_TABLES:
        op.add_column(
            table_name,
            sa.Column(
                "canonical_version",
                sa.String(length=24),
                nullable=False,
                server_default=sa.text("'legacy_strip_v1'"),
            ),
        )
        op.create_check_constraint(
            check_name,
            table_name,
            "canonical_version IN ('legacy_strip_v1', 'strict_v2')",
        )

    # 4. Expand sv_task_revisions for 6-dim StoreExecutionScope & tighten strict_v2 writes.
    op.add_column(
        "sv_task_revisions",
        sa.Column(
            "operating_scope",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
    )
    op.add_column(
        "sv_task_revisions",
        sa.Column("operating_scope_sha256", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "sv_task_revisions",
        sa.Column(
            "scope_migration_status",
            sa.String(length=24),
            nullable=False,
            server_default=sa.text("'needs_manual_scope'"),
        ),
    )
    op.drop_constraint("ck_sv_task_revisions_platform", "sv_task_revisions", type_="check")
    op.drop_constraint("ck_sv_task_revisions_market", "sv_task_revisions", type_="check")
    op.drop_constraint(
        "ck_sv_task_revisions_performance_window", "sv_task_revisions", type_="check"
    )
    op.create_check_constraint(
        "ck_sv_task_revisions_platform",
        "sv_task_revisions",
        "(canonical_version = 'legacy_strip_v1' AND platform IN ('tiktok', 'instagram', 'youtube', 'other')) "
        f"OR (canonical_version = 'strict_v2' AND platform IN ({_STRICT_CHANNELS_SQL}))",
    )
    op.create_check_constraint(
        "ck_sv_task_revisions_market",
        "sv_task_revisions",
        "(canonical_version = 'legacy_strip_v1' AND market ~ '^[A-Z]{2}$') "
        "OR (canonical_version = 'strict_v2' AND market ~ '^[A-Z]{2}$' "
        "AND market NOT IN ('UK', 'EU', 'GLOBAL'))",
    )
    op.create_check_constraint(
        "ck_sv_task_revisions_performance_window",
        "sv_task_revisions",
        "performance_end >= performance_start AND "
        "(canonical_version = 'legacy_strip_v1' OR (performance_end - performance_start) <= 732)",
    )
    op.create_check_constraint(
        "ck_sv_task_revisions_scope_status",
        "sv_task_revisions",
        "scope_migration_status IN ('native', 'backfilled_legacy', 'needs_manual_scope')",
    )
    op.create_check_constraint(
        "ck_sv_task_revisions_scope_sha_pair",
        "sv_task_revisions",
        "(operating_scope IS NULL AND operating_scope_sha256 IS NULL) "
        "OR (operating_scope IS NOT NULL AND operating_scope_sha256 ~ '^[0-9a-f]{64}$')",
    )
    op.create_check_constraint(
        "ck_sv_task_revisions_scope_strict",
        "sv_task_revisions",
        "canonical_version = 'legacy_strip_v1' "
        "OR (operating_scope IS NOT NULL AND operating_scope_sha256 IS NOT NULL "
        "AND scope_migration_status = 'native')",
    )

    # 5. sv_runs: supersedes_run_id (at most one retry per failed Run) + terminal failed guard.
    op.add_column(
        "sv_runs",
        sa.Column("supersedes_run_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_foreign_key(
        "fk_sv_runs_supersedes_run_id",
        "sv_runs",
        "sv_runs",
        ["supersedes_run_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_check_constraint(
        "ck_sv_runs_not_self_supersede",
        "sv_runs",
        "supersedes_run_id IS NULL OR supersedes_run_id <> id",
    )
    op.create_index(
        "uq_sv_runs_supersedes_run_id",
        "sv_runs",
        ["supersedes_run_id"],
        unique=True,
        postgresql_where=sa.text("supersedes_run_id IS NOT NULL"),
    )
    op.execute(_NEW_TASK_HEAD_GUARD)
    op.execute(_NEW_RUN_HEAD_GUARD)

    # 6. video_projects: record creator user_id for separation-of-duties review enforcement.
    op.add_column(
        "video_projects",
        sa.Column("created_by_user_id", sa.String(length=128), nullable=True),
    )

    # 7. Unlock PromotionValue validator in place (preserves ck_product_facts_promotion_value).
    op.execute(_NEW_PROMOTION_VALUE_FUNCTION)


def downgrade() -> None:
    op.execute(_PREVIOUS_PROMOTION_VALUE_FUNCTION)
    op.drop_column("video_projects", "created_by_user_id")

    op.execute(_PREVIOUS_RUN_HEAD_GUARD)
    op.execute(_PREVIOUS_TASK_HEAD_GUARD)
    op.drop_index("uq_sv_runs_supersedes_run_id", table_name="sv_runs")
    op.drop_constraint("ck_sv_runs_not_self_supersede", "sv_runs", type_="check")
    op.drop_constraint("fk_sv_runs_supersedes_run_id", "sv_runs", type_="foreignkey")
    op.drop_column("sv_runs", "supersedes_run_id")

    op.drop_constraint("ck_sv_task_revisions_scope_strict", "sv_task_revisions", type_="check")
    op.drop_constraint("ck_sv_task_revisions_scope_sha_pair", "sv_task_revisions", type_="check")
    op.drop_constraint("ck_sv_task_revisions_scope_status", "sv_task_revisions", type_="check")
    op.drop_constraint(
        "ck_sv_task_revisions_performance_window", "sv_task_revisions", type_="check"
    )
    op.drop_constraint("ck_sv_task_revisions_market", "sv_task_revisions", type_="check")
    op.drop_constraint("ck_sv_task_revisions_platform", "sv_task_revisions", type_="check")
    op.create_check_constraint(
        "ck_sv_task_revisions_platform",
        "sv_task_revisions",
        "platform IN ('tiktok', 'instagram', 'youtube', 'other')",
    )
    op.create_check_constraint(
        "ck_sv_task_revisions_market",
        "sv_task_revisions",
        "market ~ '^[A-Z]{2}$'",
    )
    op.create_check_constraint(
        "ck_sv_task_revisions_performance_window",
        "sv_task_revisions",
        "performance_end >= performance_start",
    )
    op.drop_column("sv_task_revisions", "scope_migration_status")
    op.drop_column("sv_task_revisions", "operating_scope_sha256")
    op.drop_column("sv_task_revisions", "operating_scope")

    for table_name, check_name in reversed(_CANONICAL_VERSION_TABLES):
        op.drop_constraint(check_name, table_name, type_="check")
        op.drop_column(table_name, "canonical_version")

    op.execute(
        "DROP TRIGGER trg_scope_backfill_audit_runs_immutable ON scope_backfill_audit_runs"
    )
    op.drop_index(
        "ix_scope_backfill_audit_runs_executed_at", table_name="scope_backfill_audit_runs"
    )
    op.drop_table("scope_backfill_audit_runs")

    op.execute(
        "DROP TRIGGER trg_governance_signoff_records_immutable ON governance_signoff_records"
    )
    op.drop_index(
        "ix_governance_signoff_tenant_created", table_name="governance_signoff_records"
    )
    op.drop_table("governance_signoff_records")
