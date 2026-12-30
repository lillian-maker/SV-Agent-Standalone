"""Avatar/voice licensing tables, append-only audit/translations, shot kinds, and billing ops (B9 / AD-12).

Revision ID: 0041_avatar_licensing_dubbing
Revises: 0040_batch_aspect_quotas
Create Date: 2026-12-29 20:50:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0041_avatar_licensing_dubbing"
down_revision = "0040_batch_aspect_quotas"
branch_labels = None
depends_on = None

_NEW_OPERATIONS = ("avatar_video", "lip_sync", "dubbing_tts", "translation")
_PLE_OPS_0040 = "'text', 'image', 'video', 'tts', 'aspect_reframe'"
_PLE_OPS_0041 = (
    "'text', 'image', 'video', 'tts', 'aspect_reframe', "
    "'avatar_video', 'lip_sync', 'dubbing_tts', 'translation'"
)
_SUBMIT_OPS_0040 = "'video', 'image', 'tts', 'text'"
_SUBMIT_OPS_0041 = (
    "'video', 'image', 'tts', 'text', "
    "'avatar_video', 'lip_sync', 'dubbing_tts', 'translation'"
)


def _talent_columns(include_tenant_id: bool) -> list[sa.Column[object]]:
    cols: list[sa.Column[object]] = [
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
    ]
    if include_tenant_id:
        cols.append(sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False))
    cols.extend(
        [
            sa.Column("asset_code", sa.String(64), nullable=False),
            sa.Column("subject_type", sa.String(24), nullable=False),
            sa.Column("source_kind", sa.String(32), nullable=False),
            sa.Column("provider_catalog_ref", sa.String(128), nullable=False),
            sa.Column("display_label", sa.String(128), nullable=False),
            sa.Column(
                "supported_locales",
                postgresql.JSONB(),
                nullable=False,
                server_default=sa.text("'[]'::jsonb"),
            ),
            sa.Column(
                "allowed_shot_kinds",
                postgresql.JSONB(),
                nullable=False,
                server_default=sa.text("'[]'::jsonb"),
            ),
            sa.Column(
                "allowed_uses",
                postgresql.JSONB(),
                nullable=False,
                server_default=sa.text("'[\"commercial_ad\",\"ecommerce_product\"]'::jsonb"),
            ),
            sa.Column(
                "allowed_regions",
                postgresql.JSONB(),
                nullable=False,
                server_default=sa.text("'[]'::jsonb"),
            ),
            sa.Column(
                "excluded_regions",
                postgresql.JSONB(),
                nullable=False,
                server_default=sa.text("'[]'::jsonb"),
            ),
            sa.Column(
                "rights_status",
                sa.String(24),
                nullable=False,
                server_default=sa.text("'unverified'"),
            ),
            sa.Column("rights_effective_from", sa.DateTime(timezone=True), nullable=False),
            sa.Column("rights_expires_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("consent_proof_ref", sa.String(128), nullable=True),
            sa.Column("consent_policy_version", sa.String(32), nullable=False),
            sa.Column("consent_method", sa.String(32), nullable=False),
            sa.Column(
                "consent_subject_matches_footage",
                sa.Boolean(),
                nullable=False,
                server_default=sa.text("false"),
            ),
            sa.Column(
                "review_status",
                sa.String(24),
                nullable=False,
                server_default=sa.text("'pending'"),
            ),
            sa.Column(
                "actor_age_verified_adult",
                sa.Boolean(),
                nullable=False,
                server_default=sa.text("false"),
            ),
            sa.Column(
                "ai_disclosure_required",
                sa.Boolean(),
                nullable=False,
                server_default=sa.text("true"),
            ),
            sa.Column("created_by", sa.String(128), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        ]
    )
    return cols


def upgrade() -> None:
    # 1. Global platform-licensed avatar/voice catalog (no tenant_id; read-only for tenants).
    op.create_table(
        "platform_licensed_talent_assets",
        *_talent_columns(include_tenant_id=False),
        sa.UniqueConstraint("asset_code", name="uq_plta_asset_code"),
        sa.CheckConstraint(
            "subject_type IN ('avatar_likeness', 'voice')", name="ck_plta_subject_type"
        ),
        sa.CheckConstraint(
            "source_kind IN ('platform_stock_licensed', 'vendor_consented_actor', 'tenant_verified_upload')",
            name="ck_plta_source_kind",
        ),
        sa.CheckConstraint(
            "rights_status IN ('unverified', 'authorized', 'restricted', 'expired', 'revoked')",
            name="ck_plta_rights_status",
        ),
        sa.CheckConstraint(
            "consent_method IN ('subject_live_recording', 'vendor_hosted_consent', 'written_and_oral')",
            name="ck_plta_consent_method",
        ),
        sa.CheckConstraint(
            "review_status IN ('pending', 'approved', 'rejected')", name="ck_plta_review_status"
        ),
    )
    op.create_index(
        "ix_plta_subject_review_rights",
        "platform_licensed_talent_assets",
        ["subject_type", "review_status", "rights_status"],
    )

    # 2. Direct tenant-owned talent license table (strict tenant isolation; upload disabled in B9).
    op.create_table(
        "tenant_licensed_talent_assets",
        *_talent_columns(include_tenant_id=True),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], ondelete="RESTRICT", name="fk_tlta_tenant_id"
        ),
        sa.UniqueConstraint("tenant_id", "asset_code", name="uq_tlta_tenant_asset_code"),
        sa.CheckConstraint(
            "subject_type IN ('avatar_likeness', 'voice')", name="ck_tlta_subject_type"
        ),
        sa.CheckConstraint(
            "source_kind IN ('platform_stock_licensed', 'vendor_consented_actor', 'tenant_verified_upload')",
            name="ck_tlta_source_kind",
        ),
        sa.CheckConstraint(
            "rights_status IN ('unverified', 'authorized', 'restricted', 'expired', 'revoked')",
            name="ck_tlta_rights_status",
        ),
        sa.CheckConstraint(
            "consent_method IN ('subject_live_recording', 'vendor_hosted_consent', 'written_and_oral')",
            name="ck_tlta_consent_method",
        ),
        sa.CheckConstraint(
            "review_status IN ('pending', 'approved', 'rejected')", name="ck_tlta_review_status"
        ),
    )
    op.create_index(
        "ix_tlta_tenant_subject_review",
        "tenant_licensed_talent_assets",
        ["tenant_id", "subject_type", "review_status", "rights_status"],
    )

    # 3. Append-only governance audit table for talent licenses & AI disclosure opt-outs.
    op.create_table(
        "talent_license_audit_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("owner_scope", sa.String(16), nullable=False),
        sa.Column("asset_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("action", sa.String(64), nullable=False),
        sa.Column("outcome", sa.String(32), nullable=False),
        sa.Column("reason_code", sa.String(64), nullable=True),
        sa.Column("actor_id", sa.String(128), nullable=False),
        sa.Column("actor_channel", sa.String(32), nullable=False),
        sa.Column(
            "details",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], ondelete="RESTRICT", name="fk_tlae_tenant_id"
        ),
        sa.CheckConstraint("owner_scope IN ('platform', 'tenant')", name="ck_tlae_owner_scope"),
    )
    op.create_index(
        "ix_tlae_asset_created",
        "talent_license_audit_events",
        ["asset_id", sa.text("created_at DESC")],
    )
    op.create_index(
        "ix_tlae_tenant_created",
        "talent_license_audit_events",
        ["tenant_id", sa.text("created_at DESC")],
    )

    # 4. Append-only localized product fact translations.
    op.create_table(
        "product_fact_translations",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("fact_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("snapshot_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("locale", sa.String(16), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("source_claim_sha256", sa.String(64), nullable=False),
        sa.Column("translated_claim", sa.Text(), nullable=False),
        sa.Column(
            "status", sa.String(16), nullable=False, server_default=sa.text("'proposed'")
        ),
        sa.Column("origin", sa.String(24), nullable=False),
        sa.Column("translated_by", sa.String(128), nullable=False),
        sa.Column("confirmed_by", sa.String(128), nullable=True),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["fact_id"], ["product_facts.id"], ondelete="RESTRICT", name="fk_pft_fact_id"
        ),
        sa.ForeignKeyConstraint(
            ["snapshot_id"],
            ["product_snapshots.id"],
            ondelete="RESTRICT",
            name="fk_pft_snapshot_id",
        ),
        sa.UniqueConstraint("fact_id", "locale", "version", name="uq_pft_fact_locale_version"),
        sa.CheckConstraint("version >= 1", name="ck_pft_version_positive"),
        sa.CheckConstraint(
            "status IN ('proposed', 'confirmed', 'rejected', 'locked')", name="ck_pft_status"
        ),
        sa.CheckConstraint(
            "origin IN ('machine_draft', 'human_entered', 'human_edited')", name="ck_pft_origin"
        ),
        sa.CheckConstraint(
            "source_claim_sha256 ~ '^[0-9a-f]{64}$'", name="ck_pft_source_claim_sha256"
        ),
    )
    op.create_index(
        "ix_pft_snapshot_locale", "product_fact_translations", ["snapshot_id", "locale"]
    )

    # Append-only triggers (PostgreSQL).
    op.execute(
        """
        CREATE OR REPLACE FUNCTION sv_forbid_b9_append_only_mutation()
        RETURNS TRIGGER AS $$
        BEGIN
            RAISE EXCEPTION 'Table % is append-only; UPDATE and DELETE are forbidden', TG_TABLE_NAME;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_tlae_append_only
        BEFORE UPDATE OR DELETE ON talent_license_audit_events
        FOR EACH ROW EXECUTE FUNCTION sv_forbid_b9_append_only_mutation();
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_pft_append_only
        BEFORE UPDATE OR DELETE ON product_fact_translations
        FOR EACH ROW EXECUTE FUNCTION sv_forbid_b9_append_only_mutation();
        """
    )

    # 5. Extend video_project_shots & video_project_shot_versions with ShotKind & licensing refs.
    for tbl, pfx in (
        ("video_project_shots", "ck_vps"),
        ("video_project_shot_versions", "ck_vpsv"),
    ):
        op.add_column(
            tbl,
            sa.Column(
                "shot_kind",
                sa.String(32),
                nullable=False,
                server_default=sa.text("'standard_gen'"),
            ),
        )
        op.add_column(tbl, sa.Column("avatar_asset_id", postgresql.UUID(as_uuid=True), nullable=True))
        op.add_column(tbl, sa.Column("avatar_owner_scope", sa.String(16), nullable=True))
        op.add_column(tbl, sa.Column("voice_asset_id", postgresql.UUID(as_uuid=True), nullable=True))
        op.add_column(tbl, sa.Column("voice_owner_scope", sa.String(16), nullable=True))
        op.add_column(
            tbl,
            sa.Column(
                "locale",
                sa.String(16),
                nullable=False,
                server_default=sa.text("'zh-CN'"),
            ),
        )
        op.add_column(tbl, sa.Column("target_region", sa.String(16), nullable=True))
        op.add_column(
            tbl,
            sa.Column(
                "lip_sync_enabled",
                sa.Boolean(),
                nullable=False,
                server_default=sa.text("false"),
            ),
        )
        op.create_check_constraint(
            f"{pfx}_shot_kind",
            tbl,
            "shot_kind IN ('standard_gen', 'avatar_talking_head', 'product_holding_live')",
        )
        op.create_check_constraint(
            f"{pfx}_avatar_owner_scope",
            tbl,
            "avatar_owner_scope IS NULL OR avatar_owner_scope IN ('platform', 'tenant')",
        )
        op.create_check_constraint(
            f"{pfx}_voice_owner_scope",
            tbl,
            "voice_owner_scope IS NULL OR voice_owner_scope IN ('platform', 'tenant')",
        )

    op.add_column(
        "video_project_shot_versions",
        sa.Column("lip_sync_storage_path", sa.Text(), nullable=True),
    )
    op.add_column(
        "video_project_shot_versions",
        sa.Column("lip_sync_sha256", sa.String(64), nullable=True),
    )

    # 6. Optional ai_disclosure JSONB column on video_delivery_envelopes.
    op.add_column(
        "video_delivery_envelopes",
        sa.Column("ai_disclosure", postgresql.JSONB(), nullable=True),
    )

    # 7. Expand operation CHECK constraints (expand before tighten).
    op.drop_constraint("ck_ple_operation", "points_ledger_entries", type_="check")
    op.create_check_constraint(
        "ck_ple_operation", "points_ledger_entries", f"operation IN ({_PLE_OPS_0041})"
    )
    op.drop_constraint("ck_vpsa_operation", "video_project_submit_attempts", type_="check")
    op.create_check_constraint(
        "ck_vpsa_operation", "video_project_submit_attempts", f"operation IN ({_SUBMIT_OPS_0041})"
    )
    op.drop_constraint("ck_vpr_operation", "video_project_reconciliations", type_="check")
    op.create_check_constraint(
        "ck_vpr_operation", "video_project_reconciliations", f"operation IN ({_SUBMIT_OPS_0041})"
    )


def downgrade() -> None:
    bind = op.get_bind()

    # Correction #7: refuse downgrade if ANY ledger/submit/reconciliation row uses B9 ops,
    # OR if ANY of the 4 B9 compliance/translation tables contain rows.
    for tbl in (
        "points_ledger_entries",
        "video_project_submit_attempts",
        "video_project_reconciliations",
    ):
        cnt = bind.execute(
            sa.text(
                f"SELECT COUNT(*) FROM {tbl} "
                "WHERE operation IN ('avatar_video', 'lip_sync', 'dubbing_tts', 'translation')"
            )
        ).scalar_one()
        if cnt > 0:
            raise RuntimeError(
                f"Refusing downgrade 0041->0040: {tbl} contains {cnt} B9 operation rows "
                f"({', '.join(_NEW_OPERATIONS)})."
            )

    for tbl in (
        "platform_licensed_talent_assets",
        "tenant_licensed_talent_assets",
        "talent_license_audit_events",
        "product_fact_translations",
    ):
        cnt = bind.execute(sa.text(f"SELECT COUNT(*) FROM {tbl}")).scalar_one()
        if cnt > 0:
            raise RuntimeError(
                f"Refusing downgrade 0041->0040: {tbl} contains {cnt} rows; "
                "compliance/audit/translation records must never be silently dropped."
            )

    op.drop_constraint("ck_vpr_operation", "video_project_reconciliations", type_="check")
    op.create_check_constraint(
        "ck_vpr_operation", "video_project_reconciliations", f"operation IN ({_SUBMIT_OPS_0040})"
    )
    op.drop_constraint("ck_vpsa_operation", "video_project_submit_attempts", type_="check")
    op.create_check_constraint(
        "ck_vpsa_operation", "video_project_submit_attempts", f"operation IN ({_SUBMIT_OPS_0040})"
    )
    op.drop_constraint("ck_ple_operation", "points_ledger_entries", type_="check")
    op.create_check_constraint(
        "ck_ple_operation", "points_ledger_entries", f"operation IN ({_PLE_OPS_0040})"
    )

    op.drop_column("video_delivery_envelopes", "ai_disclosure")
    op.drop_column("video_project_shot_versions", "lip_sync_sha256")
    op.drop_column("video_project_shot_versions", "lip_sync_storage_path")

    for tbl, pfx in (
        ("video_project_shot_versions", "ck_vpsv"),
        ("video_project_shots", "ck_vps"),
    ):
        op.drop_constraint(f"{pfx}_voice_owner_scope", tbl, type_="check")
        op.drop_constraint(f"{pfx}_avatar_owner_scope", tbl, type_="check")
        op.drop_constraint(f"{pfx}_shot_kind", tbl, type_="check")
        op.drop_column(tbl, "lip_sync_enabled")
        op.drop_column(tbl, "target_region")
        op.drop_column(tbl, "locale")
        op.drop_column(tbl, "voice_owner_scope")
        op.drop_column(tbl, "voice_asset_id")
        op.drop_column(tbl, "avatar_owner_scope")
        op.drop_column(tbl, "avatar_asset_id")
        op.drop_column(tbl, "shot_kind")

    op.execute("DROP TRIGGER IF EXISTS trg_pft_append_only ON product_fact_translations")
    op.execute("DROP TRIGGER IF EXISTS trg_tlae_append_only ON talent_license_audit_events")
    op.execute("DROP FUNCTION IF EXISTS sv_forbid_b9_append_only_mutation()")

    op.drop_index("ix_pft_snapshot_locale", table_name="product_fact_translations")
    op.drop_table("product_fact_translations")

    op.drop_index("ix_tlae_tenant_created", table_name="talent_license_audit_events")
    op.drop_index("ix_tlae_asset_created", table_name="talent_license_audit_events")
    op.drop_table("talent_license_audit_events")

    op.drop_index("ix_tlta_tenant_subject_review", table_name="tenant_licensed_talent_assets")
    op.drop_table("tenant_licensed_talent_assets")

    op.drop_index("ix_plta_subject_review_rights", table_name="platform_licensed_talent_assets")
    op.drop_table("platform_licensed_talent_assets")
