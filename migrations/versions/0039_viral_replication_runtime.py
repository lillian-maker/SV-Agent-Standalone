"""Viral replication runtime tables, immutable triggers, and reference_video purge columns (B7 / AD-10).

Revision ID: 0039_viral_replication_runtime
Revises: 0038_mcp_real_runs_auth_audit
Create Date: 2026-12-28
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0039_viral_replication_runtime"
down_revision = "0038_mcp_real_runs_auth_audit"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 1. Expand direct_uploads with nullable purge metadata and 'purged' status (expand-first).
    op.add_column(
        "direct_uploads",
        sa.Column("purge_after", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "direct_uploads",
        sa.Column("purged_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "direct_uploads",
        sa.Column("purge_deferred_until", sa.DateTime(timezone=True), nullable=True),
    )
    op.drop_constraint("ck_direct_uploads_status", "direct_uploads", type_="check")
    op.create_check_constraint(
        "ck_direct_uploads_status",
        "direct_uploads",
        "status IN ('initiated', 'uploaded', 'verified', 'rejected', 'expired', 'purging', 'purged')",
    )
    op.create_index(
        "ix_direct_uploads_purge_due",
        "direct_uploads",
        ["purpose", "status", "purge_after"],
    )
    # Backfill retention deadline for pre-0039 verified reference_video uploads (data-only).
    op.execute(
        """
        UPDATE direct_uploads
        SET purge_after = COALESCE(verified_at, created_at) + INTERVAL '7 days'
        WHERE purpose = 'reference_video'
          AND status = 'verified'
          AND purge_after IS NULL
        """
    )

    # 2. Direct tenant table: viral_replication_jobs
    op.create_table(
        "viral_replication_jobs",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "tenant_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("tenants.id", ondelete="RESTRICT", name="fk_vrj_tenant_id"),
            nullable=False,
        ),
        sa.Column(
            "reference_upload_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "direct_uploads.id",
                ondelete="RESTRICT",
                name="fk_vrj_reference_upload_id",
            ),
            nullable=False,
        ),
        sa.Column("reference_sha256", sa.String(64), nullable=False),
        sa.Column("reference_duration_seconds", sa.Float(), nullable=True),
        sa.Column(
            "product_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("product_sources.id", ondelete="RESTRICT", name="fk_vrj_product_id"),
            nullable=True,
        ),
        sa.Column(
            "snapshot_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("product_snapshots.id", ondelete="RESTRICT", name="fk_vrj_snapshot_id"),
            nullable=True,
        ),
        sa.Column("status", sa.String(32), nullable=False, server_default=sa.text("'draft'")),
        sa.Column("primary_mechanism", sa.String(64), nullable=True),
        sa.Column("selected_component", sa.String(64), nullable=True),
        sa.Column("target_duration_seconds", sa.Integer(), nullable=False),
        sa.Column("aspect_ratio", sa.String(16), nullable=False),
        sa.Column("language", sa.String(16), nullable=False, server_default=sa.text("'zh-CN'")),
        sa.Column("sell_price_card_version", sa.String(64), nullable=False),
        sa.Column("rights_declaration", postgresql.JSONB(), nullable=True),
        sa.Column(
            "source_fingerprints",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("originality_report", postgresql.JSONB(), nullable=True),
        sa.Column("decompose_reservation_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("decompose_idempotency_key", sa.String(128), nullable=True),
        sa.Column("decompose_credits", sa.Integer(), nullable=True),
        sa.Column("adapt_reservation_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("adapt_idempotency_key", sa.String(128), nullable=True),
        sa.Column("adapt_credits", sa.Integer(), nullable=True),
        sa.Column(
            "script_generation_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "script_generations.id",
                ondelete="RESTRICT",
                name="fk_vrj_script_generation_id",
            ),
            nullable=True,
        ),
        sa.Column(
            "script_version_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "script_versions.id",
                ondelete="RESTRICT",
                name="fk_vrj_script_version_id",
            ),
            nullable=True,
        ),
        sa.Column(
            "storyboard_version_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "storyboard_versions.id",
                ondelete="RESTRICT",
                name="fk_vrj_storyboard_version_id",
            ),
            nullable=True,
        ),
        sa.Column(
            "video_project_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "video_projects.id",
                ondelete="RESTRICT",
                name="fk_vrj_video_project_id",
            ),
            nullable=True,
        ),
        sa.Column("error_code", sa.String(64), nullable=True),
        sa.Column("error_detail", sa.String(500), nullable=True),
        sa.Column("idempotency_key", sa.String(255), nullable=False),
        sa.Column("created_by_user_id", sa.String(128), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('draft', 'decomposing', 'decomposed', 'contract_frozen', "
            "'adapting', 'adapted', 'failed', 'cancelled', 'reconciling')",
            name="ck_vrj_status",
        ),
        sa.CheckConstraint("target_duration_seconds IN (15, 30)", name="ck_vrj_target_duration"),
        sa.CheckConstraint("octet_length(reference_sha256) = 64", name="ck_vrj_reference_sha256"),
        sa.UniqueConstraint("tenant_id", "idempotency_key", name="uq_vrj_tenant_idempotency"),
    )
    op.create_index(
        "ix_vrj_tenant_updated_id",
        "viral_replication_jobs",
        ["tenant_id", "updated_at", "id"],
    )
    op.create_index(
        "ix_vrj_upload_status",
        "viral_replication_jobs",
        ["reference_upload_id", "status"],
    )

    # 3. Inherited immutable table: viral_replication_contracts
    op.create_table(
        "viral_replication_contracts",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "job_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "viral_replication_jobs.id",
                ondelete="RESTRICT",
                name="fk_vrc_job_id",
            ),
            nullable=False,
        ),
        sa.Column("primary_mechanism", sa.String(64), nullable=False),
        sa.Column("selected_component", sa.String(64), nullable=False),
        sa.Column("frozen_components", postgresql.JSONB(), nullable=False),
        sa.Column("execution_budget", postgresql.JSONB(), nullable=False),
        sa.Column("rights_declaration", postgresql.JSONB(), nullable=False),
        sa.Column("stop_conditions", postgresql.JSONB(), nullable=False),
        sa.Column("selected_fact_ids", postgresql.JSONB(), nullable=False),
        sa.Column("excluded_fact_ids", postgresql.JSONB(), nullable=False),
        sa.Column("unsupported_claims", postgresql.JSONB(), nullable=False),
        sa.Column("content_digest", sa.String(64), nullable=False),
        sa.Column("artifact_payload", postgresql.JSONB(), nullable=False),
        sa.Column("frozen_by_user_id", sa.String(128), nullable=True),
        sa.Column("frozen_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("job_id", name="uq_vrc_job_id"),
        sa.CheckConstraint("octet_length(content_digest) = 64", name="ck_vrc_content_digest"),
    )

    # 4. Inherited append-only table: viral_replication_artifacts
    op.create_table(
        "viral_replication_artifacts",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "job_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "viral_replication_jobs.id",
                ondelete="RESTRICT",
                name="fk_vra_job_id",
            ),
            nullable=False,
        ),
        sa.Column("artifact_type", sa.String(48), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("schema_version", sa.String(64), nullable=False),
        sa.Column("content_digest", sa.String(64), nullable=False),
        sa.Column("payload", postgresql.JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("job_id", "artifact_type", "version", name="uq_vra_job_type_version"),
        sa.CheckConstraint("version >= 1", name="ck_vra_version"),
        sa.CheckConstraint("octet_length(content_digest) = 64", name="ck_vra_content_digest"),
        sa.CheckConstraint(
            "artifact_type IN ('reference_bundle', 'decomposition_map', 'pattern_hypothesis', "
            "'replication_plan', 'fact_map', 'replication_contract', 'adaptation_package', "
            "'media_integrity_record', 'replication_finding')",
            name="ck_vra_artifact_type",
        ),
    )
    op.create_index(
        "ix_vra_job_type",
        "viral_replication_artifacts",
        ["job_id", "artifact_type", "version"],
    )

    # 5. Direct tenant table: viral_replication_outbox_events
    op.create_table(
        "viral_replication_outbox_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "tenant_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("tenants.id", ondelete="RESTRICT", name="fk_vroe_tenant_id"),
            nullable=False,
        ),
        sa.Column(
            "job_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "viral_replication_jobs.id",
                ondelete="RESTRICT",
                name="fk_vroe_job_id",
            ),
            nullable=False,
        ),
        sa.Column("event_type", sa.String(64), nullable=False),
        sa.Column("task_name", sa.String(128), nullable=False),
        sa.Column(
            "delivery_state",
            sa.String(16),
            nullable=False,
            server_default=sa.text("'pending'"),
        ),
        sa.Column(
            "delivery_attempt_count",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column("lease_token", sa.String(64), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("dead_letter_code", sa.String(64), nullable=True),
        sa.Column("dead_lettered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error_code", sa.String(64), nullable=True),
        sa.Column("last_error_detail", sa.String(500), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("job_id", "event_type", name="uq_vroe_job_event_type"),
        sa.CheckConstraint(
            "event_type IN ('viral_replication.decompose.v1', 'viral_replication.adapt.v1')",
            name="ck_vroe_event_type",
        ),
        sa.CheckConstraint(
            "delivery_state IN ('pending', 'leased', 'published', 'dead')",
            name="ck_vroe_delivery_state",
        ),
        sa.CheckConstraint("delivery_attempt_count >= 0", name="ck_vroe_attempt_count"),
    )
    op.create_index(
        "ix_vroe_due",
        "viral_replication_outbox_events",
        ["delivery_state", "next_attempt_at"],
        postgresql_where=sa.text("delivery_state IN ('pending', 'leased')"),
    )

    # 6. Immutability / append-only triggers (acceptance #5: frozen contract immutable at DB level).
    op.execute(
        """
        CREATE OR REPLACE FUNCTION forbid_vrc_mutation()
        RETURNS TRIGGER AS $$
        BEGIN
            RAISE EXCEPTION 'viral_replication_contracts rows are immutable once frozen';
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_vrc_immutable
        BEFORE UPDATE OR DELETE ON viral_replication_contracts
        FOR EACH ROW EXECUTE FUNCTION forbid_vrc_mutation();
        """
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION forbid_vra_mutation()
        RETURNS TRIGGER AS $$
        BEGIN
            RAISE EXCEPTION 'viral_replication_artifacts rows are append-only';
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_vra_append_only
        BEFORE UPDATE OR DELETE ON viral_replication_artifacts
        FOR EACH ROW EXECUTE FUNCTION forbid_vra_mutation();
        """
    )

    # Expand worker_dead_letters entity_type CHECK to cover viral replication jobs.
    op.drop_constraint("ck_wdl_entity_type", "worker_dead_letters", type_="check")
    op.create_check_constraint(
        "ck_wdl_entity_type",
        "worker_dead_letters",
        "entity_type IN ('job', 'video_project', 'viral_replication_job')",
    )


