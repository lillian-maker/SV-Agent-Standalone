"""Add storyboard binding, shots, append-only shot versions, and stream events.

Revision ID: 0034_shots_and_multiclip
Revises: 0032_data_align_mcp_idempotency
Create Date: 2026-12-27

NOTE: B1 occupies revision 0033_web_sessions_and_tickets. When B1 merges into
sv/web-integration, update down_revision to "0033_web_sessions_and_tickets" and
re-run the full upgrade -> downgrade -> upgrade round-trip verification.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0034_shots_and_multiclip"
down_revision = "0032_data_align_mcp_idempotency"
branch_labels = None
depends_on = None

_SHOT_STATUSES = "'pending', 'generating', 'succeeded', 'failed', 'cancelled', 'reconciling'"
_TRANSITIONS = "'none', 'fade', 'dissolve', 'wipe_left', 'slide_left'"


def upgrade() -> None:
    # 1. Expand video_projects with immutable storyboard binding, duration, stale, and cancel columns.
    op.add_column(
        "video_projects",
        sa.Column("source_storyboard_version_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.add_column(
        "video_projects",
        sa.Column("source_script_version_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.add_column(
        "video_projects",
        sa.Column("target_duration_seconds", sa.Integer(), nullable=True),
    )
    op.add_column(
        "video_projects",
        sa.Column(
            "latest_stream_event_seq",
            sa.BigInteger(),
            nullable=False,
            server_default=sa.text("0"),
        ),
    )
    op.add_column(
        "video_projects",
        sa.Column("cancel_requested_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "video_projects",
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "video_projects",
        sa.Column(
            "assembly_stale",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
    )
    op.add_column(
        "video_projects",
        sa.Column(
            "review_stale",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
    )
    op.create_foreign_key(
        "fk_video_projects_storyboard_version_id",
        "video_projects",
        "storyboard_versions",
        ["source_storyboard_version_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_foreign_key(
        "fk_video_projects_script_version_id",
        "video_projects",
        "script_versions",
        ["source_script_version_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_check_constraint(
        "ck_video_projects_storyboard_binding",
        "video_projects",
        "(source_storyboard_version_id IS NULL AND source_script_version_id IS NULL) "
        "OR (source_storyboard_version_id IS NOT NULL "
        "AND source_script_version_id IS NOT NULL AND fact_binding_mode = 'bound')",
    )
    op.create_check_constraint(
        "ck_video_projects_target_duration",
        "video_projects",
        "target_duration_seconds IS NULL OR target_duration_seconds IN (15, 30)",
    )
    op.create_check_constraint(
        "ck_video_projects_stream_event_seq",
        "video_projects",
        "latest_stream_event_seq >= 0",
    )
    op.create_index(
        "ix_video_projects_storyboard_version",
        "video_projects",
        ["source_storyboard_version_id"],
        postgresql_where=sa.text("source_storyboard_version_id IS NOT NULL"),
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION guard_video_projects_storyboard_binding_immutable()
        RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF NEW.source_storyboard_version_id IS DISTINCT FROM OLD.source_storyboard_version_id
               OR NEW.source_script_version_id IS DISTINCT FROM OLD.source_script_version_id THEN
                RAISE EXCEPTION 'video_projects storyboard binding columns are immutable';
            END IF;
            RETURN NEW;
        END;
        $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_video_projects_storyboard_binding_immutable
        BEFORE UPDATE ON video_projects
        FOR EACH ROW
        EXECUTE FUNCTION guard_video_projects_storyboard_binding_immutable()
        """
    )

    # 2. Create video_project_shots (soft-deletable via archived_at).
    op.create_table(
        "video_project_shots",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("source_storyboard_shot_index", sa.Integer(), nullable=True),
        sa.Column("visual_prompt", sa.Text(), nullable=False),
        sa.Column("voiceover_text", sa.Text(), nullable=False, server_default=sa.text("''")),
        sa.Column("caption_text", sa.Text(), nullable=False, server_default=sa.text("''")),
        sa.Column("duration_seconds", sa.Integer(), nullable=False),
        sa.Column(
            "transition_type",
            sa.String(length=16),
            nullable=False,
            server_default=sa.text("'none'"),
        ),
        sa.Column(
            "transition_duration_seconds",
            sa.Numeric(precision=4, scale=2),
            nullable=False,
            server_default=sa.text("0.50"),
        ),
        sa.Column(
            "bound_fact_ids",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column(
            "status",
            sa.String(length=24),
            nullable=False,
            server_default=sa.text("'pending'"),
        ),
        sa.Column("current_version_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "current_version_number",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column(
            "invalidated_downstream",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["video_projects.id"],
            name="fk_vps_project_id",
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint("position >= 1", name="ck_vps_position"),
        sa.CheckConstraint("duration_seconds BETWEEN 1 AND 15", name="ck_vps_duration_seconds"),
        sa.CheckConstraint(f"transition_type IN ({_TRANSITIONS})", name="ck_vps_transition_type"),
        sa.CheckConstraint(
            "transition_duration_seconds >= 0 AND transition_duration_seconds <= 1.00",
            name="ck_vps_transition_duration",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(bound_fact_ids) = 'array'",
            name="ck_vps_bound_fact_ids_array",
        ),
        sa.CheckConstraint(f"status IN ({_SHOT_STATUSES})", name="ck_vps_status"),
        sa.CheckConstraint("current_version_number >= 0", name="ck_vps_current_version_number"),
    )
    op.create_index("ix_vps_project_position", "video_project_shots", ["project_id", "position"])
    op.create_index(
        "uq_vps_active_position",
        "video_project_shots",
        ["project_id", "position"],
        unique=True,
        postgresql_where=sa.text("archived_at IS NULL"),
    )

    # 3. Create video_project_shot_versions (append-only snapshot + guarded terminal state).
    op.create_table(
        "video_project_shot_versions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("shot_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("prompt_snapshot", sa.Text(), nullable=False),
        sa.Column("voiceover_snapshot", sa.Text(), nullable=False, server_default=sa.text("''")),
        sa.Column("caption_snapshot", sa.Text(), nullable=False, server_default=sa.text("''")),
        sa.Column("duration_seconds", sa.Integer(), nullable=False),
        sa.Column("requested_provider_duration_seconds", sa.Integer(), nullable=True),
        sa.Column(
            "bound_fact_ids_snapshot",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("model", sa.String(length=128), nullable=True),
        sa.Column("resolution", sa.String(length=32), nullable=True),
        sa.Column("aspect_ratio", sa.String(length=16), nullable=True),
        sa.Column("seed", sa.Integer(), nullable=True),
        sa.Column(
            "consistency_mode",
            sa.String(length=32),
            nullable=False,
            server_default=sa.text("'text_only'"),
        ),
        sa.Column(
            "degraded_fields",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("input_digest", sa.String(length=64), nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("keyframe_storage_path", sa.Text(), nullable=True),
        sa.Column("keyframe_sha256", sa.String(length=64), nullable=True),
        sa.Column("clip_storage_path", sa.Text(), nullable=True),
        sa.Column("clip_sha256", sa.String(length=64), nullable=True),
        sa.Column("clip_duration_seconds", sa.Float(), nullable=True),
        sa.Column("tts_storage_path", sa.Text(), nullable=True),
        sa.Column("tts_sha256", sa.String(length=64), nullable=True),
        sa.Column("tts_duration_seconds", sa.Float(), nullable=True),
        sa.Column("credits_reserved", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("credits_settled", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("credits_released", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("error_detail", sa.Text(), nullable=True),
        sa.Column("regenerate_reason", sa.Text(), nullable=True),
        sa.Column("execution_lease_token", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("execution_lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["shot_id"],
            ["video_project_shots.id"],
            name="fk_vpsv_shot_id",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["video_projects.id"],
            name="fk_vpsv_project_id",
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("shot_id", "version_number", name="uq_vpsv_shot_version"),
        sa.UniqueConstraint("idempotency_key", name="uq_vpsv_idempotency_key"),
        sa.CheckConstraint("version_number >= 1", name="ck_vpsv_version_number"),
        sa.CheckConstraint(f"status IN ({_SHOT_STATUSES})", name="ck_vpsv_status"),
        sa.CheckConstraint("duration_seconds BETWEEN 1 AND 15", name="ck_vpsv_duration_seconds"),
        sa.CheckConstraint(
            "requested_provider_duration_seconds IS NULL OR requested_provider_duration_seconds >= 1",
            name="ck_vpsv_provider_duration",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(bound_fact_ids_snapshot) = 'array'",
            name="ck_vpsv_bound_facts_array",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(degraded_fields) = 'array'",
            name="ck_vpsv_degraded_fields_array",
        ),
        sa.CheckConstraint("input_digest ~ '^[0-9a-f]{64}$'", name="ck_vpsv_input_digest"),
        sa.CheckConstraint(
            "octet_length(idempotency_key) BETWEEN 1 AND 128",
            name="ck_vpsv_idempotency_key_size",
        ),
        sa.CheckConstraint(
            "credits_reserved >= 0 AND credits_settled >= 0 AND credits_released >= 0",
            name="ck_vpsv_credits_non_negative",
        ),
    )
    op.create_index("ix_vpsv_project_status", "video_project_shot_versions", ["project_id", "status"])
    op.create_index(
        "uq_vpsv_shot_active",
        "video_project_shot_versions",
        ["shot_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('pending', 'generating', 'reconciling')"),
    )
    op.create_foreign_key(
        "fk_vps_current_version_id",
        "video_project_shots",
        "video_project_shot_versions",
        ["current_version_id"],
        ["id"],
        ondelete="RESTRICT",
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION reject_vps_delete()
        RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'video_project_shots cannot be deleted; set archived_at instead';
        END;
        $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_vps_no_delete
        BEFORE DELETE ON video_project_shots
        FOR EACH ROW EXECUTE FUNCTION reject_vps_delete()
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION guard_vpsv_append_only()
        RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'DELETE' THEN
                RAISE EXCEPTION 'video_project_shot_versions are append-only';
            END IF;
            IF NEW.shot_id IS DISTINCT FROM OLD.shot_id
               OR NEW.project_id IS DISTINCT FROM OLD.project_id
               OR NEW.version_number IS DISTINCT FROM OLD.version_number
               OR NEW.prompt_snapshot IS DISTINCT FROM OLD.prompt_snapshot
               OR NEW.voiceover_snapshot IS DISTINCT FROM OLD.voiceover_snapshot
               OR NEW.caption_snapshot IS DISTINCT FROM OLD.caption_snapshot
               OR NEW.duration_seconds IS DISTINCT FROM OLD.duration_seconds
               OR NEW.bound_fact_ids_snapshot IS DISTINCT FROM OLD.bound_fact_ids_snapshot
               OR NEW.input_digest IS DISTINCT FROM OLD.input_digest
               OR NEW.idempotency_key IS DISTINCT FROM OLD.idempotency_key THEN
                RAISE EXCEPTION 'video_project_shot_versions snapshot fields are immutable';
            END IF;
            IF OLD.status IN ('succeeded', 'failed', 'cancelled') THEN
                IF NEW.status IS DISTINCT FROM OLD.status
                   OR NEW.clip_sha256 IS DISTINCT FROM OLD.clip_sha256
                   OR NEW.keyframe_sha256 IS DISTINCT FROM OLD.keyframe_sha256 THEN
                    RAISE EXCEPTION 'terminal video_project_shot_versions cannot be mutated';
                END IF;
            END IF;
            RETURN NEW;
        END;
        $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_vpsv_append_only_guard
        BEFORE UPDATE OR DELETE ON video_project_shot_versions
        FOR EACH ROW EXECUTE FUNCTION guard_vpsv_append_only()
        """
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION guard_vpsv_terminal_no_open_attempt()
        RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF NEW.status IN ('failed', 'cancelled')
               AND NEW.status IS DISTINCT FROM OLD.status THEN
                IF EXISTS (
                    SELECT 1
                    FROM video_project_submit_attempts a
                    WHERE a.shot_version_id = NEW.id
                      AND a.status IN ('attempting', 'accepted', 'unreconciled')
                ) THEN
                    RAISE EXCEPTION 'shot version % cannot transition to % with open unsettled submit attempt',
                        NEW.id, NEW.status
                        USING ERRCODE = 'check_violation';
                END IF;
            END IF;
            RETURN NEW;
        END;
        $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_vpsv_terminal_no_open_attempt
        BEFORE UPDATE OF status ON video_project_shot_versions
        FOR EACH ROW EXECUTE FUNCTION guard_vpsv_terminal_no_open_attempt()
        """
    )

    # 4. Create video_project_stream_events (strictly monotonic append-only SSE log).
    op.create_table(
        "video_project_stream_events",
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("sequence", sa.BigInteger(), nullable=False),
        sa.Column("event_type", sa.String(length=48), nullable=False),
        sa.Column(
            "payload",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("project_id", "sequence", name="pk_video_project_stream_events"),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["video_projects.id"],
            name="fk_vpse_project_id",
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint("sequence >= 1", name="ck_vpse_sequence"),
        sa.CheckConstraint("octet_length(event_type) BETWEEN 1 AND 48", name="ck_vpse_event_type"),
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION reject_vpse_mutation()
        RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'video_project_stream_events are append-only';
        END;
        $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_vpse_append_only
        BEFORE UPDATE OR DELETE ON video_project_stream_events
        FOR EACH ROW EXECUTE FUNCTION reject_vpse_mutation()
        """
    )

    # 5. Extend video_project_submit_attempts & rebuild 5 partial unique indexes with shot scope.
    op.add_column(
        "video_project_submit_attempts",
        sa.Column("shot_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.add_column(
        "video_project_submit_attempts",
        sa.Column("shot_version_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_foreign_key(
        "fk_vpsa_shot_id",
        "video_project_submit_attempts",
        "video_project_shots",
        ["shot_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_foreign_key(
        "fk_vpsa_shot_version_id",
        "video_project_submit_attempts",
        "video_project_shot_versions",
        ["shot_version_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_check_constraint(
        "ck_vpsa_shot_pair",
        "video_project_submit_attempts",
        "(shot_id IS NULL) = (shot_version_id IS NULL)",
    )
    op.create_index(
        "ix_vpsa_shot_version",
        "video_project_submit_attempts",
        ["shot_version_id"],
        postgresql_where=sa.text("shot_version_id IS NOT NULL"),
    )

    op.execute("DROP INDEX IF EXISTS uq_vpsa_active_video_image")
    op.execute("DROP INDEX IF EXISTS uq_vpsa_active_tts")
    op.execute("DROP INDEX IF EXISTS uq_vpsa_active_text")
    op.execute("DROP INDEX IF EXISTS uq_vpe_video_image_submit_attempted")
    op.execute("DROP INDEX IF EXISTS uq_vpe_tts_submit_attempted")

    op.execute(
        """
        CREATE UNIQUE INDEX uq_vpsa_active_video_image
        ON video_project_submit_attempts (
            project_id,
            step_key,
            operation,
            COALESCE(shot_version_id, '00000000-0000-0000-0000-000000000000'::uuid)
        )
        WHERE operation IN ('video', 'image')
          AND status IN ('attempting', 'unreconciled')
        """
    )
    op.execute(
        """
        CREATE UNIQUE INDEX uq_vpsa_active_tts
        ON video_project_submit_attempts (
            project_id,
            step_key,
            input_digest,
            COALESCE(shot_version_id, '00000000-0000-0000-0000-000000000000'::uuid)
        )
        WHERE operation = 'tts'
          AND status IN ('attempting', 'unreconciled')
        """
    )
    op.execute(
        """
        CREATE UNIQUE INDEX uq_vpsa_active_text
        ON video_project_submit_attempts (
            project_id,
            step_key,
            input_digest,
            COALESCE(shot_version_id, '00000000-0000-0000-0000-000000000000'::uuid)
        )
        WHERE operation = 'text'
          AND status IN ('attempting', 'unreconciled')
        """
    )
    op.execute(
        """
        CREATE UNIQUE INDEX uq_vpe_video_image_submit_attempted
        ON video_project_events (
            project_id,
            event_type,
            (payload->>'step'),
            COALESCE(payload->>'shot_version_id', 'project'),
            COALESCE(payload->>'attempt_id', 'legacy')
        )
        WHERE event_type IN (
            'video.project.video_submit_attempted',
            'video.project.image_submit_attempted'
        )
        """
    )
    op.execute(
        """
        CREATE UNIQUE INDEX uq_vpe_tts_submit_attempted
        ON video_project_events (
            project_id,
            (payload->>'step'),
            COALESCE(payload->>'input_digest', ''),
            COALESCE(payload->>'shot_version_id', 'project'),
            COALESCE(payload->>'attempt_id', 'legacy')
        )
        WHERE event_type = 'video.project.tts_submit_attempted'
        """
    )

    # 6. Extend video_project_outbox_events for per-shot durable dispatch (ADR 0011).
    op.add_column(
        "video_project_outbox_events",
        sa.Column("shot_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.add_column(
        "video_project_outbox_events",
        sa.Column("shot_version_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_foreign_key(
        "fk_vpoe_shot_id",
        "video_project_outbox_events",
        "video_project_shots",
        ["shot_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_foreign_key(
        "fk_vpoe_shot_version_id",
        "video_project_outbox_events",
        "video_project_shot_versions",
        ["shot_version_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.drop_constraint("ck_vpoe_type", "video_project_outbox_events", type_="check")
    op.create_check_constraint(
        "ck_vpoe_type",
        "video_project_outbox_events",
        "event_type IN ('video_project.step.dispatch.v1', 'video_project.shot.dispatch.v1')",
    )
    op.create_check_constraint(
        "ck_vpoe_shot_pair",
        "video_project_outbox_events",
        "(shot_id IS NULL) = (shot_version_id IS NULL)",
    )


def downgrade() -> None:
    op.execute(
        "DELETE FROM video_project_outbox_events WHERE event_type = 'video_project.shot.dispatch.v1'"
    )
    op.drop_constraint("ck_vpoe_shot_pair", "video_project_outbox_events", type_="check")
    op.drop_constraint("ck_vpoe_type", "video_project_outbox_events", type_="check")
    op.create_check_constraint(
        "ck_vpoe_type",
        "video_project_outbox_events",
        "event_type = 'video_project.step.dispatch.v1'",
    )
    op.drop_constraint("fk_vpoe_shot_version_id", "video_project_outbox_events", type_="foreignkey")
    op.drop_constraint("fk_vpoe_shot_id", "video_project_outbox_events", type_="foreignkey")
    op.drop_column("video_project_outbox_events", "shot_version_id")
    op.drop_column("video_project_outbox_events", "shot_id")

    op.execute("DROP INDEX IF EXISTS uq_vpe_tts_submit_attempted")
    op.execute("DROP INDEX IF EXISTS uq_vpe_video_image_submit_attempted")
    op.execute("DROP INDEX IF EXISTS uq_vpsa_active_text")
    op.execute("DROP INDEX IF EXISTS uq_vpsa_active_tts")
    op.execute("DROP INDEX IF EXISTS uq_vpsa_active_video_image")

    op.execute(
        """
        CREATE UNIQUE INDEX uq_vpsa_active_video_image
        ON video_project_submit_attempts (project_id, step_key, operation)
        WHERE operation IN ('video', 'image')
          AND status IN ('attempting', 'unreconciled')
        """
    )
    op.execute(
        """
        CREATE UNIQUE INDEX uq_vpsa_active_tts
        ON video_project_submit_attempts (project_id, step_key, input_digest)
        WHERE operation = 'tts'
          AND status IN ('attempting', 'unreconciled')
        """
    )
    op.execute(
        """
        CREATE UNIQUE INDEX uq_vpsa_active_text
        ON video_project_submit_attempts (project_id, step_key, input_digest)
        WHERE operation = 'text'
          AND status IN ('attempting', 'unreconciled')
        """
    )
    op.execute(
        """
        CREATE UNIQUE INDEX uq_vpe_video_image_submit_attempted
        ON video_project_events (
            project_id,
            event_type,
            (payload->>'step'),
            COALESCE(payload->>'attempt_id', 'legacy')
        )
        WHERE event_type IN (
            'video.project.video_submit_attempted',
            'video.project.image_submit_attempted'
        )
        """
    )
    op.execute(
        """
        CREATE UNIQUE INDEX uq_vpe_tts_submit_attempted
        ON video_project_events (
            project_id,
            (payload->>'step'),
            COALESCE(payload->>'input_digest', ''),
            COALESCE(payload->>'attempt_id', 'legacy')
        )
        WHERE event_type = 'video.project.tts_submit_attempted'
        """
    )

    op.drop_index("ix_vpsa_shot_version", table_name="video_project_submit_attempts")
    op.drop_constraint("ck_vpsa_shot_pair", "video_project_submit_attempts", type_="check")
    op.drop_constraint(
        "fk_vpsa_shot_version_id",
        "video_project_submit_attempts",
        type_="foreignkey",
    )
    op.drop_constraint("fk_vpsa_shot_id", "video_project_submit_attempts", type_="foreignkey")
    op.drop_column("video_project_submit_attempts", "shot_version_id")
    op.drop_column("video_project_submit_attempts", "shot_id")

    op.execute("DROP TRIGGER IF EXISTS trg_vpse_append_only ON video_project_stream_events")
    op.execute("DROP FUNCTION IF EXISTS reject_vpse_mutation()")
    op.drop_table("video_project_stream_events")

    op.execute("DROP TRIGGER IF EXISTS trg_vpsv_terminal_no_open_attempt ON video_project_shot_versions")
    op.execute("DROP FUNCTION IF EXISTS guard_vpsv_terminal_no_open_attempt()")
    op.execute("DROP TRIGGER IF EXISTS trg_vpsv_append_only_guard ON video_project_shot_versions")
    op.execute("DROP FUNCTION IF EXISTS guard_vpsv_append_only()")
    op.execute("DROP TRIGGER IF EXISTS trg_vps_no_delete ON video_project_shots")
    op.execute("DROP FUNCTION IF EXISTS reject_vps_delete()")
    op.drop_constraint("fk_vps_current_version_id", "video_project_shots", type_="foreignkey")
    op.drop_index("uq_vpsv_shot_active", table_name="video_project_shot_versions")
    op.drop_index("ix_vpsv_project_status", table_name="video_project_shot_versions")
    op.drop_table("video_project_shot_versions")
    op.drop_index("uq_vps_active_position", table_name="video_project_shots")
    op.drop_index("ix_vps_project_position", table_name="video_project_shots")
    op.drop_table("video_project_shots")

    op.execute(
        "DROP TRIGGER IF EXISTS trg_video_projects_storyboard_binding_immutable "
        "ON video_projects"
    )
    op.execute("DROP FUNCTION IF EXISTS guard_video_projects_storyboard_binding_immutable()")
    op.drop_index("ix_video_projects_storyboard_version", table_name="video_projects")
    op.drop_constraint("ck_video_projects_stream_event_seq", "video_projects", type_="check")
    op.drop_constraint("ck_video_projects_target_duration", "video_projects", type_="check")
    op.drop_constraint("ck_video_projects_storyboard_binding", "video_projects", type_="check")
    op.drop_constraint("fk_video_projects_script_version_id", "video_projects", type_="foreignkey")
    op.drop_constraint(
        "fk_video_projects_storyboard_version_id",
        "video_projects",
        type_="foreignkey",
    )
    op.drop_column("video_projects", "review_stale")
    op.drop_column("video_projects", "assembly_stale")
    op.drop_column("video_projects", "cancelled_at")
    op.drop_column("video_projects", "cancel_requested_at")
    op.drop_column("video_projects", "latest_stream_event_seq")
    op.drop_column("video_projects", "target_duration_seconds")
    op.drop_column("video_projects", "source_script_version_id")
    op.drop_column("video_projects", "source_storyboard_version_id")
