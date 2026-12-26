"""Add tenant-scoped media_assets, asset_renditions, and media_asset_events tables.

Expand-only migration for M3-2 (TODO-P1-20 / PROD-019).
Note: Named 0031_media_asset_library to avoid colliding with M3-1's 0030_points_ledger_and_pricing.
Temporarily parented on 0029_tighten_sv_task_head_guard until M3-1/M3-5 merge into
sv/M3-integration, at which point down_revision will be reparented via git merge.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0031_media_asset_library"
down_revision: str | None = "0029_tighten_sv_task_head_guard"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SCENE_KEYS = (
    "'product_direct', 'brand_campaign', 'influencer_remix', "
    "'live_shoot_to_video', 'brand_vlog', 'fast_mode'"
)
_ASSET_KINDS = (
    "'keyframe_image', 'thumbnail_image', 'voiceover_audio', "
    "'subtitle_track', 'video_clip', 'final_video'"
)
_STEP_KEYS = (
    "'keyframe_images', 'thumbnail_images', 'tts_audio', "
    "'seedance_clips', 'assemble_final'"
)
_STORAGE_STATUSES = "'available', 'local_only_degraded', 'missing_artifact'"
_REVIEW_VERDICTS = "'pending', 'passed', 'rejected', 'needs_revision'"
_TECHNICAL_VERDICTS = "'pass', 'warn', 'fail'"
_HUMAN_DECISIONS = "'pass', 'revise', 'reject'"
_RIGHTS_STATUSES = "'unverified', 'authorized', 'restricted', 'expired', 'revoked'"
_RENDITION_ROLES = (
    "'original', 'preview_contact_sheet', 'subtitle_sidecar', 'proxy_thumbnail'"
)
_EVENT_TYPES = (
    "'registered', 'backfilled', 'review_synced', 'tags_updated', "
    "'rights_updated', 'title_updated', 'archived', 'unarchived', 'reused'"
)


def upgrade() -> None:
    op.create_table(
        "media_assets",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "tenant_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("tenants.id", ondelete="RESTRICT", name="fk_media_assets_tenant_id"),
            nullable=False,
        ),
        sa.Column("asset_kind", sa.String(length=32), nullable=False),
        sa.Column(
            "source_project_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "video_projects.id",
                ondelete="RESTRICT",
                name="fk_media_assets_source_project_id",
            ),
            nullable=False,
        ),
        sa.Column(
            "product_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "product_sources.id",
                ondelete="RESTRICT",
                name="fk_media_assets_product_id",
            ),
            nullable=True,
        ),
        sa.Column(
            "fact_snapshot_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "product_snapshots.id",
                ondelete="RESTRICT",
                name="fk_media_assets_fact_snapshot_id",
            ),
            nullable=True,
        ),
        sa.Column("scene_key", sa.String(length=48), nullable=False),
        sa.Column("step_key", sa.String(length=64), nullable=False),
        sa.Column("step_revision", sa.Integer(), nullable=False),
        sa.Column(
            "artifact_index",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column("provider", sa.String(length=64), nullable=True),
        sa.Column("model", sa.String(length=128), nullable=True),
        sa.Column("sha256", sa.String(length=64), nullable=True),
        sa.Column("size_bytes", sa.BigInteger(), nullable=True),
        sa.Column("mime_type", sa.String(length=128), nullable=False),
        sa.Column("duration_seconds", sa.Float(), nullable=True),
        sa.Column("width", sa.Integer(), nullable=True),
        sa.Column("height", sa.Integer(), nullable=True),
        sa.Column("has_audio", sa.Boolean(), nullable=True),
        sa.Column("object_key", sa.Text(), nullable=False),
        sa.Column(
            "storage_status",
            sa.String(length=32),
            nullable=False,
            server_default=sa.text("'available'"),
        ),
        sa.Column(
            "content_duplicate_of_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "media_assets.id",
                ondelete="RESTRICT",
                name="fk_media_assets_duplicate_of_id",
            ),
            nullable=True,
        ),
        sa.Column(
            "source_asset_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "media_assets.id",
                ondelete="RESTRICT",
                name="fk_media_assets_source_asset_id",
            ),
            nullable=True,
        ),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column(
            "tags",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column(
            "review_verdict",
            sa.String(length=24),
            nullable=False,
            server_default=sa.text("'pending'"),
        ),
        sa.Column("technical_verdict", sa.String(length=16), nullable=True),
        sa.Column("human_review_decision", sa.String(length=16), nullable=True),
        sa.Column("reviewed_by", sa.String(length=128), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "rights_status",
            sa.String(length=24),
            nullable=False,
            server_default=sa.text("'unverified'"),
        ),
        sa.Column("rights_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("rights_note", sa.Text(), nullable=True),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("archived_by", sa.String(length=128), nullable=True),
        sa.Column("created_by_user_id", sa.String(length=128), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(f"asset_kind IN ({_ASSET_KINDS})", name="ck_media_assets_kind"),
        sa.CheckConstraint(f"scene_key IN ({_SCENE_KEYS})", name="ck_media_assets_scene"),
        sa.CheckConstraint(f"step_key IN ({_STEP_KEYS})", name="ck_media_assets_step_key"),
        sa.CheckConstraint("step_revision >= 1", name="ck_media_assets_step_revision"),
        sa.CheckConstraint("artifact_index >= 0", name="ck_media_assets_artifact_index"),
        sa.CheckConstraint(
            f"storage_status IN ({_STORAGE_STATUSES})",
            name="ck_media_assets_storage_status",
        ),
        sa.CheckConstraint(
            "(storage_status = 'missing_artifact' "
            "AND (sha256 IS NULL OR sha256 ~ '^[0-9a-f]{64}$') "
            "AND (size_bytes IS NULL OR size_bytes >= 0)) "
            "OR (storage_status <> 'missing_artifact' "
            "AND sha256 IS NOT NULL AND sha256 ~ '^[0-9a-f]{64}$' "
            "AND size_bytes IS NOT NULL AND size_bytes > 0)",
            name="ck_media_assets_content_integrity",
        ),
        sa.CheckConstraint(
            "duration_seconds IS NULL OR duration_seconds >= 0",
            name="ck_media_assets_duration",
        ),
        sa.CheckConstraint("width IS NULL OR width > 0", name="ck_media_assets_width"),
        sa.CheckConstraint("height IS NULL OR height > 0", name="ck_media_assets_height"),
        sa.CheckConstraint(
            "content_duplicate_of_id IS NULL OR content_duplicate_of_id <> id",
            name="ck_media_assets_no_self_duplicate",
        ),
        sa.CheckConstraint(
            "octet_length(title) BETWEEN 1 AND 500",
            name="ck_media_assets_title_size",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(tags) = 'array'",
            name="ck_media_assets_tags_array",
        ),
        sa.CheckConstraint(
            f"review_verdict IN ({_REVIEW_VERDICTS})",
            name="ck_media_assets_review_verdict",
        ),
        sa.CheckConstraint(
            f"technical_verdict IS NULL OR technical_verdict IN ({_TECHNICAL_VERDICTS})",
            name="ck_media_assets_technical_verdict",
        ),
        sa.CheckConstraint(
            f"human_review_decision IS NULL OR human_review_decision IN ({_HUMAN_DECISIONS})",
            name="ck_media_assets_human_decision",
        ),
        sa.CheckConstraint(
            f"rights_status IN ({_RIGHTS_STATUSES})",
            name="ck_media_assets_rights_status",
        ),
        sa.CheckConstraint(
            "rights_note IS NULL OR octet_length(rights_note) <= 1000",
            name="ck_media_assets_rights_note_size",
        ),
        sa.UniqueConstraint(
            "source_project_id",
            "step_key",
            "step_revision",
            "asset_kind",
            "artifact_index",
            name="uq_media_assets_project_step_rev_idx",
        ),
    )

    op.create_index(
        "ix_media_assets_tenant_created",
        "media_assets",
        ["tenant_id", "created_at", "id"],
    )
    op.create_index(
        "ix_media_assets_tenant_product_created",
        "media_assets",
        ["tenant_id", "product_id", "created_at", "id"],
    )
    op.create_index(
        "ix_media_assets_tenant_scene_created",
        "media_assets",
        ["tenant_id", "scene_key", "created_at", "id"],
    )
    op.create_index(
        "ix_media_assets_tenant_review_created",
        "media_assets",
        ["tenant_id", "review_verdict", "created_at", "id"],
    )
    op.create_index(
        "ix_media_assets_tenant_rights_created",
        "media_assets",
        ["tenant_id", "rights_status", "rights_expires_at", "created_at", "id"],
    )
    op.create_index(
        "ix_media_assets_tenant_kind_created",
        "media_assets",
        ["tenant_id", "asset_kind", "created_at", "id"],
    )
    op.create_index(
        "ix_media_assets_tenant_sha256",
        "media_assets",
        ["tenant_id", "sha256"],
    )
    op.create_index(
        "ix_media_assets_tags_gin",
        "media_assets",
        ["tags"],
        postgresql_using="gin",
    )

    op.create_table(
        "asset_renditions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "asset_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "media_assets.id",
                ondelete="RESTRICT",
                name="fk_asset_renditions_asset_id",
            ),
            nullable=False,
        ),
        sa.Column("rendition_role", sa.String(length=32), nullable=False),
        sa.Column("object_key", sa.Text(), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=True),
        sa.Column("size_bytes", sa.BigInteger(), nullable=True),
        sa.Column("mime_type", sa.String(length=128), nullable=False),
        sa.Column(
            "storage_status",
            sa.String(length=32),
            nullable=False,
            server_default=sa.text("'available'"),
        ),
        sa.Column("duration_seconds", sa.Float(), nullable=True),
        sa.Column("width", sa.Integer(), nullable=True),
        sa.Column("height", sa.Integer(), nullable=True),
        sa.Column("video_codec", sa.String(length=32), nullable=True),
        sa.Column("has_audio", sa.Boolean(), nullable=True),
        sa.Column(
            "is_primary",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            f"rendition_role IN ({_RENDITION_ROLES})",
            name="ck_asset_renditions_role",
        ),
        sa.CheckConstraint(
            f"storage_status IN ({_STORAGE_STATUSES})",
            name="ck_asset_renditions_storage_status",
        ),
        sa.CheckConstraint(
            "sha256 IS NULL OR sha256 ~ '^[0-9a-f]{64}$'",
            name="ck_asset_renditions_sha256",
        ),
        sa.CheckConstraint(
            "size_bytes IS NULL OR size_bytes >= 0",
            name="ck_asset_renditions_size_bytes",
        ),
        sa.UniqueConstraint(
            "asset_id",
            "rendition_role",
            name="uq_asset_renditions_asset_role",
        ),
    )
    op.create_index(
        "uq_asset_renditions_primary",
        "asset_renditions",
        ["asset_id"],
        unique=True,
        postgresql_where=sa.text("is_primary = true"),
    )
    op.create_index(
        "ix_asset_renditions_asset_created",
        "asset_renditions",
        ["asset_id", "created_at"],
    )

    op.create_table(
        "media_asset_events",
        sa.Column("sequence", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column(
            "asset_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "media_assets.id",
                ondelete="RESTRICT",
                name="fk_media_asset_events_asset_id",
            ),
            nullable=False,
        ),
        sa.Column("event_type", sa.String(length=32), nullable=False),
        sa.Column("actor_id", sa.String(length=128), nullable=True),
        sa.Column(
            "payload",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            f"event_type IN ({_EVENT_TYPES})",
            name="ck_media_asset_events_type",
        ),
    )
    op.create_index(
        "ix_media_asset_events_asset_sequence",
        "media_asset_events",
        ["asset_id", "sequence"],
    )

    op.execute(
        """
        CREATE FUNCTION prevent_media_asset_immutable_mutation()
        RETURNS trigger
        LANGUAGE plpgsql
        AS $$
        BEGIN
            IF TG_OP = 'DELETE' THEN
                RAISE EXCEPTION 'media_assets rows cannot be physically deleted; use soft archive';
            END IF;
            IF NEW.id IS DISTINCT FROM OLD.id
                OR NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
                OR NEW.asset_kind IS DISTINCT FROM OLD.asset_kind
                OR NEW.source_project_id IS DISTINCT FROM OLD.source_project_id
                OR NEW.product_id IS DISTINCT FROM OLD.product_id
                OR NEW.fact_snapshot_id IS DISTINCT FROM OLD.fact_snapshot_id
                OR NEW.scene_key IS DISTINCT FROM OLD.scene_key
                OR NEW.step_key IS DISTINCT FROM OLD.step_key
                OR NEW.step_revision IS DISTINCT FROM OLD.step_revision
                OR NEW.artifact_index IS DISTINCT FROM OLD.artifact_index
                OR NEW.sha256 IS DISTINCT FROM OLD.sha256
                OR NEW.size_bytes IS DISTINCT FROM OLD.size_bytes
                OR NEW.mime_type IS DISTINCT FROM OLD.mime_type
                OR NEW.object_key IS DISTINCT FROM OLD.object_key
                OR NEW.content_duplicate_of_id IS DISTINCT FROM OLD.content_duplicate_of_id
                OR NEW.source_asset_id IS DISTINCT FROM OLD.source_asset_id
                OR NEW.created_at IS DISTINCT FROM OLD.created_at
            THEN
                RAISE EXCEPTION 'immutable media_assets provenance/content columns cannot be modified';
            END IF;
            RETURN NEW;
        END;
        $$;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_media_assets_immutable_fields
        BEFORE UPDATE OR DELETE ON media_assets
        FOR EACH ROW
        EXECUTE FUNCTION prevent_media_asset_immutable_mutation();
        """
    )

    op.execute(
        """
        CREATE FUNCTION prevent_media_asset_event_mutation()
        RETURNS trigger
        LANGUAGE plpgsql
        AS $$
        BEGIN
            RAISE EXCEPTION 'media_asset_events is append-only and cannot be modified or deleted';
        END;
        $$;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_media_asset_events_immutable
        BEFORE UPDATE OR DELETE ON media_asset_events
        FOR EACH ROW
        EXECUTE FUNCTION prevent_media_asset_event_mutation();
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_media_asset_events_immutable ON media_asset_events;")
    op.execute("DROP FUNCTION IF EXISTS prevent_media_asset_event_mutation();")
    op.execute("DROP TRIGGER IF EXISTS trg_media_assets_immutable_fields ON media_assets;")
    op.execute("DROP FUNCTION IF EXISTS prevent_media_asset_immutable_mutation();")
    op.drop_index("ix_media_asset_events_asset_sequence", table_name="media_asset_events")
    op.drop_table("media_asset_events")
    op.drop_index("ix_asset_renditions_asset_created", table_name="asset_renditions")
    op.drop_index("uq_asset_renditions_primary", table_name="asset_renditions")
    op.drop_table("asset_renditions")
    op.drop_index("ix_media_assets_tags_gin", table_name="media_assets")
    op.drop_index("ix_media_assets_tenant_sha256", table_name="media_assets")
    op.drop_index("ix_media_assets_tenant_kind_created", table_name="media_assets")
    op.drop_index("ix_media_assets_tenant_rights_created", table_name="media_assets")
    op.drop_index("ix_media_assets_tenant_review_created", table_name="media_assets")
    op.drop_index("ix_media_assets_tenant_scene_created", table_name="media_assets")
    op.drop_index("ix_media_assets_tenant_product_created", table_name="media_assets")
    op.drop_index("ix_media_assets_tenant_created", table_name="media_assets")
    op.drop_table("media_assets")