def downgrade() -> None:
    op.drop_constraint("ck_wdl_entity_type", "worker_dead_letters", type_="check")
    op.create_check_constraint(
        "ck_wdl_entity_type",
        "worker_dead_letters",
        "entity_type IN ('job', 'video_project')",
    )
    op.execute("DROP TRIGGER IF EXISTS trg_vra_append_only ON viral_replication_artifacts")
    op.execute("DROP FUNCTION IF EXISTS forbid_vra_mutation()")
    op.execute("DROP TRIGGER IF EXISTS trg_vrc_immutable ON viral_replication_contracts")
    op.execute("DROP FUNCTION IF EXISTS forbid_vrc_mutation()")

    op.drop_index("ix_vroe_due", table_name="viral_replication_outbox_events")
    op.drop_table("viral_replication_outbox_events")
    op.drop_index("ix_vra_job_type", table_name="viral_replication_artifacts")
    op.drop_table("viral_replication_artifacts")
    op.drop_table("viral_replication_contracts")
    op.drop_index("ix_vrj_upload_status", table_name="viral_replication_jobs")
    op.drop_index("ix_vrj_tenant_updated_id", table_name="viral_replication_jobs")
    op.drop_table("viral_replication_jobs")

    op.drop_index("ix_direct_uploads_purge_due", table_name="direct_uploads")
    op.drop_constraint("ck_direct_uploads_status", "direct_uploads", type_="check")
    op.execute("UPDATE direct_uploads SET status = 'expired' WHERE status IN ('purging', 'purged')")
    op.create_check_constraint(
        "ck_direct_uploads_status",
        "direct_uploads",
        "status IN ('initiated', 'uploaded', 'verified', 'rejected', 'expired')",
    )
    op.drop_column("direct_uploads", "purge_deferred_until")
    op.drop_column("direct_uploads", "purged_at")
    op.drop_column("direct_uploads", "purge_after")
