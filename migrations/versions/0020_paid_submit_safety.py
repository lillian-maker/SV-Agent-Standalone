"""Add execution lease, submit attempts, partial unique indexes, and reconciliations.

Revision ID: 0020_paid_submit_safety
Revises: 0019_video_project_assets
Create Date: 2026-12-25
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision: str = "0020_paid_submit_safety"
down_revision: str | None = "0019_video_project_assets"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "video_projects",
        sa.Column("execution_lease_token", UUID(as_uuid=True), nullable=True),
    )
    op.add_column(
        "video_projects",
        sa.Column(
            "execution_lease_expires_at",
            sa.DateTime(timezone=True),
            nullable=True,
        ),
    )
    op.add_column(
        "video_projects",
        sa.Column(
            "execution_attempt_no",
            sa.Integer(),
            nullable=False,
            server_default="0",
        ),
    )
    op.create_check_constraint(
        "ck_video_projects_execution_attempt_no",
        "video_projects",
        "execution_attempt_no >= 0",
    )

    op.create_table(
        "video_project_submit_attempts",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "project_id",
            UUID(as_uuid=True),
            sa.ForeignKey("video_projects.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("step_key", sa.String(length=64), nullable=False),
        sa.Column("operation", sa.String(length=16), nullable=False),
        sa.Column("input_digest", sa.String(length=64), nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("provider", sa.String(length=64), nullable=False),
        sa.Column("model", sa.String(length=128), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("external_task_id", sa.String(length=128), nullable=True),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("error_detail", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "operation IN ('video', 'image', 'tts')",
            name="ck_vpsa_operation",
        ),
        sa.CheckConstraint(
            "status IN ('attempting', 'accepted', 'rejected_not_charged', "
            "'unreconciled', 'reconciled_attached', 'reconciled_not_charged')",
            name="ck_vpsa_status",
        ),
        sa.CheckConstraint(
            "input_digest ~ '^[0-9a-f]{64}$'",
            name="ck_vpsa_input_digest",
        ),
        sa.CheckConstraint(
            "octet_length(idempotency_key) BETWEEN 1 AND 128",
            name="ck_vpsa_idempotency_key_size",
        ),
    )
    op.create_index(
        "ix_vpsa_project_step_created",
        "video_project_submit_attempts",
        ["project_id", "step_key", "created_at"],
    )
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

    op.create_table(
        "video_project_reconciliations",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "project_id",
            UUID(as_uuid=True),
            sa.ForeignKey("video_projects.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("step_key", sa.String(length=64), nullable=False),
        sa.Column("operation", sa.String(length=16), nullable=False),
        sa.Column(
            "attempt_id",
            UUID(as_uuid=True),
            sa.ForeignKey("video_project_submit_attempts.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column("legacy_attempt_sequence", sa.BigInteger(), nullable=True),
        sa.Column("resolution", sa.String(length=32), nullable=False),
        sa.Column("external_task_id", sa.String(length=128), nullable=True),
        sa.Column("operator", sa.String(length=128), nullable=False),
        sa.Column("evidence", sa.Text(), nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=True),
        sa.Column("request_digest", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "operation IN ('video', 'image', 'tts')",
            name="ck_vpr_operation",
        ),
        sa.CheckConstraint(
            "resolution IN ('attach_task_id', 'confirm_not_charged')",
            name="ck_vpr_resolution",
        ),
        sa.CheckConstraint(
            "(attempt_id IS NOT NULL AND legacy_attempt_sequence IS NULL) "
            "OR (attempt_id IS NULL AND legacy_attempt_sequence IS NOT NULL)",
            name="ck_vpr_target_xor",
        ),
        sa.CheckConstraint(
            "(resolution = 'attach_task_id' "
            " AND operation IN ('video', 'image') "
            " AND external_task_id IS NOT NULL "
            " AND octet_length(external_task_id) BETWEEN 1 AND 128) "
            "OR (resolution = 'confirm_not_charged' AND external_task_id IS NULL)",
            name="ck_vpr_attach_task_id",
        ),
        sa.CheckConstraint(
            "octet_length(operator) BETWEEN 1 AND 128",
            name="ck_vpr_operator_size",
        ),
        sa.CheckConstraint(
            "octet_length(evidence) BETWEEN 1 AND 4000",
            name="ck_vpr_evidence_size",
        ),
        sa.CheckConstraint(
            "request_digest ~ '^[0-9a-f]{64}$'",
            name="ck_vpr_request_digest",
        ),
    )
    op.create_index(
        "ix_vpr_project_created",
        "video_project_reconciliations",
        ["project_id", "created_at"],
    )
    op.execute(
        """
        CREATE UNIQUE INDEX uq_vpr_attempt_id
        ON video_project_reconciliations (attempt_id)
        WHERE attempt_id IS NOT NULL
        """
    )
    op.execute(
        """
        CREATE UNIQUE INDEX uq_vpr_legacy_seq
        ON video_project_reconciliations (project_id, legacy_attempt_sequence)
        WHERE legacy_attempt_sequence IS NOT NULL
        """
    )
    op.execute(
        """
        CREATE UNIQUE INDEX uq_vpr_project_idempotency
        ON video_project_reconciliations (project_id, idempotency_key)
        WHERE idempotency_key IS NOT NULL
        """
    )
    op.execute(
        """
        CREATE FUNCTION reject_video_project_reconciliation_mutation()
        RETURNS trigger AS $$
        BEGIN
            RAISE EXCEPTION 'video_project_reconciliations are append-only';
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER video_project_reconciliations_append_only
        BEFORE UPDATE OR DELETE ON video_project_reconciliations
        FOR EACH ROW EXECUTE FUNCTION reject_video_project_reconciliation_mutation();
        """
    )

    op.execute(
        """
        DO $$
        DECLARE
            vi_dup_count integer;
            vi_samples text;
            tts_dup_count integer;
            tts_samples text;
        BEGIN
            SELECT count(*),
                   string_agg(
                       format('project=%s event=%s step=%s attempt=%s cnt=%s',
                              project_id, event_type, step_key, attempt_key, cnt),
                       '; '
                   )
            INTO vi_dup_count, vi_samples
            FROM (
                SELECT project_id,
                       event_type,
                       payload->>'step' AS step_key,
                       COALESCE(payload->>'attempt_id', 'legacy') AS attempt_key,
                       count(*) AS cnt
                FROM video_project_events
                WHERE event_type IN (
                    'video.project.video_submit_attempted',
                    'video.project.image_submit_attempted'
                )
                GROUP BY project_id, event_type, payload->>'step',
                         COALESCE(payload->>'attempt_id', 'legacy')
                HAVING count(*) > 1
                LIMIT 5
            ) AS dups;

            IF vi_dup_count > 0 THEN
                RAISE EXCEPTION
                    'Migration 0020 aborted: found % duplicate video/image submit_attempted '
                    'group(s) in video_project_events (%). No historical rows were deleted or '
                    'modified. Inspect with: '
                    'SELECT project_id, event_type, payload->>''step'', '
                    'COALESCE(payload->>''attempt_id'', ''legacy''), count(*), array_agg(sequence) '
                    'FROM video_project_events '
                    'WHERE event_type IN (''video.project.video_submit_attempted'', '
                    '''video.project.image_submit_attempted'') '
                    'GROUP BY 1, 2, 3, 4 HAVING count(*) > 1; '
                    'Reconcile duplicate billing records with provider statements before retrying.',
                    vi_dup_count, vi_samples;
            END IF;

            SELECT count(*),
                   string_agg(
                       format('project=%s step=%s digest=%s attempt=%s cnt=%s',
                              project_id, step_key, digest_key, attempt_key, cnt),
                       '; '
                   )
            INTO tts_dup_count, tts_samples
            FROM (
                SELECT project_id,
                       payload->>'step' AS step_key,
                       COALESCE(payload->>'input_digest', '') AS digest_key,
                       COALESCE(payload->>'attempt_id', 'legacy') AS attempt_key,
                       count(*) AS cnt
                FROM video_project_events
                WHERE event_type = 'video.project.tts_submit_attempted'
                GROUP BY project_id,
                         payload->>'step',
                         COALESCE(payload->>'input_digest', ''),
                         COALESCE(payload->>'attempt_id', 'legacy')
                HAVING count(*) > 1
                LIMIT 5
            ) AS dups;

            IF tts_dup_count > 0 THEN
                RAISE EXCEPTION
                    'Migration 0020 aborted: found % duplicate tts submit_attempted '
                    'group(s) in video_project_events (%). No historical rows were deleted or '
                    'modified. Inspect with: '
                    'SELECT project_id, payload->>''step'', '
                    'COALESCE(payload->>''input_digest'', ''''), '
                    'COALESCE(payload->>''attempt_id'', ''legacy''), count(*), array_agg(sequence) '
                    'FROM video_project_events '
                    'WHERE event_type = ''video.project.tts_submit_attempted'' '
                    'GROUP BY 1, 2, 3, 4 HAVING count(*) > 1; '
                    'Reconcile duplicate billing records with provider statements before retrying.',
                    tts_dup_count, tts_samples;
            END IF;
        END $$;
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
    op.execute(
        """
        CREATE INDEX ix_vpe_project_type_step
        ON video_project_events (project_id, event_type, (payload->>'step'))
        """
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_vpe_project_type_step")
    op.execute("DROP INDEX IF EXISTS uq_vpe_tts_submit_attempted")
    op.execute("DROP INDEX IF EXISTS uq_vpe_video_image_submit_attempted")
    op.execute(
        "DROP TRIGGER IF EXISTS video_project_reconciliations_append_only "
        "ON video_project_reconciliations"
    )
    op.execute("DROP FUNCTION IF EXISTS reject_video_project_reconciliation_mutation()")
    op.execute("DROP INDEX IF EXISTS uq_vpr_project_idempotency")
    op.execute("DROP INDEX IF EXISTS uq_vpr_legacy_seq")
    op.execute("DROP INDEX IF EXISTS uq_vpr_attempt_id")
    op.drop_index(
        "ix_vpr_project_created",
        table_name="video_project_reconciliations",
    )
    op.drop_table("video_project_reconciliations")
    op.execute("DROP INDEX IF EXISTS uq_vpsa_active_tts")
    op.execute("DROP INDEX IF EXISTS uq_vpsa_active_video_image")
    op.drop_index(
        "ix_vpsa_project_step_created",
        table_name="video_project_submit_attempts",
    )
    op.drop_table("video_project_submit_attempts")
    op.drop_constraint(
        "ck_video_projects_execution_attempt_no",
        "video_projects",
        type_="check",
    )
    op.drop_column("video_projects", "execution_attempt_no")
    op.drop_column("video_projects", "execution_lease_expires_at")
    op.drop_column("video_projects", "execution_lease_token")
