"""Add batches, shared artifacts, batch SSE events, append-only tenant quotas, and aspect derivation (B8 / AD-11)."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0040_batch_aspect_quotas"
down_revision: str | Sequence[str] | None = "0039_viral_replication_runtime"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_BATCH_STATUSES = (
    "'pending', 'running', 'paused_insufficient_credits', "
    "'completed', 'partial_completed', 'failed', 'cancelling', 'cancelled'"
)


def upgrade() -> None:
    # 1. video_batches
    op.create_table(
        "video_batches",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("product_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("fact_snapshot_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default=sa.text("'pending'")),
        sa.Column("pause_reason", sa.String(length=64), nullable=True),
        sa.Column("target_duration_seconds", sa.Integer(), nullable=False),
        sa.Column("quality_tier", sa.String(length=16), nullable=False, server_default=sa.text("'standard'")),
        sa.Column("voice_id", sa.String(length=128), nullable=True),
        sa.Column("variant_count", sa.Integer(), nullable=False),
        sa.Column("estimated_credits", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column(
            "gross_credits_without_sharing",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column("sell_price_card_version", sa.String(length=64), nullable=False),
        sa.Column(
            "latest_stream_event_seq",
            sa.BigInteger(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column("created_by_user_id", sa.String(length=128), nullable=True),
        sa.Column("idempotency_key", sa.String(length=255), nullable=True),
        sa.Column(
            "batch_spec",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("cancel_requested_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], name="fk_vb_tenant_id", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["product_id"], ["product_sources.id"], name="fk_vb_product_id", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["fact_snapshot_id"],
            ["product_snapshots.id"],
            name="fk_vb_fact_snapshot_id",
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint(f"status IN ({_BATCH_STATUSES})", name="ck_vb_status"),
        sa.CheckConstraint("target_duration_seconds IN (15, 30)", name="ck_vb_target_duration"),
        sa.CheckConstraint("variant_count >= 1", name="ck_vb_variant_count"),
        sa.CheckConstraint(
            "estimated_credits >= 0 AND gross_credits_without_sharing >= 0",
            name="ck_vb_credits_non_negative",
        ),
        sa.CheckConstraint("latest_stream_event_seq >= 0", name="ck_vb_stream_event_seq"),
    )
    op.create_index(
        "ix_vb_tenant_updated_id",
        "video_batches",
        ["tenant_id", sa.text("updated_at DESC"), sa.text("id DESC")],
    )

    # 2. Extend video_projects (nullable expand columns)
    op.add_column("video_projects", sa.Column("batch_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.add_column("video_projects", sa.Column("parent_project_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.add_column("video_projects", sa.Column("derivation_kind", sa.String(length=32), nullable=True))
    op.add_column("video_projects", sa.Column("derivation_mode", sa.String(length=32), nullable=True))
    op.add_column("video_projects", sa.Column("crop_anchor", sa.String(length=16), nullable=True))
    op.add_column("video_projects", sa.Column("variant_label", sa.String(length=128), nullable=True))
    op.add_column(
        "video_projects",
        sa.Column(
            "variant_spec",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
    )
    op.create_foreign_key(
        "fk_video_projects_batch_id",
        "video_projects",
        "video_batches",
        ["batch_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_foreign_key(
        "fk_video_projects_parent_id",
        "video_projects",
        "video_projects",
        ["parent_project_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_index(
        "ix_video_projects_batch_id",
        "video_projects",
        ["batch_id"],
        postgresql_where=sa.text("batch_id IS NOT NULL"),
    )
    op.create_index(
        "ix_video_projects_parent_project_id",
        "video_projects",
        ["parent_project_id"],
        postgresql_where=sa.text("parent_project_id IS NOT NULL"),
    )

    # 3. batch_shared_artifacts
    op.create_table(
        "batch_shared_artifacts",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("batch_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("artifact_kind", sa.String(length=24), nullable=False),
        sa.Column("input_digest", sa.String(length=64), nullable=False),
        sa.Column("owner_project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("owner_shot_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("owner_shot_version_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("status", sa.String(length=24), nullable=False, server_default=sa.text("'pending'")),
        sa.Column("storage_path", sa.Text(), nullable=True),
        sa.Column("sha256", sa.String(length=64), nullable=True),
        sa.Column("duration_seconds", sa.Float(), nullable=True),
        sa.Column("credits_charged", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("reservation_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("shared_across_count", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column(
            "consumer_project_ids",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], name="fk_bsa_tenant_id", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["batch_id"], ["video_batches.id"], name="fk_bsa_batch_id", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["owner_project_id"],
            ["video_projects.id"],
            name="fk_bsa_owner_project_id",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["owner_shot_id"],
            ["video_project_shots.id"],
            name="fk_bsa_owner_shot_id",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["owner_shot_version_id"],
            ["video_project_shot_versions.id"],
            name="fk_bsa_owner_shot_ver_id",
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("batch_id", "artifact_kind", "input_digest", name="uq_bsa_batch_kind_digest"),
        sa.CheckConstraint("artifact_kind IN ('tts', 'video_clip', 'keyframe')", name="ck_bsa_kind"),
        sa.CheckConstraint(
            "status IN ('pending', 'generating', 'succeeded', 'failed', 'cancelled', 'reconciling')",
            name="ck_bsa_status",
        ),
        sa.CheckConstraint("input_digest ~ '^[0-9a-f]{64}$'", name="ck_bsa_input_digest"),
        sa.CheckConstraint("credits_charged >= 0", name="ck_bsa_credits_charged"),
        sa.CheckConstraint("shared_across_count >= 1", name="ck_bsa_shared_count"),
    )
    op.create_index("ix_bsa_owner_project", "batch_shared_artifacts", ["owner_project_id"])
    op.create_index("ix_bsa_tenant_batch", "batch_shared_artifacts", ["tenant_id", "batch_id"])

    # 4. Extend video_project_shot_versions
    op.add_column(
        "video_project_shot_versions",
        sa.Column("shared_artifact_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.add_column(
        "video_project_shot_versions",
        sa.Column("is_shared_consumer", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )
    op.add_column(
        "video_project_shot_versions",
        sa.Column("crop_anchor", sa.String(length=16), nullable=True),
    )
    op.create_foreign_key(
        "fk_vpsv_shared_artifact_id",
        "video_project_shot_versions",
        "batch_shared_artifacts",
        ["shared_artifact_id"],
        ["id"],
        ondelete="RESTRICT",
    )

    # 5. Extend video_project_outbox_events for fair scheduling
    op.add_column(
        "video_project_outbox_events",
        sa.Column(
            "queue_name",
            sa.String(length=32),
            nullable=False,
            server_default=sa.text("'video_interactive'"),
        ),
    )
    op.add_column(
        "video_project_outbox_events",
        sa.Column("deferred_by_fairness_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "video_project_outbox_events",
        sa.Column("fairness_defer_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
    )

    # 6. video_batch_stream_events (append-only)
    op.create_table(
        "video_batch_stream_events",
        sa.Column("batch_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("sequence", sa.BigInteger(), nullable=False),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column(
            "payload",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["batch_id"], ["video_batches.id"], name="fk_vbse_batch_id", ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("batch_id", "sequence", name="pk_video_batch_stream_events"),
        sa.CheckConstraint("sequence >= 1", name="ck_vbse_sequence"),
        sa.CheckConstraint("octet_length(event_type) BETWEEN 1 AND 64", name="ck_vbse_event_type"),
    )

    # 7. Extend tenant_sse_connections (expand-first: add nullable batch_id, relax project_id, add XOR check)
    op.add_column(
        "tenant_sse_connections",
        sa.Column("batch_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_foreign_key(
        "fk_tsse_batch_id",
        "tenant_sse_connections",
        "video_batches",
        ["batch_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_index("ix_tsse_batch", "tenant_sse_connections", ["batch_id"])
    op.alter_column("tenant_sse_connections", "project_id", nullable=True)
    op.create_check_constraint(
        "ck_tsse_target_xor",
        "tenant_sse_connections",
        "(project_id IS NOT NULL) <> (batch_id IS NOT NULL)",
    )

    # 8. tenant_quota_policies (append-only) + tenant_quota_audit_events (append-only)
    op.create_table(
        "tenant_quota_policies",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("quota_timezone", sa.String(length=64), nullable=True),
        sa.Column("daily_credit_limit", sa.Integer(), nullable=True),
        sa.Column("monthly_credit_limit", sa.Integer(), nullable=True),
        sa.Column("single_run_credit_limit", sa.Integer(), nullable=True),
        sa.Column("batch_credit_limit", sa.Integer(), nullable=True),
        sa.Column("max_variants_per_batch", sa.Integer(), nullable=True),
        sa.Column("max_concurrent_projects", sa.Integer(), nullable=True),
        sa.Column("max_concurrent_shots", sa.Integer(), nullable=True),
        sa.Column("source", sa.String(length=32), nullable=False, server_default=sa.text("'tenant_override'")),
        sa.Column("updated_by", sa.String(length=128), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False, server_default=sa.text("''")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], name="fk_tqp_tenant_id", ondelete="RESTRICT"),
        sa.UniqueConstraint("tenant_id", "sequence", name="uq_tqp_tenant_sequence"),
        sa.CheckConstraint("sequence >= 1", name="ck_tqp_sequence_positive"),
        sa.CheckConstraint(
            "(daily_credit_limit IS NULL OR daily_credit_limit >= 0) "
            "AND (monthly_credit_limit IS NULL OR monthly_credit_limit >= 0) "
            "AND (single_run_credit_limit IS NULL OR single_run_credit_limit >= 0) "
            "AND (batch_credit_limit IS NULL OR batch_credit_limit >= 0) "
            "AND (max_variants_per_batch IS NULL OR max_variants_per_batch >= 1) "
            "AND (max_concurrent_projects IS NULL OR max_concurrent_projects >= 1) "
            "AND (max_concurrent_shots IS NULL OR max_concurrent_shots >= 1)",
            name="ck_tqp_limits_bounds",
        ),
    )
    op.create_index(
        "ix_tqp_tenant_seq_desc",
        "tenant_quota_policies",
        ["tenant_id", sa.text("sequence DESC")],
    )

    op.create_table(
        "tenant_quota_audit_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("policy_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("actor_id", sa.String(length=128), nullable=False),
        sa.Column("actor_channel", sa.String(length=32), nullable=False),
        sa.Column("action", sa.String(length=48), nullable=False),
        sa.Column("previous_policy", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("new_policy", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False, server_default=sa.text("''")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], name="fk_tqae_tenant_id", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["policy_id"],
            ["tenant_quota_policies.id"],
            name="fk_tqae_policy_id",
            ondelete="RESTRICT",
        ),
    )
    op.create_index(
        "ix_tqae_tenant_created",
        "tenant_quota_audit_events",
        ["tenant_id", sa.text("created_at DESC")],
    )

    # 9. Extend points_ledger_entries.operation check constraint to include 'aspect_reframe'
    op.drop_constraint("ck_ple_operation", "points_ledger_entries", type_="check")
    op.create_check_constraint(
        "ck_ple_operation",
        "points_ledger_entries",
        "operation IN ('text', 'image', 'video', 'tts', 'aspect_reframe')",
    )

    # 10. Append-only triggers
    op.execute(
        """
        CREATE OR REPLACE FUNCTION guard_b8_append_only()
        RETURNS TRIGGER AS $$
        BEGIN
            RAISE EXCEPTION '% is append-only; UPDATE and DELETE are forbidden', TG_TABLE_NAME;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_vbse_append_only
        BEFORE UPDATE OR DELETE ON video_batch_stream_events
        FOR EACH ROW EXECUTE FUNCTION guard_b8_append_only();
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_tqp_append_only
        BEFORE UPDATE OR DELETE ON tenant_quota_policies
        FOR EACH ROW EXECUTE FUNCTION guard_b8_append_only();
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_tqae_append_only
        BEFORE UPDATE OR DELETE ON tenant_quota_audit_events
        FOR EACH ROW EXECUTE FUNCTION guard_b8_append_only();
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_tqae_append_only ON tenant_quota_audit_events")
    op.execute("DROP TRIGGER IF EXISTS trg_tqp_append_only ON tenant_quota_policies")
    op.execute("DROP TRIGGER IF EXISTS trg_vbse_append_only ON video_batch_stream_events")
    op.execute("DROP FUNCTION IF EXISTS guard_b8_append_only()")

    # Item #16: refuse downgrade if immutable aspect_reframe ledger records exist (NEVER delete!).
    bind = op.get_bind()
    aspect_reframe_count = bind.execute(
        sa.text("SELECT COUNT(*) FROM points_ledger_entries WHERE operation = 'aspect_reframe'")
    ).scalar_one()
    if int(aspect_reframe_count or 0) > 0:
        raise RuntimeError(
            "Cannot downgrade 0040_batch_aspect_quotas: "
            f"{aspect_reframe_count} immutable points_ledger_entries rows have "
            "operation='aspect_reframe'. Refusing to delete financial ledger records."
        )
    op.drop_constraint("ck_ple_operation", "points_ledger_entries", type_="check")
    op.create_check_constraint(
        "ck_ple_operation",
        "points_ledger_entries",
        "operation IN ('text', 'image', 'video', 'tts')",
    )

    op.drop_index("ix_tqae_tenant_created", table_name="tenant_quota_audit_events")
    op.drop_table("tenant_quota_audit_events")
    op.drop_index("ix_tqp_tenant_seq_desc", table_name="tenant_quota_policies")
    op.drop_table("tenant_quota_policies")

    # Safely restore tenant_sse_connections (drop batch-only rows before making project_id NOT NULL)
    op.execute("DELETE FROM tenant_sse_connections WHERE project_id IS NULL")
    op.drop_constraint("ck_tsse_target_xor", "tenant_sse_connections", type_="check")
    op.alter_column("tenant_sse_connections", "project_id", nullable=False)
    op.drop_index("ix_tsse_batch", table_name="tenant_sse_connections")
    op.drop_constraint("fk_tsse_batch_id", "tenant_sse_connections", type_="foreignkey")
    op.drop_column("tenant_sse_connections", "batch_id")

    op.drop_table("video_batch_stream_events")

    op.drop_column("video_project_outbox_events", "fairness_defer_count")
    op.drop_column("video_project_outbox_events", "deferred_by_fairness_at")
    op.drop_column("video_project_outbox_events", "queue_name")

    op.drop_constraint("fk_vpsv_shared_artifact_id", "video_project_shot_versions", type_="foreignkey")
    op.drop_column("video_project_shot_versions", "crop_anchor")
    op.drop_column("video_project_shot_versions", "is_shared_consumer")
    op.drop_column("video_project_shot_versions", "shared_artifact_id")

    op.drop_index("ix_bsa_tenant_batch", table_name="batch_shared_artifacts")
    op.drop_index("ix_bsa_owner_project", table_name="batch_shared_artifacts")
    op.drop_table("batch_shared_artifacts")

    op.drop_index("ix_video_projects_parent_project_id", table_name="video_projects")
    op.drop_index("ix_video_projects_batch_id", table_name="video_projects")
    op.drop_constraint("fk_video_projects_parent_id", "video_projects", type_="foreignkey")
    op.drop_constraint("fk_video_projects_batch_id", "video_projects", type_="foreignkey")
    op.drop_column("video_projects", "variant_spec")
    op.drop_column("video_projects", "variant_label")
    op.drop_column("video_projects", "crop_anchor")
    op.drop_column("video_projects", "derivation_mode")
    op.drop_column("video_projects", "derivation_kind")
    op.drop_column("video_projects", "parent_project_id")
    op.drop_column("video_projects", "batch_id")

    op.drop_index("ix_vb_tenant_updated_id", table_name="video_batches")
    op.drop_table("video_batches")
