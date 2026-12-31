from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.adapters.db.base import Base

_SCENE_KEYS = (
    "'product_direct', 'brand_campaign', 'influencer_remix', "
    "'live_shoot_to_video', 'brand_vlog', 'fast_mode'"
)
_STATUSES = "'draft', 'running', 'awaiting_approval', 'completed', 'failed', 'cancelled'"


class VideoProjectRecord(Base):
    __tablename__ = "video_projects"
    __table_args__ = (
        CheckConstraint(f"scene_key IN ({_SCENE_KEYS})", name="ck_video_projects_scene"),
        CheckConstraint(f"status IN ({_STATUSES})", name="ck_video_projects_status"),
        CheckConstraint("current_step_index >= 0", name="ck_video_projects_step_index"),
        CheckConstraint("revision >= 1", name="ck_video_projects_revision"),
        CheckConstraint(
            "octet_length(title) BETWEEN 1 AND 500",
            name="ck_video_projects_title_size",
        ),
        CheckConstraint(
            "execution_attempt_no >= 0",
            name="ck_video_projects_execution_attempt_no",
        ),
        CheckConstraint(
            "fact_binding_mode IN ('bound', 'exempt', 'legacy_unbound')",
            name="ck_video_projects_fact_binding_mode",
        ),
        CheckConstraint(
            "jsonb_typeof(selected_fact_ids) = 'array' AND jsonb_typeof(excluded_fact_ids) = 'array'",
            name="ck_video_projects_fact_ids_arrays",
        ),
        CheckConstraint(
            "(fact_binding_mode = 'bound' AND product_id IS NOT NULL "
            "AND fact_snapshot_id IS NOT NULL AND jsonb_array_length(selected_fact_ids) >= 1) "
            "OR (fact_binding_mode IN ('exempt', 'legacy_unbound') "
            "AND product_id IS NULL AND fact_snapshot_id IS NULL)",
            name="ck_video_projects_fact_binding_consistency",
        ),
        CheckConstraint(
            "(source_storyboard_version_id IS NULL AND source_script_version_id IS NULL) "
            "OR (source_storyboard_version_id IS NOT NULL "
            "AND source_script_version_id IS NOT NULL AND fact_binding_mode = 'bound')",
            name="ck_video_projects_storyboard_binding",
        ),
        CheckConstraint(
            "target_duration_seconds IS NULL OR target_duration_seconds IN (15, 30)",
            name="ck_video_projects_target_duration",
        ),
        CheckConstraint(
            "latest_stream_event_seq >= 0",
            name="ck_video_projects_stream_event_seq",
        ),
        Index("ix_video_projects_tenant_created", "tenant_id", "created_at"),
        Index(
            "ix_video_projects_tenant_status_created",
            "tenant_id",
            "status",
            "created_at",
        ),
        Index("ix_video_projects_tenant_snapshot", "tenant_id", "fact_snapshot_id"),
        Index(
            "ix_video_projects_storyboard_version",
            "source_storyboard_version_id",
            postgresql_where=text("source_storyboard_version_id IS NOT NULL"),
        ),
        Index(
            "ix_video_projects_tenant_updated_id",
            "tenant_id",
            text("updated_at DESC"),
            text("id DESC"),
        ),
        Index(
            "ix_video_projects_batch_id",
            "batch_id",
            postgresql_where=text("batch_id IS NOT NULL"),
        ),
        Index(
            "ix_video_projects_parent_project_id",
            "parent_project_id",
            postgresql_where=text("parent_project_id IS NOT NULL"),
        ),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT", name="fk_video_projects_tenant_id"),
        nullable=False,
    )
    product_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("product_sources.id", ondelete="RESTRICT", name="fk_video_projects_product_id"),
        nullable=True,
    )
    fact_snapshot_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey(
            "product_snapshots.id",
            ondelete="RESTRICT",
            name="fk_video_projects_fact_snapshot_id",
        ),
        nullable=True,
    )
    fact_binding_mode: Mapped[str] = mapped_column(
        String(24),
        nullable=False,
        server_default=text("'legacy_unbound'"),
    )
    selected_fact_ids: Mapped[list[str]] = mapped_column(
        JSONB,
        nullable=False,
        server_default=text("'[]'::jsonb"),
    )
    excluded_fact_ids: Mapped[list[str]] = mapped_column(
        JSONB,
        nullable=False,
        server_default=text("'[]'::jsonb"),
    )
    scene_key: Mapped[str] = mapped_column(String(48), nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    brief: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    steps: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False)
    current_step_index: Mapped[int] = mapped_column(Integer, nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    execution_lease_token: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), nullable=True
    )
    execution_lease_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    execution_attempt_no: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    created_by_user_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    source_storyboard_version_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey(
            "storyboard_versions.id",
            ondelete="RESTRICT",
            name="fk_video_projects_storyboard_version_id",
        ),
        nullable=True,
    )
    source_script_version_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey(
            "script_versions.id",
            ondelete="RESTRICT",
            name="fk_video_projects_script_version_id",
        ),
        nullable=True,
    )
    target_duration_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    latest_stream_event_seq: Mapped[int] = mapped_column(
        BigInteger, nullable=False, server_default=text("0")
    )
    cancel_requested_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    cancelled_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    assembly_stale: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    review_stale: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    archived_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    context_pointers: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    sell_price_card_version: Mapped[str | None] = mapped_column(
        String(64), nullable=True
    )
    batch_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("video_batches.id", ondelete="RESTRICT", name="fk_video_projects_batch_id"),
        nullable=True,
    )
    parent_project_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("video_projects.id", ondelete="RESTRICT", name="fk_video_projects_parent_id"),
        nullable=True,
    )
    derivation_kind: Mapped[str | None] = mapped_column(String(32), nullable=True)
    derivation_mode: Mapped[str | None] = mapped_column(String(32), nullable=True)
    crop_anchor: Mapped[str | None] = mapped_column(String(16), nullable=True)
    variant_label: Mapped[str | None] = mapped_column(String(128), nullable=True)
    variant_spec: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class VideoProjectAssetRecord(Base):
    __tablename__ = "video_project_assets"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('source_video', 'live_footage')",
            name="ck_video_project_assets_kind",
        ),
        CheckConstraint(
            "octet_length(sha256) = 64",
            name="ck_video_project_assets_sha256",
        ),
        CheckConstraint("size_bytes > 0", name="ck_video_project_assets_size"),
        UniqueConstraint(
            "project_id",
            "kind",
            "sha256",
            name="uq_video_project_assets_project_kind_sha",
        ),
        Index(
            "ix_video_project_assets_project_created",
            "project_id",
            "created_at",
        ),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    project_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("video_projects.id", ondelete="RESTRICT"),
        nullable=False,
    )
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    storage_path: Mapped[str] = mapped_column(Text, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    mime_type: Mapped[str] = mapped_column(String(128), nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    duration_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    width: Mapped[int | None] = mapped_column(Integer, nullable=True)
    height: Mapped[int | None] = mapped_column(Integer, nullable=True)
    video_codec: Mapped[str | None] = mapped_column(String(32), nullable=True)
    has_audio: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class VideoProjectEventRecord(Base):
    __tablename__ = "video_project_events"
    __table_args__ = (
        Index(
            "ix_video_project_events_project_sequence",
            "project_id",
            "sequence",
        ),
        Index(
            "ix_vpe_project_type_step",
            "project_id",
            "event_type",
            text("(payload->>'step')"),
        ),
        Index(
            "uq_vpe_tts_submit_attempted",
            "project_id",
            text("(payload->>'step')"),
            text("COALESCE(payload->>'input_digest', '')"),
            text("COALESCE(payload->>'shot_version_id', 'project')"),
            text("COALESCE(payload->>'attempt_id', 'legacy')"),
            unique=True,
            postgresql_where=text("event_type = 'video.project.tts_submit_attempted'"),
        ),
        Index(
            "uq_vpe_video_image_submit_attempted",
            "project_id",
            "event_type",
            text("(payload->>'step')"),
            text("COALESCE(payload->>'shot_version_id', 'project')"),
            text("COALESCE(payload->>'attempt_id', 'legacy')"),
            unique=True,
            postgresql_where=text(
                "event_type IN ('video.project.video_submit_attempted', "
                "'video.project.image_submit_attempted')"
            ),
        ),
    )

    sequence: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    project_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("video_projects.id", ondelete="RESTRICT"),
        nullable=False,
    )
    event_type: Mapped[str] = mapped_column(String(48), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class VideoProjectSubmitAttemptRecord(Base):
    __tablename__ = "video_project_submit_attempts"
    __table_args__ = (
        CheckConstraint(
            "operation IN ('video', 'image', 'tts', 'text', "
            "'avatar_video', 'lip_sync', 'dubbing_tts', 'translation')",
            name="ck_vpsa_operation",
        ),
        CheckConstraint(
            "status IN ('attempting', 'accepted', 'rejected_not_charged', "
            "'unreconciled', 'reconciled_attached', 'reconciled_not_charged', "
            "'reconciled_charged')",
            name="ck_vpsa_status",
        ),
        CheckConstraint(
            "input_digest ~ '^[0-9a-f]{64}$'",
            name="ck_vpsa_input_digest",
        ),
        CheckConstraint(
            "octet_length(idempotency_key) BETWEEN 1 AND 128",
            name="ck_vpsa_idempotency_key_size",
        ),
        CheckConstraint(
            "(shot_id IS NULL) = (shot_version_id IS NULL)",
            name="ck_vpsa_shot_pair",
        ),
        Index(
            "ix_vpsa_project_step_created",
            "project_id",
            "step_key",
            "created_at",
        ),
        Index(
            "ix_vpsa_shot_version",
            "shot_version_id",
            postgresql_where=text("shot_version_id IS NOT NULL"),
        ),
        Index(
            "uq_vpsa_active_video_image",
            "project_id",
            "step_key",
            "operation",
            text("COALESCE(shot_version_id, '00000000-0000-0000-0000-000000000000'::uuid)"),
            unique=True,
            postgresql_where=text(
                "operation IN ('video', 'image') AND status IN ('attempting', 'unreconciled')"
            ),
        ),
        Index(
            "uq_vpsa_active_tts",
            "project_id",
            "step_key",
            "input_digest",
            text("COALESCE(shot_version_id, '00000000-0000-0000-0000-000000000000'::uuid)"),
            unique=True,
            postgresql_where=text(
                "operation = 'tts' AND status IN ('attempting', 'unreconciled')"
            ),
        ),
        Index(
            "uq_vpsa_active_text",
            "project_id",
            "step_key",
            "input_digest",
            text("COALESCE(shot_version_id, '00000000-0000-0000-0000-000000000000'::uuid)"),
            unique=True,
            postgresql_where=text(
                "operation = 'text' AND status IN ('attempting', 'unreconciled')"
            ),
        ),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    project_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("video_projects.id", ondelete="RESTRICT"),
        nullable=False,
    )
    shot_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("video_project_shots.id", ondelete="RESTRICT", name="fk_vpsa_shot_id"),
        nullable=True,
    )
    shot_version_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey(
            "video_project_shot_versions.id",
            ondelete="RESTRICT",
            name="fk_vpsa_shot_version_id",
        ),
        nullable=True,
    )
    step_key: Mapped[str] = mapped_column(String(64), nullable=False)
    operation: Mapped[str] = mapped_column(String(16), nullable=False)
    input_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    provider: Mapped[str] = mapped_column(String(64), nullable=False)
    model: Mapped[str] = mapped_column(String(128), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    external_task_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class VideoProjectReconciliationRecord(Base):
    __tablename__ = "video_project_reconciliations"
    __table_args__ = (
        CheckConstraint(
            "operation IN ('video', 'image', 'tts', 'text', "
            "'avatar_video', 'lip_sync', 'dubbing_tts', 'translation')",
            name="ck_vpr_operation",
        ),
        CheckConstraint(
            "resolution IN ('attach_task_id', 'confirm_not_charged', 'confirm_charged')",
            name="ck_vpr_resolution",
        ),
        CheckConstraint(
            "(attempt_id IS NOT NULL AND legacy_attempt_sequence IS NULL) "
            "OR (attempt_id IS NULL AND legacy_attempt_sequence IS NOT NULL)",
            name="ck_vpr_target_xor",
        ),
        CheckConstraint(
            "(resolution = 'attach_task_id' "
            " AND operation IN ('video', 'image') "
            " AND external_task_id IS NOT NULL "
            " AND octet_length(external_task_id) BETWEEN 1 AND 128) "
            "OR (resolution IN ('confirm_not_charged', 'confirm_charged') "
            " AND external_task_id IS NULL)",
            name="ck_vpr_attach_task_id",
        ),
        CheckConstraint(
            "octet_length(operator) BETWEEN 1 AND 128",
            name="ck_vpr_operator_size",
        ),
        CheckConstraint(
            "octet_length(evidence) BETWEEN 1 AND 4000",
            name="ck_vpr_evidence_size",
        ),
        CheckConstraint(
            "request_digest ~ '^[0-9a-f]{64}$'",
            name="ck_vpr_request_digest",
        ),
        Index(
            "ix_vpr_project_created",
            "project_id",
            "created_at",
        ),
        Index(
            "uq_vpr_attempt_id",
            "attempt_id",
            unique=True,
            postgresql_where=text("attempt_id IS NOT NULL"),
        ),
        Index(
            "uq_vpr_legacy_seq",
            "project_id",
            "legacy_attempt_sequence",
            unique=True,
            postgresql_where=text("legacy_attempt_sequence IS NOT NULL"),
        ),
        Index(
            "uq_vpr_project_idempotency",
            "project_id",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
        ),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    project_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("video_projects.id", ondelete="RESTRICT"),
        nullable=False,
    )
    step_key: Mapped[str] = mapped_column(String(64), nullable=False)
    operation: Mapped[str] = mapped_column(String(16), nullable=False)
    attempt_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("video_project_submit_attempts.id", ondelete="RESTRICT"),
        nullable=True,
    )
    legacy_attempt_sequence: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    resolution: Mapped[str] = mapped_column(String(32), nullable=False)
    external_task_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    operator: Mapped[str] = mapped_column(String(128), nullable=False)
    evidence: Mapped[str] = mapped_column(Text, nullable=False)
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    request_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class VideoProjectOutboxEventRecord(Base):
    __tablename__ = "video_project_outbox_events"
    __table_args__ = (
        CheckConstraint(
            "event_type IN ('video_project.step.dispatch.v1', 'video_project.shot.dispatch.v1')",
            name="ck_vpoe_type",
        ),
        CheckConstraint(
            "(shot_id IS NULL) = (shot_version_id IS NULL)",
            name="ck_vpoe_shot_pair",
        ),
        CheckConstraint("project_revision >= 1", name="ck_vpoe_project_revision"),
        CheckConstraint("dispatch_seq >= 0", name="ck_vpoe_dispatch_seq"),
        CheckConstraint(
            "delivery_state IN ('pending', 'leased', 'published', 'dead')",
            name="ck_vpoe_delivery_state",
        ),
        CheckConstraint("delivery_attempt_count >= 0", name="ck_vpoe_attempt_count"),
        CheckConstraint("manual_retry_count >= 0", name="ck_vpoe_manual_retry_count"),
        CheckConstraint(
            "(delivery_state = 'pending' AND lease_token IS NULL "
            "AND lease_expires_at IS NULL AND published_at IS NULL "
            "AND dead_letter_code IS NULL AND dead_lettered_at IS NULL) "
            "OR (delivery_state = 'leased' AND lease_token IS NOT NULL "
            "AND lease_expires_at IS NOT NULL AND published_at IS NULL "
            "AND dead_letter_code IS NULL AND dead_lettered_at IS NULL) "
            "OR (delivery_state = 'published' AND lease_token IS NULL "
            "AND lease_expires_at IS NULL AND published_at IS NOT NULL "
            "AND dead_letter_code IS NULL AND dead_lettered_at IS NULL) "
            "OR (delivery_state = 'dead' AND lease_token IS NULL "
            "AND lease_expires_at IS NULL AND published_at IS NULL "
            "AND dead_letter_code IS NOT NULL AND dead_lettered_at IS NOT NULL)",
            name="ck_vpoe_delivery_fields",
        ),
        UniqueConstraint(
            "project_id",
            "project_revision",
            "dispatch_seq",
            name="uq_vpoe_project_rev_seq",
        ),
        Index(
            "ix_vpoe_due",
            "delivery_state",
            "available_at",
            "id",
        ),
        Index(
            "ix_vpoe_project_created",
            "project_id",
            "created_at",
        ),
        Index("ix_vpoe_tenant_id", "tenant_id"),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey(
            "tenants.id",
            ondelete="RESTRICT",
            name="fk_video_project_outbox_events_tenant_id",
        ),
        nullable=False,
    )
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    project_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("video_projects.id", ondelete="RESTRICT"),
        nullable=False,
    )
    shot_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("video_project_shots.id", ondelete="RESTRICT", name="fk_vpoe_shot_id"),
        nullable=True,
    )
    shot_version_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey(
            "video_project_shot_versions.id",
            ondelete="RESTRICT",
            name="fk_vpoe_shot_version_id",
        ),
        nullable=True,
    )
    step_key: Mapped[str] = mapped_column(String(64), nullable=False)
    project_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    dispatch_seq: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    task_name: Mapped[str] = mapped_column(String(128), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    payload_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    delivery_state: Mapped[str] = mapped_column(String(16), nullable=False)
    delivery_attempt_count: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    delivery_cycle_started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    manual_retry_count: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    last_manual_retry_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    lease_token: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    dead_letter_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    dead_lettered_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    last_error_detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    queue_name: Mapped[str] = mapped_column(
        String(32), nullable=False, server_default=text("'video_interactive'")
    )
    deferred_by_fairness_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    fairness_defer_count: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class WorkerDeadLetterRecord(Base):
    __tablename__ = "worker_dead_letters"
    __table_args__ = (
        CheckConstraint(
            "entity_type IN ('job', 'video_project', 'viral_replication_job')",
            name="ck_wdl_entity_type",
        ),
        CheckConstraint("retries >= 0", name="ck_wdl_retries"),
        Index(
            "ix_wdl_entity_created",
            "entity_type",
            "entity_id",
            "dead_lettered_at",
        ),
        Index(
            "ix_wdl_task_created",
            "task_name",
            "dead_lettered_at",
        ),
        Index("ix_wdl_tenant_id", "tenant_id"),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT", name="fk_worker_dead_letters_tenant_id"),
        nullable=False,
    )
    task_name: Mapped[str] = mapped_column(String(128), nullable=False)
    entity_type: Mapped[str] = mapped_column(String(32), nullable=False)
    entity_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    celery_task_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    retries: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    error_code: Mapped[str] = mapped_column(String(64), nullable=False)
    error_detail: Mapped[str] = mapped_column(Text, nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    dead_lettered_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
