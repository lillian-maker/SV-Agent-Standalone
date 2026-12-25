"""Add video_project_outbox_events and worker_dead_letters tables.

Revision ID: 0021_video_project_outbox
Revises: 0020_paid_submit_safety
Create Date: 2026-12-25
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0021_video_project_outbox"
down_revision: str | None = "0020_paid_submit_safety"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "video_project_outbox_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column(
            "project_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("video_projects.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("step_key", sa.String(length=64), nullable=False),
        sa.Column("project_revision", sa.Integer(), nullable=False),
        sa.Column("dispatch_seq", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("task_name", sa.String(length=128), nullable=False),
        sa.Column("payload", postgresql.JSONB(), nullable=False),
        sa.Column("payload_digest", sa.String(length=64), nullable=False),
        sa.Column("delivery_state", sa.String(length=16), nullable=False),
        sa.Column("delivery_attempt_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("delivery_cycle_started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("manual_retry_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_manual_retry_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("lease_token", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("dead_letter_code", sa.String(length=64), nullable=True),
        sa.Column("dead_lettered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error_code", sa.String(length=64), nullable=True),
        sa.Column("last_error_detail", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "event_type = 'video_project.step.dispatch.v1'",
            name="ck_vpoe_type",
        ),
        sa.CheckConstraint("project_revision >= 1", name="ck_vpoe_project_revision"),
        sa.CheckConstraint("dispatch_seq >= 0", name="ck_vpoe_dispatch_seq"),
        sa.CheckConstraint(
            "delivery_state IN ('pending', 'leased', 'published', 'dead')",
            name="ck_vpoe_delivery_state",
        ),
        sa.CheckConstraint("delivery_attempt_count >= 0", name="ck_vpoe_attempt_count"),
        sa.CheckConstraint("manual_retry_count >= 0", name="ck_vpoe_manual_retry_count"),
        sa.CheckConstraint(
            """
            (delivery_state = 'pending'
                AND lease_token IS NULL
                AND lease_expires_at IS NULL
                AND published_at IS NULL
                AND dead_letter_code IS NULL
                AND dead_lettered_at IS NULL)
            OR (delivery_state = 'leased'
                AND lease_token IS NOT NULL
                AND lease_expires_at IS NOT NULL
                AND published_at IS NULL
                AND dead_letter_code IS NULL
                AND dead_lettered_at IS NULL)
            OR (delivery_state = 'published'
                AND lease_token IS NULL
                AND lease_expires_at IS NULL
                AND published_at IS NOT NULL
                AND dead_letter_code IS NULL
                AND dead_lettered_at IS NULL)
            OR (delivery_state = 'dead'
                AND lease_token IS NULL
                AND lease_expires_at IS NULL
                AND published_at IS NULL
                AND dead_letter_code IS NOT NULL
                AND dead_lettered_at IS NOT NULL)
            """,
            name="ck_vpoe_delivery_fields",
        ),
        sa.UniqueConstraint(
            "project_id",
            "project_revision",
            "dispatch_seq",
            name="uq_vpoe_project_rev_seq",
        ),
    )
    op.create_index(
        "ix_vpoe_due",
        "video_project_outbox_events",
        ["delivery_state", "available_at", "id"],
    )
    op.create_index(
        "ix_vpoe_project_created",
        "video_project_outbox_events",
        ["project_id", "created_at"],
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION rem_guard_video_project_outbox_event() RETURNS trigger AS $$
        BEGIN
            IF TG_OP = 'DELETE' THEN
                RAISE EXCEPTION 'video project outbox events cannot be deleted';
            END IF;
            IF OLD.id IS DISTINCT FROM NEW.id
               OR OLD.event_type IS DISTINCT FROM NEW.event_type
               OR OLD.project_id IS DISTINCT FROM NEW.project_id
               OR OLD.step_key IS DISTINCT FROM NEW.step_key
               OR OLD.project_revision IS DISTINCT FROM NEW.project_revision
               OR OLD.dispatch_seq IS DISTINCT FROM NEW.dispatch_seq
               OR OLD.task_name IS DISTINCT FROM NEW.task_name
               OR OLD.payload IS DISTINCT FROM NEW.payload
               OR OLD.payload_digest IS DISTINCT FROM NEW.payload_digest
               OR OLD.created_at IS DISTINCT FROM NEW.created_at THEN
                RAISE EXCEPTION 'video project outbox event intent is immutable';
            END IF;
            IF OLD.delivery_state = 'published' AND NEW.delivery_state <> 'published' THEN
                RAISE EXCEPTION 'published video project outbox events cannot be reopened';
            END IF;
            IF OLD.delivery_state = 'dead' AND NEW.delivery_state = 'pending' THEN
                IF NEW.manual_retry_count <> OLD.manual_retry_count + 1
                   OR NEW.delivery_attempt_count <> 0
                   OR NEW.delivery_cycle_started_at < OLD.delivery_cycle_started_at
                   OR NEW.last_manual_retry_at IS NULL THEN
                    RAISE EXCEPTION 'dead video project outbox event requires a new manual retry cycle';
                END IF;
            ELSIF OLD.delivery_state = 'dead' AND NEW.delivery_state <> 'dead' THEN
                RAISE EXCEPTION 'dead video project outbox events can only be manually requeued';
            ELSIF OLD.delivery_state <> 'dead'
                  AND (NEW.manual_retry_count <> OLD.manual_retry_count
                       OR NEW.delivery_cycle_started_at <> OLD.delivery_cycle_started_at
                       OR NEW.last_manual_retry_at IS DISTINCT FROM OLD.last_manual_retry_at) THEN
                RAISE EXCEPTION 'video project outbox retry cycle can change only after dead letter';
            END IF;
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_vpoe_guard
        BEFORE UPDATE OR DELETE ON video_project_outbox_events
        FOR EACH ROW EXECUTE FUNCTION rem_guard_video_project_outbox_event()
        """
    )

    op.create_table(
        "worker_dead_letters",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("task_name", sa.String(length=128), nullable=False),
        sa.Column("entity_type", sa.String(length=32), nullable=False),
        sa.Column("entity_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("celery_task_id", sa.String(length=128), nullable=True),
        sa.Column("retries", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error_code", sa.String(length=64), nullable=False),
        sa.Column("error_detail", sa.Text(), nullable=False),
        sa.Column(
            "payload",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "dead_lettered_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "entity_type IN ('job', 'video_project')",
            name="ck_wdl_entity_type",
        ),
        sa.CheckConstraint("retries >= 0", name="ck_wdl_retries"),
    )
    op.create_index(
        "ix_wdl_entity_created",
        "worker_dead_letters",
        ["entity_type", "entity_id", "dead_lettered_at"],
    )
    op.create_index(
        "ix_wdl_task_created",
        "worker_dead_letters",
        ["task_name", "dead_lettered_at"],
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION rem_guard_worker_dead_letter() RETURNS trigger AS $$
        BEGIN
            RAISE EXCEPTION 'worker dead letters are append-only';
        END;
        $$ LANGUAGE plpgsql
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_wdl_immutable
        BEFORE UPDATE OR DELETE ON worker_dead_letters
        FOR EACH ROW EXECUTE FUNCTION rem_guard_worker_dead_letter()
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_wdl_immutable ON worker_dead_letters")
    op.execute("DROP FUNCTION IF EXISTS rem_guard_worker_dead_letter()")
    op.drop_index("ix_wdl_task_created", table_name="worker_dead_letters")
    op.drop_index("ix_wdl_entity_created", table_name="worker_dead_letters")
    op.drop_table("worker_dead_letters")

    op.execute("DROP TRIGGER IF EXISTS trg_vpoe_guard ON video_project_outbox_events")
    op.execute("DROP FUNCTION IF EXISTS rem_guard_video_project_outbox_event()")
    op.drop_index("ix_vpoe_project_created", table_name="video_project_outbox_events")
    op.drop_index("ix_vpoe_due", table_name="video_project_outbox_events")
    op.drop_table("video_project_outbox_events")
