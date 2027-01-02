"""Seller-facing Web Studio API routes (B3 / AD-4 / ADR 0021).

All routes are registered in ROUTE_AUTH_POLICIES as _WEB_ONLY (web session Cookie +
dual CSRF checks on mutations) and return strictly seller-sanitized payloads (no
provider, model, task_id, cost, or internal storage path fields).
"""

from __future__ import annotations

import logging
import math
from collections.abc import Sequence
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request, status
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select, tuple_
from sqlalchemy import update as sa_update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.connectors.import_errors import classify_import_error
from app.adapters.connectors.ssrf import SourceFetchBlocked, SsrfGuard
from app.adapters.db.delivery_envelope_repository import DeliveryEnvelopeRepository
from app.adapters.db.media_asset_models import AssetRenditionRecord, MediaAssetRecord
from app.adapters.db.media_asset_repository import MediaAssetRepository
from app.adapters.db.models import (
    ProductFactRecord,
    ProductSnapshotRecord,
    ProductSourceRecord,
    ScriptGenerationRecord,
    ScriptVersionRecord,
    StoryboardVersionRecord,
)
from app.adapters.db.points_ledger_repository import PointsLedgerRepository
from app.adapters.db.session import get_db_session
from app.adapters.db.video_project_models import VideoProjectRecord
from app.adapters.db.video_project_outbox_repository import VideoProjectOutboxRepository
from app.adapters.db.video_project_repository import VideoProjectRepository
from app.adapters.db.video_shot_models import (
    VideoProjectShotRecord,
    VideoProjectShotVersionRecord,
)
from app.adapters.db.video_shot_repository import VideoShotRepository
from app.adapters.storage.object_store import DualWriteObjectStore, build_object_store
from app.api.account_context import AccountContextDependency
from app.api.problems import ApiProblem
from app.api.routes.product_imports import get_ssrf_guard
from app.api.routes.studio_avatar_dubbing import AiDisclosureOutput
from app.application.budget_overrides import (
    BudgetOverrideError,
    apply_budget_override,
)
from app.application.direct_uploads import (
    IMAGE_MIME_TYPES,
    VIDEO_MIME_TYPES,
    DirectUploadError,
    require_verified_uploads,
)
from app.application.media_assets import MediaAssetService
from app.application.outbox import (
    VIDEO_PROJECT_TASK_NAME,
    publish_job_outbox,
    publish_video_project_outbox,
)
from app.application.points_ledger import ArtifactWaivedNotDeliverableError
from app.application.products import (
    FactCommand,
    FactStateConflictError,
    ProductNotFoundError,
    ProductService,
    ProductView,
)
from app.application.studio_credits import (
    PriceSpecNotFoundError,
    estimate_studio_credits_with_balance,
)
from app.application.studio_idempotency import (
    StudioIdempotencyConflictError,
    lookup_idempotency_record,
    store_idempotency_record,
)
from app.application.studio_intents import StudioIntentError, submit_creation_intent
from app.application.studio_limits import (
    BUCKET_STUDIO_HIGH_COST,
    BUCKET_STUDIO_WRITE,
    RateLimitExceededError,
    enforce_concurrent_project_limit,
    enforce_tenant_rate_limit_committed,
)
from app.application.video_projects import VideoProjectNotFound, VideoProjectRunner
from app.application.video_shots import (
    ShotCreateInput as ServiceShotCreateInput,
)
from app.application.video_shots import (
    ShotUpdateInput as ServiceShotUpdateInput,
)
from app.application.video_shots import (
    StoryboardNotFoundError,
    StoryboardProjectCreateCommand,
    VideoShotService,
    active_queued_shot_ids,
)
from app.domain.products.entities import FactStatus, ProductFact
from app.domain.sage_contracts.error_codes import (
    GENERIC_SHOT_USER_MESSAGE,
    seller_user_message,
)
from app.domain.studio.cursors import (
    StudioCursorInvalidError,
    decode_cursor,
    encode_cursor,
)
from app.domain.video.context_pointers import (
    ContextPointerValidationError,
    validate_context_pointers,
)
from app.domain.video.media_assets import (
    MediaAssetError,
    MediaAssetKind,
    MediaAssetNotFoundError,
    MediaAssetReuseRole,
    MediaAssetReviewNotPassedError,
    MediaAssetRightsBlockedError,
    default_reuse_role_for_kind,
    resolve_media_asset_availability,
)
from app.domain.video.projects import (
    FactBindingMode,
    FactBindingRequired,
    FactSelectionInvalid,
    FactSnapshotMismatch,
    FactSnapshotNotReady,
    InvalidVideoProjectTransition,
    ProjectCancelledError,
    VideoProject,
    VideoProjectRevisionConflict,
    VideoProjectStatus,
    VideoStepStatus,
)
from app.domain.video.scenes import GateKey, SceneKey, StepKey
from app.domain.video.shots import (
    FactBindingInvalidError,
    FactNotConfirmedError,
    LegacyProjectReadOnlyError,
    ShotConcurrencyLimitError,
    ShotDomainError,
    ShotDurationInvalidError,
    ShotDurationSumMismatchError,
    ShotLimitExceededError,
    ShotNotFoundError,
    ShotOrderInvalidError,
    ShotReconcileRequiredError,
    ShotsIncompleteError,
    ShotStatus,
    ShotSubmitActiveError,
    StoryboardBindingMismatchError,
    StoryboardNotApprovedError,
    StoryboardStaleError,
    TransitionType,
    VideoShot,
    VoiceoverTooLongError,
    derive_studio_project_status,
    project_legacy_single_clip_shot,
    studio_gate_key,
)
from app.domain.video.stream_events import (
    EVENT_GATE_DECIDED,
    EVENT_PROJECT_CREATED,
    build_gate_decided_payload,
    build_project_created_payload,
)
from app.settings import settings
from app.worker.tasks import dispatch_job, dispatch_video_project_step

LOGGER = logging.getLogger(__name__)
router = APIRouter(tags=["studio"])
SessionDependency = Annotated[AsyncSession, Depends(get_db_session)]

AspectRatioLiteral = Literal["9:16", "16:9", "1:1"]
GateKeyLiteral = Literal["script", "keyframes", "clips", "final"]
TransitionLiteral = Literal["none", "fade", "dissolve", "wipe_left", "slide_left"]


def _utc_iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _cursor_iso(dt: datetime) -> str:
    """Full microsecond-precision ISO timestamp for stable keyset pagination cursors."""
    return dt.astimezone(UTC).isoformat()


def _parse_cursor_dt(raw: str) -> datetime:
    try:
        return datetime.fromisoformat(raw)
    except ValueError as exc:
        raise StudioCursorInvalidError("Invalid cursor timestamp.") from exc


def _object_store(output_root: Path) -> DualWriteObjectStore:
    return build_object_store(
        output_root,
        bucket=settings.cos_bucket,
        region=settings.cos_region,
        secret_id=(
            settings.cos_secret_id.get_secret_value()
            if settings.cos_secret_id is not None
            else ""
        ),
        secret_key=(
            settings.cos_secret_key.get_secret_value()
            if settings.cos_secret_key is not None
            else ""
        ),
        prefix=settings.cos_prefix,
        legacy_read_prefixes=settings.parsed_cos_legacy_read_prefixes(),
        default_presign_ttl_seconds=settings.cos_presign_ttl_seconds,
        endpoint_url=settings.cos_endpoint_url,
    )


def _raise_rate_limit(exc: RateLimitExceededError) -> ApiProblem:
    return ApiProblem(
        status=429,
        code=exc.code,
        title="Rate limit exceeded",
        detail=exc.detail,
        headers={"Retry-After": str(exc.retry_after_seconds)},
    )


def _shot_domain_problem(exc: Exception) -> ApiProblem:
    if isinstance(exc, (ShotNotFoundError, StoryboardNotFoundError, VideoProjectNotFound)):
        code = getattr(exc, "code", "SHOT_NOT_FOUND")
        return ApiProblem(status=404, code=code, title="Not found", detail=str(exc))
    if isinstance(exc, ShotConcurrencyLimitError):
        return ApiProblem(
            status=429,
            code=exc.code,
            title="Shot concurrency limit reached",
            detail=str(exc),
            headers={"Retry-After": "10"},
        )
    if isinstance(
        exc,
        (
            ShotSubmitActiveError,
            ShotReconcileRequiredError,
            ProjectCancelledError,
            LegacyProjectReadOnlyError,
            StoryboardNotApprovedError,
            StoryboardStaleError,
            StoryboardBindingMismatchError,
            ShotsIncompleteError,
            InvalidVideoProjectTransition,
            VideoProjectRevisionConflict,
        ),
    ):
        return ApiProblem(status=409, code=exc.code, title="Conflict", detail=str(exc))
    if isinstance(
        exc,
        (
            ShotDurationInvalidError,
            ShotDurationSumMismatchError,
            ShotLimitExceededError,
            ShotOrderInvalidError,
            VoiceoverTooLongError,
            FactNotConfirmedError,
            FactBindingInvalidError,
            ShotDomainError,
        ),
    ):
        return ApiProblem(status=422, code=exc.code, title="Invalid request", detail=str(exc))
    if isinstance(exc, (InvalidVideoProjectTransition, VideoProjectRevisionConflict)):
        return ApiProblem(status=409, code=exc.code, title="Conflict", detail=str(exc))
    return ApiProblem(status=422, code="SHOT_DOMAIN_ERROR", title="Invalid request", detail=str(exc))


# =========================================================================
# Pydantic Schemas (matching docs/product/studio/api-contract.openapi.yaml)
# =========================================================================


class CreationIntentInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    intent_kind: Literal["product_url", "product_media", "idea_text", "reference_video"]
    product_url: str | None = None
    idea_text: str | None = Field(default=None, max_length=2000)
    upload_ids: list[UUID] = Field(default_factory=list)
    target_duration_seconds: Literal[15, 30]
    aspect_ratio: AspectRatioLiteral
    fast_mode: bool = False


class CreationIntentOutput(BaseModel):
    product_id: UUID | None
    project_id: UUID | None
    replication_job_id: UUID | None = None
    import_job_id: UUID | None
    next_step: Literal[
        "confirm_facts",
        "review_storyboard",
        "workspace",
        "viral_replication_setup",
    ]
    next_actions: list[Literal["confirm_rights_declaration", "select_product"]] = Field(
        default_factory=list
    )
    proposed_fact_count: int
    estimated_credits: int
    provisional: bool


class StudioFactCreateInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    claim_type: str = Field(min_length=1, max_length=64)
    claim: str = Field(min_length=1, max_length=500)
    evidence_excerpt: str = Field(min_length=1, max_length=1000)


class FactReferencedProjectItem(BaseModel):
    project_id: UUID
    title: str


class StudioFactOutput(BaseModel):
    id: UUID
    claim_type: str
    claim: str
    evidence_kind: str
    evidence_excerpt: str
    status: str
    referenced_project_count: int = 0
    referenced_projects: list[FactReferencedProjectItem] = Field(default_factory=list)
    updated_at: str


class StudioProductSummary(BaseModel):
    product_id: UUID
    title: str
    thumbnail_url: str | None
    fact_counts: dict[str, int]
    updated_at: str


class StudioProductPage(BaseModel):
    items: list[StudioProductSummary]
    next_cursor: str | None
    has_more: bool


class ManualProductCreateInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=300)
    description: str | None = Field(default=None, max_length=5000)
    upload_ids: list[UUID] = Field(default_factory=list)
    facts: list[StudioFactCreateInput] = Field(default_factory=list)


class ProductDetailOutput(BaseModel):
    product_id: UUID
    title: str
    description: str | None
    images: list[str]
    facts: list[StudioFactOutput]
    updated_at: str


class FactBatchStatusInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    fact_ids: list[UUID] = Field(min_length=1, max_length=50)
    status: FactStatus


class FactBatchStatusOutput(BaseModel):
    updated_count: int
    impacted_project_ids: list[UUID]


class EcosystemContextPointersModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tenant_id: UUID | None = None
    scope_id: str | None = None
    matter_id: str | None = None
    case_id: str | None = None
    metric_version: str | None = None


class StudioProjectSummary(BaseModel):
    id: UUID
    title: str
    status: str
    thumbnail_url: str | None
    target_duration_seconds: int
    aspect_ratio: str
    shot_count: int
    completed_shot_count: int
    credits_used: int
    provisional: bool
    product_title: str | None = None
    fast_mode: bool = False
    is_archived: bool = False
    parent_project_id: UUID | None = None
    derivation_kind: Literal["aspect_ratio", "multilingual_dub"] | None = None
    error_code: str | None = None
    updated_at: str


class StudioProjectPage(BaseModel):
    items: list[StudioProjectSummary]
    next_cursor: str | None
    has_more: bool


class StudioProjectCreateInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=300)
    product_id: UUID | None = None
    storyboard_id: UUID | None = None
    source_draft_project_id: UUID | None = None
    target_duration_seconds: Literal[15, 30]
    aspect_ratio: AspectRatioLiteral
    fast_mode: bool = False
    reused_asset_ids: list[UUID] = Field(default_factory=list, max_length=4)
    context_pointers: EcosystemContextPointersModel | None = None


class GateStateSummary(BaseModel):
    gate_key: GateKeyLiteral
    status: Literal["pending", "awaiting_decision", "approved", "revise", "rejected"]
    updated_at: str | None


class StudioProjectDetailOutput(BaseModel):
    id: UUID
    title: str
    status: str
    target_duration_seconds: int
    aspect_ratio: str
    storyboard_id: UUID | None
    latest_storyboard_job_id: UUID | None = None
    latest_storyboard_id: UUID | None = None
    promoted_to_project_id: UUID | None = None
    product_id: UUID | None = None
    product_title: str | None = None
    fast_mode: bool = False
    is_archived: bool = False
    parent_project_id: UUID | None = None
    derivation_kind: Literal["aspect_ratio", "multilingual_dub"] | None = None
    language: str = "zh-CN"
    source_locale: str | None = None
    ai_disclosure: AiDisclosureOutput | None = None
    is_legacy_single_clip: bool
    gates: list[GateStateSummary]
    credits_reserved: int
    credits_settled: int
    credits_released: int
    provisional: bool
    latest_event_sequence: int
    final_video_url: str | None
    delivery_envelope_ready: bool
    context_pointers: EcosystemContextPointersModel
    error_code: str | None = None
    created_at: str
    updated_at: str


class ProjectCancelOutput(BaseModel):
    project_id: UUID
    status: str
    completed_shot_ids: list[UUID]
    cancelled_shot_ids: list[UUID]
    reconciling_shot_ids: list[UUID]
    credits_released_total: int | None


class BudgetOverrideInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    confirmed: bool
    additional_video_seconds: int = Field(default=0, ge=0)
    additional_credits: int = Field(default=0, ge=0)
    additional_paid_submits: int = Field(default=0, ge=0)
    reason: str = Field(min_length=1, max_length=500)


class BudgetOverrideOutput(BaseModel):
    override_id: UUID
    project_id: UUID
    max_video_seconds: float
    max_credits: int
    max_paid_submits: int
    estimated_additional_credits: int
    provisional: bool
    created_at: str


class ShotBoundFactItem(BaseModel):
    fact_id: UUID
    claim: str
    status: str


class ShotOutput(BaseModel):
    id: UUID
    position: int
    visual_prompt: str
    voiceover_text: str
    caption_text: str
    duration_seconds: int
    transition_type: TransitionLiteral
    bound_fact_ids: list[UUID]
    bound_facts: list[ShotBoundFactItem] = Field(default_factory=list)
    status: str
    current_version: int
    keyframe_url: str | None
    clip_url: str | None
    credits_used: int
    invalidated_downstream: bool
    latest_error_code: str | None = None
    latest_user_message: str | None = None
    shot_kind: Literal["standard_gen", "avatar_talking_head", "product_holding_live"] = (
        "standard_gen"
    )
    avatar_asset_id: UUID | None = None
    avatar_owner_scope: Literal["platform", "tenant"] | None = None
    voice_asset_id: UUID | None = None
    voice_owner_scope: Literal["platform", "tenant"] | None = None
    locale: str | None = "zh-CN"
    target_region: str | None = None
    lip_sync_enabled: bool = False
    updated_at: str


class ShotListOutput(BaseModel):
    project_id: UUID
    total_duration_seconds: int
    is_legacy_single_clip: bool
    items: list[ShotOutput]


class ShotCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    position: int | None = Field(default=None, ge=1)
    visual_prompt: str = Field(min_length=1, max_length=1000)
    voiceover_text: str = Field(default="", max_length=500)
    caption_text: str = Field(default="", max_length=500)
    duration_seconds: int = Field(ge=1, le=15)
    transition_type: TransitionLiteral = "none"
    bound_fact_ids: list[UUID] = Field(default_factory=list)
    shot_kind: Literal["standard_gen", "avatar_talking_head", "product_holding_live"] = (
        "standard_gen"
    )
    avatar_asset_id: UUID | None = None
    avatar_owner_scope: Literal["platform", "tenant"] | None = None
    voice_asset_id: UUID | None = None
    voice_owner_scope: Literal["platform", "tenant"] | None = None
    locale: str = Field(default="zh-CN", max_length=16)
    target_region: str | None = Field(default=None, max_length=16)
    lip_sync_enabled: bool = False


class ShotUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    visual_prompt: str | None = Field(default=None, min_length=1, max_length=1000)
    voiceover_text: str | None = Field(default=None, max_length=500)
    caption_text: str | None = Field(default=None, max_length=500)
    duration_seconds: int | None = Field(default=None, ge=1, le=15)
    transition_type: TransitionLiteral | None = None
    bound_fact_ids: list[UUID] | None = None
    shot_kind: Literal["standard_gen", "avatar_talking_head", "product_holding_live"] | None = None
    avatar_asset_id: UUID | None = None
    avatar_owner_scope: Literal["platform", "tenant"] | None = None
    voice_asset_id: UUID | None = None
    voice_owner_scope: Literal["platform", "tenant"] | None = None
    locale: str | None = Field(default=None, max_length=16)
    target_region: str | None = Field(default=None, max_length=16)
    lip_sync_enabled: bool | None = None


class ShotOrderInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    shot_ids: list[UUID] = Field(min_length=1)


class ShotRegenerateInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str | None = Field(default=None, max_length=500)


class ShotDispatchOutput(BaseModel):
    project_id: UUID
    shot_id: UUID
    version: int
    status: str
    credits_reserved: int | None
    provisional: bool
    shot_kind: Literal["standard_gen", "avatar_talking_head", "product_holding_live"] = (
        "standard_gen"
    )
    avatar_asset_id: UUID | None = None
    avatar_owner_scope: Literal["platform", "tenant"] | None = None
    voice_asset_id: UUID | None = None
    voice_owner_scope: Literal["platform", "tenant"] | None = None
    locale: str | None = "zh-CN"
    target_region: str | None = None
    lip_sync_enabled: bool = False


class BatchShotDispatchOutput(BaseModel):
    project_id: UUID
    dispatched: list[ShotDispatchOutput]
    queued_shot_ids: list[UUID] = Field(default_factory=list)
    total_credits_reserved: int | None
    provisional: bool


class ShotVersionOutput(BaseModel):
    version: int
    status: str
    clip_url: str | None
    keyframe_url: str | None
    credits_charged: int
    error_code: str | None
    created_at: str


class ShotVersionPage(BaseModel):
    items: list[ShotVersionOutput]
    next_cursor: str | None
    has_more: bool


class GateDecisionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: Literal["approved", "revise", "rejected"]
    rationale: str | None = Field(default=None, max_length=2000)


class AssembleInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    transition_type: TransitionLiteral | None = None
    voice_id: str | None = Field(default=None, max_length=64)
    enable_background_music: bool = True


class AssembleDispatchOutput(BaseModel):
    project_id: UUID
    status: str
    credits_reserved: int | None
    provisional: bool


class StudioMediaAssetItem(BaseModel):
    id: UUID
    title: str
    asset_kind: str
    source_project_id: UUID
    source_project_title: str | None = None
    duration_seconds: float | None
    mime_type: str
    file_url: str
    thumbnail_url: str | None = None
    aspect_ratio: str | None = None
    downloadable: bool
    download_block_reason: str | None = None
    reusable: bool
    reuse_block_reason: str | None = None
    tags: list[str]
    created_at: str


class StudioMediaAssetDetail(StudioMediaAssetItem):
    content_hash: str | None
    known_unknowns: list[str]


class StudioMediaAssetPage(BaseModel):
    items: list[StudioMediaAssetItem]
    next_cursor: str | None
    has_more: bool


class AssetReuseInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=300)
    target_duration_seconds: Literal[15, 30]
    aspect_ratio: AspectRatioLiteral


class CreditEstimateShotSpecInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    duration_seconds: int = Field(ge=1, le=15)
    shot_kind: Literal["standard_gen", "avatar_talking_head", "product_holding_live"] = (
        "standard_gen"
    )
    lip_sync_enabled: bool = False


class CreditEstimateInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scope: Literal["project", "shots"] = "project"
    target_duration_seconds: Literal[15, 30]
    aspect_ratio: AspectRatioLiteral
    shot_count: int = Field(ge=1, le=20)
    quality_tier: Literal["standard", "high"] = "standard"
    include_voiceover: bool = True
    shot_durations: list[int] | None = Field(default=None, min_length=1, max_length=12)
    shot_specs: list[CreditEstimateShotSpecInput] | None = Field(
        default=None, min_length=1, max_length=12
    )


class CreditEstimateBreakdownItem(BaseModel):
    item_key: str
    label: str
    credits: int


class CreditEstimateOutput(BaseModel):
    estimated_credits: int
    breakdown: list[CreditEstimateBreakdownItem]
    price_card_version: str
    provisional: bool
    available_credits: int | None
    sufficient_balance: bool | None


class StudioOptionItem(BaseModel):
    key: str
    label: str


class StudioVoiceItem(BaseModel):
    id: str
    label: str
    language: str


class StudioUploadLimitsOutput(BaseModel):
    image_max_bytes: int
    video_max_bytes: int
    image_mime_types: list[str]
    video_mime_types: list[str]


class StudioFeatureFlagsOutput(BaseModel):
    reference_video_intent: bool
    viral_replication: bool
    batch_variants: bool
    multi_aspect_ratio: bool
    avatar_dubbing: bool
    ticket_auth: bool


class StudioLinksOutput(BaseModel):
    billing_manage_url: str | None
    help_url: str | None
    terms_url: str | None
    privacy_url: str | None


class StudioMetadataOutput(BaseModel):
    durations_seconds: list[int]
    aspect_ratios: list[AspectRatioLiteral]
    quality_tiers: list[StudioOptionItem]
    transitions: list[StudioOptionItem]
    voices: list[StudioVoiceItem]
    upload_limits: StudioUploadLimitsOutput
    feature_flags: StudioFeatureFlagsOutput
    links: StudioLinksOutput


# =========================================================================
# Projection helpers (strictly seller-sanitized)
# =========================================================================


_GENERIC_SHOT_USER_MESSAGE = GENERIC_SHOT_USER_MESSAGE


def _derive_fast_mode(project: VideoProject) -> bool:
    if project.scene is SceneKey.FAST_MODE:
        return True
    if isinstance(project.brief, dict):
        return bool(
            project.brief.get("fast_mode") is True
            or project.brief.get("skip_script_gate") is True
        )
    return False


def _shot_error_user_message(error_code: str | None) -> str | None:
    if not error_code:
        return None
    return seller_user_message(error_code, default=_GENERIC_SHOT_USER_MESSAGE)


async def _resolve_product_titles(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    projects: Sequence[VideoProject],
) -> dict[UUID, str]:
    snapshot_ids = {p.fact_snapshot_id for p in projects if p.fact_snapshot_id is not None}
    titles_by_snap: dict[UUID, str] = {}
    if snapshot_ids:
        rows = await session.execute(
            select(ProductSnapshotRecord.id, ProductSnapshotRecord.title)
            .join(ProductSourceRecord, ProductSourceRecord.id == ProductSnapshotRecord.source_id)
            .where(
                ProductSourceRecord.tenant_id == tenant_id,
                ProductSnapshotRecord.id.in_(snapshot_ids),
            )
        )
        for snap_id, title in rows.all():
            titles_by_snap[snap_id] = str(title)

    missing_product_ids = {
        p.product_id
        for p in projects
        if p.product_id is not None
        and (p.fact_snapshot_id is None or p.fact_snapshot_id not in titles_by_snap)
    }
    titles_by_product: dict[UUID, str] = {}
    if missing_product_ids:
        rows = await session.execute(
            select(ProductSnapshotRecord.source_id, ProductSnapshotRecord.title)
            .join(ProductSourceRecord, ProductSourceRecord.id == ProductSnapshotRecord.source_id)
            .where(
                ProductSourceRecord.tenant_id == tenant_id,
                ProductSnapshotRecord.source_id.in_(missing_product_ids),
            )
            .order_by(
                ProductSnapshotRecord.source_id.asc(),
                ProductSnapshotRecord.created_at.desc(),
                ProductSnapshotRecord.id.desc(),
            )
        )
        for prod_id, title in rows.all():
            titles_by_product.setdefault(prod_id, str(title))

    resolved: dict[UUID, str] = {}
    for p in projects:
        if p.fact_snapshot_id is not None and p.fact_snapshot_id in titles_by_snap:
            resolved[p.id] = titles_by_snap[p.fact_snapshot_id]
        elif p.product_id is not None and p.product_id in titles_by_product:
            resolved[p.id] = titles_by_product[p.product_id]
    return resolved


async def _load_fact_project_references(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    product_id: UUID,
    fact_ids: Sequence[UUID],
) -> dict[UUID, tuple[int, list[FactReferencedProjectItem]]]:
    if not fact_ids:
        return {}
    fact_id_str_map = {str(fid): fid for fid in fact_ids}
    refs_by_fact: dict[UUID, dict[UUID, tuple[datetime, UUID, str]]] = {
        fid: {} for fid in fact_ids
    }

    proj_rows = (
        await session.execute(
            select(
                VideoProjectRecord.id,
                VideoProjectRecord.title,
                VideoProjectRecord.updated_at,
                VideoProjectRecord.selected_fact_ids,
            ).where(
                VideoProjectRecord.tenant_id == tenant_id,
                VideoProjectRecord.product_id == product_id,
            )
        )
    ).all()
    for pid, title, updated_at, selected_ids in proj_rows:
        for raw_fid in (selected_ids or []):
            fid = fact_id_str_map.get(str(raw_fid))
            if fid is not None:
                refs_by_fact[fid][pid] = (updated_at, pid, str(title))

    shot_rows = (
        await session.execute(
            select(
                VideoProjectRecord.id,
                VideoProjectRecord.title,
                VideoProjectRecord.updated_at,
                VideoProjectShotRecord.bound_fact_ids,
            )
            .join(VideoProjectRecord, VideoProjectRecord.id == VideoProjectShotRecord.project_id)
            .where(
                VideoProjectRecord.tenant_id == tenant_id,
                VideoProjectShotRecord.archived_at.is_(None),
            )
        )
    ).all()
    for pid, title, updated_at, bound_ids in shot_rows:
        if not bound_ids:
            continue
        for raw_fid in bound_ids:
            fid = fact_id_str_map.get(str(raw_fid))
            if fid is not None:
                refs_by_fact[fid][pid] = (updated_at, pid, str(title))

    result: dict[UUID, tuple[int, list[FactReferencedProjectItem]]] = {}
    for fid, proj_map in refs_by_fact.items():
        ordered = sorted(
            proj_map.values(),
            key=lambda item: (item[0], item[1]),
            reverse=True,
        )
        result[fid] = (
            len(ordered),
            [
                FactReferencedProjectItem(project_id=pid, title=title)
                for _ts, pid, title in ordered[:5]
            ],
        )
    return result


def _fact_out(
    fact: ProductFact,
    *,
    referenced_count: int = 0,
    referenced_projects: Sequence[FactReferencedProjectItem] = (),
) -> StudioFactOutput:
    return StudioFactOutput(
        id=fact.id,
        claim_type=fact.claim_type,
        claim=fact.claim,
        evidence_kind=fact.evidence_kind,
        evidence_excerpt=fact.evidence_excerpt,
        status=fact.status.value,
        referenced_project_count=referenced_count,
        referenced_projects=list(referenced_projects),
        updated_at=_utc_iso(fact.updated_at) or "",
    )


def _product_detail_out(
    view: ProductView,
    *,
    fact_refs: dict[UUID, tuple[int, list[FactReferencedProjectItem]]] | None = None,
) -> ProductDetailOutput:
    snap = view.snapshot
    refs_map = fact_refs or {}
    return ProductDetailOutput(
        product_id=view.product_id,
        title=snap.title,
        description=snap.description,
        images=list(snap.images),
        facts=[
            _fact_out(
                f,
                referenced_count=refs_map.get(f.id, (0, []))[0],
                referenced_projects=refs_map.get(f.id, (0, []))[1],
            )
            for f in view.facts
        ],
        updated_at=_utc_iso(snap.created_at) or "",
    )


def _context_pointers_out(
    project: VideoProject,
    *,
    tenant_id: UUID,
) -> EcosystemContextPointersModel:
    raw = project.context_pointers if isinstance(project.context_pointers, dict) else {}
    return EcosystemContextPointersModel(
        tenant_id=tenant_id,
        scope_id=raw.get("scope_id") if isinstance(raw.get("scope_id"), str) else None,
        matter_id=raw.get("matter_id") if isinstance(raw.get("matter_id"), str) else None,
        case_id=raw.get("case_id") if isinstance(raw.get("case_id"), str) else None,
        metric_version=raw.get("metric_version") if isinstance(raw.get("metric_version"), str) else None,
    )


def _gates_out(
    project: VideoProject,
    *,
    shots: Sequence[VideoShot] = (),
) -> list[GateStateSummary]:
    by_key: dict[GateKeyLiteral, GateStateSummary] = {
        "script": GateStateSummary(gate_key="script", status="pending", updated_at=None),
        "keyframes": GateStateSummary(gate_key="keyframes", status="pending", updated_at=None),
        "clips": GateStateSummary(gate_key="clips", status="pending", updated_at=None),
        "final": GateStateSummary(gate_key="final", status="pending", updated_at=None),
    }
    has_active_shots = any(s.archived_at is None for s in shots)
    assemble_idx = next(
        (i for i, s in enumerate(project.steps) if s.key is StepKey.ASSEMBLE_FINAL),
        None,
    )
    passed_assembly_stage = (
        has_active_shots
        and assemble_idx is not None
        and project.current_step_index >= assemble_idx
        and project.status in (VideoProjectStatus.AWAITING_APPROVAL, VideoProjectStatus.COMPLETED)
    )
    for idx, step in enumerate(project.steps):
        if step.gate_after is None:
            continue
        gk = studio_gate_key(step.gate_after)
        out_dict = step.output if isinstance(step.output, dict) else {}
        decision = out_dict.get("gate_decision")
        if decision in {"approved", "revise", "rejected"}:
            st: Literal["pending", "awaiting_decision", "approved", "revise", "rejected"] = decision  # type: ignore[assignment]
        elif project.status is VideoProjectStatus.AWAITING_APPROVAL and idx == project.current_step_index:
            st = "awaiting_decision"
        elif step.status is VideoStepStatus.COMPLETED and project.current_step_index > idx:
            st = "approved"
        elif passed_assembly_stage and assemble_idx is not None and idx < assemble_idx:
            # OBS-06: once a multi-shot project has finished assembly and awaits final approval,
            # upstream skipped/completed gates reflect "approved" rather than stale "pending".
            st = "approved"
        elif passed_assembly_stage and gk == "final" and project.status is VideoProjectStatus.COMPLETED:
            st = "approved"
        else:
            st = "pending"
        by_key[gk] = GateStateSummary(
            gate_key=gk,
            status=st,
            updated_at=_utc_iso(step.finished_at) if st != "pending" else None,
        )
    # Scenes such as FAST_MODE have no script/keyframe gate steps; keep stepper accurate once assembled.
    if passed_assembly_stage:
        step_gates = {studio_gate_key(s.gate_after) for s in project.steps if s.gate_after is not None}
        for gk in ("script", "keyframes", "clips"):
            if gk not in step_gates and by_key[gk].status == "pending":
                by_key[gk] = GateStateSummary(
                    gate_key=gk,  # type: ignore[arg-type]
                    status="approved",
                    updated_at=_utc_iso(project.updated_at),
                )
    return [by_key["script"], by_key["keyframes"], by_key["clips"], by_key["final"]]


def _artifact_exists(project: VideoProject) -> bool:
    for step in project.steps:
        if step.key is StepKey.ASSEMBLE_FINAL and isinstance(step.output, dict):
            data = step.output.get("data")
            if isinstance(data, dict) and isinstance(data.get("storage_path"), str):
                return True
    return False


def _shot_media_url(
    project_id: UUID,
    shot_id: UUID,
    version_number: int,
    media_kind: Literal["clip", "keyframe"],
) -> str:
    return (
        f"/api/v1/video-projects/{project_id}/shots/{shot_id}"
        f"/versions/{version_number}/media/{media_kind}"
    )


def _studio_derivation_kind(
    project: VideoProject,
) -> Literal["aspect_ratio", "multilingual_dub"] | None:
    raw = project.derivation_kind
    if not raw and isinstance(project.brief, dict):
        raw_brief = project.brief.get("derivation_kind")
        raw = str(raw_brief) if raw_brief else None
    if raw == "aspect_ratio":
        return "aspect_ratio"
    if raw in {"multilingual_dub", "locale"}:
        return "multilingual_dub"
    return None


def _shot_out(
    shot: VideoShot,
    *,
    latest_error_code: str | None = None,
    bound_facts: Sequence[ShotBoundFactItem] = (),
    keyframe_url: str | None = None,
    clip_url: str | None = None,
    status_override: str | None = None,
) -> ShotOutput:
    return ShotOutput(
        id=shot.id,
        position=shot.position,
        visual_prompt=shot.visual_prompt,
        voiceover_text=shot.voiceover_text,
        caption_text=shot.caption_text,
        duration_seconds=shot.duration_seconds,
        transition_type=shot.transition_type.value,  # type: ignore[arg-type]
        bound_fact_ids=list(shot.bound_fact_ids),
        bound_facts=list(bound_facts),
        status=status_override if status_override is not None else shot.status.value,
        current_version=shot.current_version_number,
        keyframe_url=keyframe_url,
        clip_url=clip_url,
        credits_used=shot.credits_settled,
        invalidated_downstream=shot.invalidated_downstream,
        latest_error_code=latest_error_code,
        latest_user_message=_shot_error_user_message(latest_error_code),
        shot_kind=shot.shot_kind.value,  # type: ignore[arg-type]
        avatar_asset_id=shot.avatar_asset_id,
        avatar_owner_scope=shot.avatar_owner_scope,  # type: ignore[arg-type]
        voice_asset_id=shot.voice_asset_id,
        voice_owner_scope=shot.voice_owner_scope,  # type: ignore[arg-type]
        locale=shot.locale or None,
        target_region=shot.target_region,
        lip_sync_enabled=bool(shot.lip_sync_enabled),
        updated_at=_utc_iso(shot.updated_at) or "",
    )


async def _build_shot_outputs(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    shots: Sequence[VideoShot],
    queued_shot_ids: set[UUID] | None = None,
) -> list[ShotOutput]:
    if not shots:
        return []
    queued_set = queued_shot_ids
    if queued_set is None:
        proj_entity = await VideoProjectRepository(session, tenant_id=tenant_id).get(
            shots[0].project_id
        )
        queued_set = active_queued_shot_ids(proj_entity) if proj_entity is not None else set()
    shot_ids = [s.id for s in shots]
    ver_rows = list(
        await session.scalars(
            select(VideoProjectShotVersionRecord)
            .join(VideoProjectRecord, VideoProjectRecord.id == VideoProjectShotVersionRecord.project_id)
            .where(
                VideoProjectRecord.tenant_id == tenant_id,
                VideoProjectShotVersionRecord.shot_id.in_(shot_ids),
            )
            .order_by(
                VideoProjectShotVersionRecord.shot_id.asc(),
                VideoProjectShotVersionRecord.version_number.desc(),
            )
        )
    )
    vers_by_shot: dict[UUID, list[VideoProjectShotVersionRecord]] = {}
    ver_by_id: dict[UUID, VideoProjectShotVersionRecord] = {}
    for vr in ver_rows:
        vers_by_shot.setdefault(vr.shot_id, []).append(vr)
        ver_by_id[vr.id] = vr

    all_fact_ids = {fid for s in shots for fid in s.bound_fact_ids}
    fact_map: dict[UUID, ShotBoundFactItem] = {}
    if all_fact_ids:
        fact_rows = await session.execute(
            select(ProductFactRecord.id, ProductFactRecord.claim, ProductFactRecord.status)
            .join(ProductSnapshotRecord, ProductSnapshotRecord.id == ProductFactRecord.snapshot_id)
            .join(ProductSourceRecord, ProductSourceRecord.id == ProductSnapshotRecord.source_id)
            .where(
                ProductSourceRecord.tenant_id == tenant_id,
                ProductFactRecord.id.in_(all_fact_ids),
            )
        )
        for fid, claim, st in fact_rows.all():
            fact_map[fid] = ShotBoundFactItem(fact_id=fid, claim=str(claim), status=str(st))

    out: list[ShotOutput] = []
    for shot in shots:
        latest_err: str | None = None
        cur_ver = ver_by_id.get(shot.current_version_id) if shot.current_version_id else None
        if cur_ver is not None and cur_ver.error_code:
            latest_err = cur_ver.error_code
        elif shot.status is not ShotStatus.SUCCEEDED:
            for vr in vers_by_shot.get(shot.id, ()):
                if vr.status == ShotStatus.FAILED.value and vr.error_code:
                    latest_err = vr.error_code
                    break
        bound_items = [
            fact_map[fid] for fid in shot.bound_fact_ids if fid in fact_map
        ]
        kf_path = (
            cur_ver.keyframe_storage_path
            if cur_ver is not None
            else shot.keyframe_storage_path
        )
        cl_path = (
            cur_ver.clip_storage_path
            if cur_ver is not None
            else shot.clip_storage_path
        )
        ver_num = (
            cur_ver.version_number
            if cur_ver is not None
            else shot.current_version_number
        )
        kf_url = (
            _shot_media_url(shot.project_id, shot.id, ver_num, "keyframe")
            if kf_path and ver_num >= 1
            else None
        )
        cl_url = (
            _shot_media_url(shot.project_id, shot.id, ver_num, "clip")
            if cl_path and ver_num >= 1
            else None
        )
        status_override: str | None = None
        if (
            shot.id in queued_set
            and shot.status in (ShotStatus.PENDING, ShotStatus.FAILED, ShotStatus.CANCELLED)
            and (
                cur_ver is None
                or cur_ver.status
                not in (
                    ShotStatus.PENDING.value,
                    ShotStatus.GENERATING.value,
                    ShotStatus.RECONCILING.value,
                )
            )
        ):
            status_override = ShotStatus.QUEUED.value
        out.append(
            _shot_out(
                shot,
                latest_error_code=latest_err,
                bound_facts=bound_items,
                keyframe_url=kf_url,
                clip_url=cl_url,
                status_override=status_override,
            )
        )
    return out


async def _resolve_pending_product_id(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    project: VideoProject,
) -> UUID | None:
    """Resolve product_id, falling back to brief.pending_product_id ONLY if tenant-owned."""
    if project.product_id is not None:
        return project.product_id
    raw_pid = project.brief.get("pending_product_id") if isinstance(project.brief, dict) else None
    if not isinstance(raw_pid, str) or not raw_pid.strip():
        return None
    try:
        candidate = UUID(raw_pid.strip())
    except ValueError:
        return None
    exists = await session.scalar(
        select(ProductSourceRecord.id).where(
            ProductSourceRecord.id == candidate,
            ProductSourceRecord.tenant_id == tenant_id,
        )
    )
    return candidate if exists is not None else None


def _parse_optional_uuid(raw: object) -> UUID | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        return UUID(raw.strip())
    except ValueError:
        return None


async def _project_detail_out(
    session: AsyncSession,
    project: VideoProject,
    *,
    tenant_id: UUID,
) -> StudioProjectDetailOutput:
    shots = await VideoShotRepository(session, tenant_id=tenant_id).list_shots(project.id)
    is_legacy = (not shots) and (project_legacy_single_clip_shot(project) is not None)
    summary = await PointsLedgerRepository(session, tenant_id=tenant_id).get_project_summary(
        project.id
    )
    latest_seq = await VideoShotRepository(
        session, tenant_id=tenant_id
    ).latest_stream_event_sequence(project.id)
    effective_product_id = await _resolve_pending_product_id(
        session, tenant_id=tenant_id, project=project
    )
    product_titles = await _resolve_product_titles(
        session, tenant_id=tenant_id, projects=(project,)
    )
    resolved_product_title = product_titles.get(project.id)
    if resolved_product_title is None and effective_product_id is not None and project.product_id is None:
        resolved_product_title = await session.scalar(
            select(ProductSnapshotRecord.title)
            .join(ProductSourceRecord, ProductSourceRecord.id == ProductSnapshotRecord.source_id)
            .where(
                ProductSourceRecord.tenant_id == tenant_id,
                ProductSnapshotRecord.source_id == effective_product_id,
            )
            .order_by(ProductSnapshotRecord.created_at.desc(), ProductSnapshotRecord.id.desc())
            .limit(1)
        )
    sb_meta = project.brief.get("storyboard_generation") if isinstance(project.brief, dict) else None
    latest_sb_job_id = _parse_optional_uuid(sb_meta.get("job_id")) if isinstance(sb_meta, dict) else None
    latest_sb_id = _parse_optional_uuid(sb_meta.get("storyboard_id")) if isinstance(sb_meta, dict) else None
    promoted_to_id = _parse_optional_uuid(
        project.brief.get("promoted_to_project_id") if isinstance(project.brief, dict) else None
    )
    has_artifact = _artifact_exists(project)
    from app.application.points_ledger import PointsLedgerService

    has_blocking_waiver = await PointsLedgerService(
        session, tenant_id=tenant_id
    ).is_project_artifact_blocked(project.id)
    if has_blocking_waiver:
        has_artifact = False
    env_pair = await DeliveryEnvelopeRepository(
        session, tenant_id=tenant_id
    ).get_latest(project.id)
    envelope_ready = env_pair is not None and not has_blocking_waiver
    ar = str(project.brief.get("aspect_ratio") or "9:16")
    if ar not in {"9:16", "16:9", "1:1"}:
        ar = "9:16"
    td = int(project.target_duration_seconds) if project.target_duration_seconds in (15, 30) else 15
    blocked_code: str | None = None
    for s in shots:
        if s.archived_at is not None or s.current_version_id is None:
            continue
        if s.status is ShotStatus.PENDING:
            ver = await VideoShotRepository(
                session, tenant_id=tenant_id
            ).get_shot_version(s.current_version_id)
            if ver is not None and ver.error_code and (
                ver.error_code == "INSUFFICIENT_CREDITS" or ver.error_code.startswith("QUOTA_")
            ):
                blocked_code = ver.error_code
                break
    fallback_error_code = project.current_step.error_code if project.current_step is not None else None
    detail_error_code = blocked_code or fallback_error_code
    from app.domain.video.avatar_rights import (
        AI_BADGE_PLACEHOLDER_BY_LOCALE,
        CURRENT_AVATAR_RIGHTS_POLICY_VERSION,
        AiDisclosureError,
        project_ai_disclosure_trigger_shots,
        resolve_project_ai_disclosure_policy,
    )
    from app.domain.video.locales import (
        TargetRegionInvalidError,
        TargetRegionRequiredError,
        normalize_locale_bcp47,
    )

    ai_disclosure_out: AiDisclosureOutput | None = None
    if project_ai_disclosure_trigger_shots(project, shots):
        try:
            pol = resolve_project_ai_disclosure_policy(project=project, shots=shots)
            if pol is not None:
                ai_disclosure_out = AiDisclosureOutput(**pol.to_dict())
        except (TargetRegionRequiredError, TargetRegionInvalidError):
            brief_lang = normalize_locale_bcp47(
                str(project.brief.get("language") or "zh-CN")
                if isinstance(project.brief, dict)
                else "zh-CN"
            )
            ai_disclosure_out = AiDisclosureOutput(
                required=True,
                implicit_metadata_applied=True,
                policy_version=CURRENT_AVATAR_RIGHTS_POLICY_VERSION,
                target_region=None,
                locale=brief_lang,
                visible_badge_applied=True,
                badge_text=AI_BADGE_PLACEHOLDER_BY_LOCALE.get(brief_lang, "AI-generated"),
                user_opted_out_visible_badge=False,
            )
        except AiDisclosureError:
            pol = resolve_project_ai_disclosure_policy(
                project=project,
                shots=shots,
                visible_badge=True,
                acknowledge_disclosure_responsibility=False,
            )
            if pol is not None:
                ai_disclosure_out = AiDisclosureOutput(**pol.to_dict())
    brief_dict = project.brief if isinstance(project.brief, dict) else {}
    detail_language = normalize_locale_bcp47(str(brief_dict.get("language") or "zh-CN"))
    detail_derivation_kind = _studio_derivation_kind(project)
    raw_source_locale = brief_dict.get("source_locale")
    detail_source_locale: str | None = (
        normalize_locale_bcp47(raw_source_locale)
        if detail_derivation_kind == "multilingual_dub"
        and isinstance(raw_source_locale, str)
        and raw_source_locale.strip()
        else None
    )
    return StudioProjectDetailOutput(
        id=project.id,
        title=project.title,
        status=derive_studio_project_status(
            project,
            shots,
            blocked_error_code=blocked_code,
            has_queued_shots=bool(active_queued_shot_ids(project)),
        ).value,
        target_duration_seconds=td,
        aspect_ratio=ar,
        storyboard_id=project.source_storyboard_version_id,
        latest_storyboard_job_id=latest_sb_job_id,
        latest_storyboard_id=latest_sb_id,
        promoted_to_project_id=promoted_to_id,
        product_id=effective_product_id,
        product_title=resolved_product_title,
        fast_mode=_derive_fast_mode(project),
        is_archived=project.archived_at is not None,
        parent_project_id=project.parent_project_id,
        derivation_kind=detail_derivation_kind,
        language=detail_language,
        source_locale=detail_source_locale,
        ai_disclosure=ai_disclosure_out,
        is_legacy_single_clip=is_legacy,
        gates=_gates_out(project, shots=shots),
        credits_reserved=summary.credits_reserved_active,
        credits_settled=summary.credits_settled,
        credits_released=summary.credits_released,
        provisional=True,
        latest_event_sequence=latest_seq,
        final_video_url=(f"/api/v1/video-projects/{project.id}/artifact" if has_artifact else None),
        delivery_envelope_ready=envelope_ready,
        context_pointers=_context_pointers_out(project, tenant_id=tenant_id),
        error_code=detail_error_code,
        created_at=_utc_iso(project.created_at) or "",
        updated_at=_utc_iso(project.updated_at) or "",
    )


def _validate_context_pointers(
    pointers: EcosystemContextPointersModel | None,
    *,
    active_tenant_id: UUID,
) -> dict[str, Any]:
    raw = pointers.model_dump(mode="python") if pointers is not None else None
    try:
        validated = validate_context_pointers(raw, authenticated_tenant_id=active_tenant_id)
    except ContextPointerValidationError as exc:
        raise ApiProblem(
            status=422,
            code=exc.code,
            title="Context pointer invalid",
            detail=exc.detail,
        ) from exc
    return validated.to_dict()


def _actor_id(request: Request, ctx: AccountContextDependency) -> str | None:
    principal = getattr(request.state, "auth_principal", None)
    return ctx.user_id or (getattr(principal, "actor_id", None) if principal is not None else None)


# =========================================================================
# 1. intent_start
# =========================================================================


@router.post(
    "/api/v1/studio/intents",
    response_model=CreationIntentOutput,
    status_code=status.HTTP_201_CREATED,
)
async def submit_creation_intent_route(
    payload: CreationIntentInput,
    request: Request,
    session: SessionDependency,
    account_context: AccountContextDependency,
    guard: Annotated[SsrfGuard, Depends(get_ssrf_guard)],
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=255)],
) -> CreationIntentOutput | JSONResponse:
    req_dump = payload.model_dump(mode="json")
    try:
        # Rework #1: commit rate-limit counter independently BEFORE business transaction.
        await enforce_tenant_rate_limit_committed(
            session,
            tenant_id=account_context.tenant_id,
            bucket_key=BUCKET_STUDIO_HIGH_COST,
            limit=settings.studio_high_cost_rate_limit_per_minute,
        )
        async with session.begin():
            cached = await lookup_idempotency_record(
                session,
                tenant_id=account_context.tenant_id,
                operation="studio_intent",
                idempotency_key=idempotency_key,
                request_payload=req_dump,
            )
            if cached is not None:
                st, body = cached
                return JSONResponse(status_code=st, content=body)
            result = await submit_creation_intent(
                session,
                tenant_id=account_context.tenant_id,
                user_id=_actor_id(request, account_context),
                intent_kind=payload.intent_kind,
                product_url=payload.product_url,
                idea_text=payload.idea_text,
                upload_ids=payload.upload_ids,
                target_duration_seconds=payload.target_duration_seconds,
                aspect_ratio=payload.aspect_ratio,
                fast_mode=payload.fast_mode,
                idempotency_key=idempotency_key,
                ssrf_guard=guard,
            )
            out = CreationIntentOutput(
                product_id=result.product_id,
                project_id=result.project_id,
                replication_job_id=result.replication_job_id,
                import_job_id=result.import_job_id,
                next_step=result.next_step,  # type: ignore[arg-type]
                next_actions=list(result.next_actions),  # type: ignore[arg-type]
                proposed_fact_count=result.proposed_fact_count,
                estimated_credits=result.estimated_credits,
                provisional=result.provisional,
            )
            await store_idempotency_record(
                session,
                tenant_id=account_context.tenant_id,
                operation="studio_intent",
                idempotency_key=idempotency_key,
                request_payload=req_dump,
                response_status=201,
                response_body=out.model_dump(mode="json"),
            )
    except RateLimitExceededError as exc:
        raise _raise_rate_limit(exc) from exc
    except StudioIdempotencyConflictError as exc:
        raise ApiProblem(status=409, code=exc.code, title="Idempotency conflict", detail=str(exc)) from exc
    except (StudioIntentError, DirectUploadError) as exc:
        raise ApiProblem(status=exc.status, code=exc.code, title="Creation intent rejected", detail=exc.detail) from exc
    except SourceFetchBlocked as exc:
        info = classify_import_error(exc)
        raise ApiProblem(status=422, code=info.code, title=info.title, detail=info.detail) from exc

    if result.import_job_id is not None:
        try:
            await publish_job_outbox(session, dispatch_job, job_id=result.import_job_id)
        except (OSError, SQLAlchemyError):
            LOGGER.warning("immediate import outbox dispatch deferred", exc_info=True)
    return out


# =========================================================================
# 2. products_facts (Q1-A flat Studio views under /api/v1/studio/products*)
# =========================================================================


@router.get("/api/v1/studio/products", response_model=StudioProductPage)
async def list_studio_products(
    session: SessionDependency,
    account_context: AccountContextDependency,
    cursor: Annotated[str | None, Query(max_length=256)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    q: Annotated[str | None, Query(max_length=120)] = None,
) -> StudioProductPage:
    from app.adapters.db.models import ProductSourceRecord

    stmt = (
        select(ProductSnapshotRecord)
        .join(ProductSourceRecord, ProductSourceRecord.id == ProductSnapshotRecord.source_id)
        .where(ProductSourceRecord.tenant_id == account_context.tenant_id)
    )
    if q and q.strip():
        stmt = stmt.where(ProductSnapshotRecord.title.ilike(f"%{q.strip()}%"))
    if cursor:
        try:
            cur = decode_cursor(cursor)
            cur_ts = _parse_cursor_dt(str(cur["ts"]))
            cur_id = UUID(str(cur["id"]))
        except (StudioCursorInvalidError, KeyError, ValueError) as exc:
            raise ApiProblem(status=422, code="CURSOR_INVALID", title="Invalid cursor", detail="Pagination cursor is invalid.") from exc
        stmt = stmt.where(
            tuple_(ProductSnapshotRecord.created_at, ProductSnapshotRecord.id)
            < (cur_ts, cur_id)
        )
    stmt = stmt.order_by(ProductSnapshotRecord.created_at.desc(), ProductSnapshotRecord.id.desc()).limit(limit + 1)
    snaps = list(await session.scalars(stmt))
    has_more = len(snaps) > limit
    page = snaps[:limit]

    snap_ids = [s.id for s in page]
    counts_by_snap: dict[UUID, dict[str, int]] = {
        sid: {"proposed": 0, "confirmed": 0, "rejected": 0, "locked": 0}
        for sid in snap_ids
    }
    if snap_ids:
        rows = await session.execute(
            select(
                ProductFactRecord.snapshot_id,
                ProductFactRecord.status,
                func.count(ProductFactRecord.id),
            )
            .where(ProductFactRecord.snapshot_id.in_(snap_ids))
            .group_by(ProductFactRecord.snapshot_id, ProductFactRecord.status)
        )
        for sid, st, cnt in rows.all():
            if sid in counts_by_snap and st in counts_by_snap[sid]:
                counts_by_snap[sid][st] = int(cnt)

    items = [
        StudioProductSummary(
            product_id=s.source_id,
            title=s.title,
            thumbnail_url=(s.images[0] if s.images else None),
            fact_counts=counts_by_snap[s.id],
            updated_at=_utc_iso(s.created_at) or "",
        )
        for s in page
    ]
    next_cursor = (
        encode_cursor({"ts": _cursor_iso(page[-1].created_at), "id": str(page[-1].id)})
        if has_more and page
        else None
    )
    return StudioProductPage(items=items, next_cursor=next_cursor, has_more=has_more)


@router.post(
    "/api/v1/studio/products",
    response_model=ProductDetailOutput,
    status_code=status.HTTP_201_CREATED,
)
async def create_studio_product(
    payload: ManualProductCreateInput,
    session: SessionDependency,
    account_context: AccountContextDependency,
) -> ProductDetailOutput:
    try:
        await enforce_tenant_rate_limit_committed(
            session,
            tenant_id=account_context.tenant_id,
            bucket_key=BUCKET_STUDIO_WRITE,
            limit=settings.studio_write_rate_limit_per_minute,
        )
        async with session.begin():
            # Req #6 / Rework #2: only verified uploads may be referenced and bound to product images.
            uploads = await require_verified_uploads(
                session,
                tenant_id=account_context.tenant_id,
                upload_ids=payload.upload_ids,
                allowed_purposes=frozenset({"product_image", "shot_media"}),
            )
            image_refs = tuple(f"/api/v1/uploads/{u.id}/file" for u in uploads)
            fact_cmds = [
                FactCommand(
                    claim_type=f.claim_type,
                    claim=f.claim,
                    value={},
                    evidence_kind="user_assertion",
                    evidence_locator="studio-manual-form",
                    evidence_excerpt=f.evidence_excerpt,
                    confidence=Decimal(1),
                )
                for f in payload.facts
            ]
            view = await ProductService(session).create_manual_product(
                title=payload.title,
                description=payload.description,
                category_path=(),
                images=image_refs,
                price_amount=None,
                price_currency=None,
                facts=fact_cmds,
            )
    except RateLimitExceededError as exc:
        raise _raise_rate_limit(exc) from exc
    except DirectUploadError as exc:
        raise ApiProblem(status=exc.status, code=exc.code, title="Invalid upload reference", detail=exc.detail) from exc
    return _product_detail_out(view)


@router.get("/api/v1/studio/products/{product_id}", response_model=ProductDetailOutput)
async def get_studio_product_detail(
    product_id: UUID,
    session: SessionDependency,
    account_context: AccountContextDependency,
) -> ProductDetailOutput:
    try:
        view = await ProductService(session).get_product(product_id)
    except ProductNotFoundError as exc:
        raise ApiProblem(
            status=404,
            code="PRODUCT_NOT_FOUND",
            title="Product not found",
            detail="The requested product does not exist.",
        ) from exc
    fact_refs = await _load_fact_project_references(
        session,
        tenant_id=account_context.tenant_id,
        product_id=product_id,
        fact_ids=[f.id for f in view.facts],
    )
    return _product_detail_out(view, fact_refs=fact_refs)


@router.post(
    "/api/v1/products/{product_id}/facts/batch-status",
    response_model=FactBatchStatusOutput,
)
async def batch_update_fact_status(
    product_id: UUID,
    payload: FactBatchStatusInput,
    session: SessionDependency,
    account_context: AccountContextDependency,
) -> FactBatchStatusOutput:
    try:
        await enforce_tenant_rate_limit_committed(
            session,
            tenant_id=account_context.tenant_id,
            bucket_key=BUCKET_STUDIO_WRITE,
            limit=settings.studio_write_rate_limit_per_minute,
        )
        async with session.begin():
            svc = ProductService(session)
            updated = 0
            for fid in payload.fact_ids:
                await svc.transition_fact(product_id, fid, payload.status)
                updated += 1
            impacted: list[UUID] = []
            if payload.status is FactStatus.REJECTED:
                fid_strs = {str(fid) for fid in payload.fact_ids}
                projs = await session.scalars(
                    select(VideoProjectRecord).where(
                        VideoProjectRecord.tenant_id == account_context.tenant_id,
                        VideoProjectRecord.product_id == product_id,
                    )
                )
                for p in projs:
                    if fid_strs & {str(x) for x in (p.selected_fact_ids or [])}:
                        impacted.append(p.id)
    except RateLimitExceededError as exc:
        raise _raise_rate_limit(exc) from exc
    except ProductNotFoundError as exc:
        raise ApiProblem(status=404, code="PRODUCT_NOT_FOUND", title="Product not found", detail=str(exc)) from exc
    except FactStateConflictError as exc:
        raise ApiProblem(status=409, code="FACT_STATE_CONFLICT", title="Fact state conflict", detail=str(exc)) from exc
    except Exception as exc:
        if exc.__class__.__name__ == "FactNotFoundError":
            raise ApiProblem(status=404, code="FACT_NOT_FOUND", title="Fact not found", detail=str(exc)) from exc
        raise
    return FactBatchStatusOutput(updated_count=updated, impacted_project_ids=impacted)


# =========================================================================
# 3. video_projects
# =========================================================================


@router.get("/api/v1/studio/video-projects", response_model=StudioProjectPage)
async def list_studio_video_projects(
    session: SessionDependency,
    account_context: AccountContextDependency,
    cursor: Annotated[str | None, Query(max_length=256)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    include_archived: Annotated[bool, Query()] = False,
    parent_project_id: Annotated[UUID | None, Query()] = None,
    q: Annotated[str | None, Query(max_length=120)] = None,
) -> StudioProjectPage:
    stmt = select(VideoProjectRecord).where(
        VideoProjectRecord.tenant_id == account_context.tenant_id
    )
    if not include_archived:
        stmt = stmt.where(VideoProjectRecord.archived_at.is_(None))
    if parent_project_id is not None:
        stmt = stmt.where(VideoProjectRecord.parent_project_id == parent_project_id)
    if q and q.strip():
        stmt = stmt.where(VideoProjectRecord.title.ilike(f"%{q.strip()}%"))
    if cursor:
        try:
            cur = decode_cursor(cursor)
            cur_ts = _parse_cursor_dt(str(cur["ts"]))
            cur_id = UUID(str(cur["id"]))
        except (StudioCursorInvalidError, KeyError, ValueError) as exc:
            raise ApiProblem(status=422, code="CURSOR_INVALID", title="Invalid cursor", detail="Pagination cursor is invalid.") from exc
        stmt = stmt.where(
            tuple_(VideoProjectRecord.updated_at, VideoProjectRecord.id)
            < (cur_ts, cur_id)
        )
    stmt = stmt.order_by(VideoProjectRecord.updated_at.desc(), VideoProjectRecord.id.desc()).limit(limit + 1)
    rows = list(await session.scalars(stmt))
    has_more = len(rows) > limit
    page = rows[:limit]

    repo = VideoProjectRepository(session, tenant_id=account_context.tenant_id)
    shot_repo = VideoShotRepository(session, tenant_id=account_context.tenant_id)
    ledger_repo = PointsLedgerRepository(session, tenant_id=account_context.tenant_id)
    loaded_projects = await repo.hydrate_many(page)
    product_titles = await _resolve_product_titles(
        session, tenant_id=account_context.tenant_id, projects=loaded_projects
    )
    proj_ids = [p.id for p in loaded_projects]
    asset_thumb_by_project: dict[UUID, str] = {}
    if proj_ids:
        fb_rows = await session.execute(
            select(
                MediaAssetRecord.source_project_id,
                MediaAssetRecord.id,
                MediaAssetRecord.asset_kind,
                MediaAssetRecord.created_at,
            )
            .where(
                MediaAssetRecord.tenant_id == account_context.tenant_id,
                MediaAssetRecord.source_project_id.in_(proj_ids),
                MediaAssetRecord.asset_kind.in_(("thumbnail_image", "keyframe_image")),
                MediaAssetRecord.archived_at.is_(None),
                MediaAssetRecord.storage_status != "missing_artifact",
            )
            .order_by(MediaAssetRecord.created_at.desc(), MediaAssetRecord.id.desc())
        )
        by_proj_kind: dict[tuple[UUID, str], UUID] = {}
        for pid, aid, kind, _ts in fb_rows.all():
            by_proj_kind.setdefault((pid, str(kind)), aid)
        for pid in proj_ids:
            chosen = by_proj_kind.get((pid, "thumbnail_image")) or by_proj_kind.get(
                (pid, "keyframe_image")
            )
            if chosen is not None:
                asset_thumb_by_project[pid] = f"/api/v1/media-assets/{chosen}/file"
    shots_by_project, blocked_error_by_version_id = (
        await shot_repo.list_shots_with_blocked_errors(proj_ids)
    )
    settled_credits_by_project = await ledger_repo.get_settled_credits_by_project_ids(proj_ids)
    items: list[StudioProjectSummary] = []
    for proj in loaded_projects:
        shots = shots_by_project.get(proj.id, [])
        blocked_code: str | None = None
        for s in shots:
            if s.archived_at is not None or s.current_version_id is None:
                continue
            if s.status is ShotStatus.PENDING:
                found_code = blocked_error_by_version_id.get(s.current_version_id)
                if found_code:
                    blocked_code = found_code
                    break
        fallback_error_code = proj.current_step.error_code if proj.current_step is not None else None
        summary_error_code = blocked_code or fallback_error_code
        derived_status = derive_studio_project_status(
            proj,
            shots,
            blocked_error_code=blocked_code,
            has_queued_shots=bool(active_queued_shot_ids(proj)),
        ).value
        if status_filter and derived_status != status_filter:
            continue
        credits_used = settled_credits_by_project.get(proj.id, 0)
        ar = str(proj.brief.get("aspect_ratio") or "9:16")
        if ar not in {"9:16", "16:9", "1:1"}:
            ar = "9:16"
        td = int(proj.target_duration_seconds) if proj.target_duration_seconds in (15, 30) else 15
        completed_shots = sum(1 for s in shots if s.status is ShotStatus.SUCCEEDED)
        thumb_url = asset_thumb_by_project.get(proj.id)
        if thumb_url is None:
            kf_shot = next(
                (
                    s
                    for s in sorted(shots, key=lambda x: x.position)
                    if s.keyframe_storage_path and s.current_version_number >= 1
                ),
                None,
            )
            if kf_shot is not None:
                thumb_url = _shot_media_url(
                    proj.id, kf_shot.id, kf_shot.current_version_number, "keyframe"
                )
        items.append(
            StudioProjectSummary(
                id=proj.id,
                title=proj.title,
                status=derived_status,
                thumbnail_url=thumb_url,
                target_duration_seconds=td,
                aspect_ratio=ar,
                shot_count=len(shots),
                completed_shot_count=completed_shots,
                credits_used=credits_used,
                provisional=True,
                product_title=product_titles.get(proj.id),
                fast_mode=_derive_fast_mode(proj),
                is_archived=proj.archived_at is not None,
                parent_project_id=proj.parent_project_id,
                derivation_kind=_studio_derivation_kind(proj),
                error_code=summary_error_code,
                updated_at=_utc_iso(proj.updated_at) or "",
            )
        )
    next_cursor = (
        encode_cursor({"ts": _cursor_iso(page[-1].updated_at), "id": str(page[-1].id)})
        if has_more and page
        else None
    )
    return StudioProjectPage(items=items, next_cursor=next_cursor, has_more=has_more)


@router.post(
    "/api/v1/studio/video-projects",
    response_model=StudioProjectDetailOutput,
    status_code=status.HTTP_201_CREATED,
)
async def create_studio_video_project(
    payload: StudioProjectCreateInput,
    request: Request,
    session: SessionDependency,
    account_context: AccountContextDependency,
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=255)],
) -> StudioProjectDetailOutput | JSONResponse:
    req_dump = payload.model_dump(mode="json")
    ctx_ptrs = _validate_context_pointers(
        payload.context_pointers,
        active_tenant_id=account_context.tenant_id,
    )
    try:
        await enforce_tenant_rate_limit_committed(
            session,
            tenant_id=account_context.tenant_id,
            bucket_key=BUCKET_STUDIO_WRITE,
            limit=settings.studio_write_rate_limit_per_minute,
        )
        async with session.begin():
            cached = await lookup_idempotency_record(
                session,
                tenant_id=account_context.tenant_id,
                operation="create_studio_project",
                idempotency_key=idempotency_key,
                request_payload=req_dump,
            )
            if cached is not None:
                st, body = cached
                return JSONResponse(status_code=st, content=body)

            scene = SceneKey.FAST_MODE if payload.fast_mode else SceneKey.S1_PRODUCT_DIRECT
            brief: dict[str, Any] = {
                "aspect_ratio": payload.aspect_ratio,
                "duration_seconds": payload.target_duration_seconds,
            }
            if scene is SceneKey.FAST_MODE:
                brief["prompt"] = payload.title
            else:
                brief["product_name"] = payload.title
                brief["selling_points"] = [payload.title]
                brief["usage_scene"] = "日常电商展示"
                brief["tone"] = "简洁真诚"

            if payload.storyboard_id is not None:
                project_repo = VideoProjectRepository(session, tenant_id=account_context.tenant_id)
                draft_to_archive: VideoProject | None = None
                effective_title = payload.title
                effective_duration = payload.target_duration_seconds
                effective_ctx_ptrs = ctx_ptrs
                effective_creator = _actor_id(request, account_context)
                effective_sell_card: str | None = None
                if payload.source_draft_project_id is not None:
                    draft_to_archive = await project_repo.get_for_update(
                        payload.source_draft_project_id
                    )
                    if draft_to_archive is None:
                        raise ApiProblem(
                            status=404,
                            code="VIDEO_PROJECT_NOT_FOUND",
                            title="Draft project not found",
                            detail="The requested draft project does not exist.",
                        )
                    existing_promoted = (
                        draft_to_archive.brief.get("promoted_to_project_id")
                        if isinstance(draft_to_archive.brief, dict)
                        else None
                    )
                    if isinstance(existing_promoted, str) and existing_promoted.strip():
                        raise ApiProblem(
                            status=409,
                            code="DRAFT_PROJECT_ALREADY_PROMOTED",
                            title="Draft already promoted",
                            detail="This draft project has already been promoted to an active project.",
                            extensions={"promoted_to_project_id": existing_promoted.strip()},
                        )
                    if draft_to_archive.cancelled_at is not None or draft_to_archive.cancel_requested_at is not None:
                        raise ApiProblem(
                            status=409,
                            code="PROJECT_CANCELLED",
                            title="Draft cancelled",
                            detail="This draft project was cancelled and cannot be promoted.",
                        )
                    if draft_to_archive.archived_at is not None:
                        raise ApiProblem(
                            status=409,
                            code="PROJECT_ARCHIVED",
                            title="Draft archived",
                            detail="This draft project is archived and cannot be promoted.",
                        )
                    if draft_to_archive.source_storyboard_version_id is not None:
                        raise ApiProblem(
                            status=409,
                            code="DRAFT_PROJECT_ALREADY_PROMOTED",
                            title="Draft already bound",
                            detail="This project is already bound to a storyboard.",
                            extensions={"promoted_to_project_id": str(draft_to_archive.id)},
                        )
                    draft_shots = await VideoShotRepository(
                        session, tenant_id=account_context.tenant_id
                    ).list_shots(draft_to_archive.id)
                    if draft_shots:
                        raise ApiProblem(
                            status=409,
                            code="STORYBOARD_CONFLICT",
                            title="Draft already has shots",
                            detail="Cannot promote a draft project that already has shots.",
                        )
                    # FACC-FIX-P B1: verify storyboard_id belongs to this draft project.
                    sb_meta = (
                        draft_to_archive.brief.get("storyboard_generation")
                        if isinstance(draft_to_archive.brief, dict)
                        else None
                    )
                    meta_sb_id = (
                        str(sb_meta.get("storyboard_id") or "")
                        if isinstance(sb_meta, dict)
                        else ""
                    )
                    belongs_to_draft = bool(meta_sb_id) and meta_sb_id == str(payload.storyboard_id)
                    if not belongs_to_draft:
                        sb_row = (
                            await session.execute(
                                select(StoryboardVersionRecord.id, ScriptGenerationRecord.configuration)
                                .join(
                                    ScriptVersionRecord,
                                    ScriptVersionRecord.id == StoryboardVersionRecord.script_version_id,
                                )
                                .join(
                                    ScriptGenerationRecord,
                                    ScriptGenerationRecord.id == ScriptVersionRecord.generation_id,
                                )
                                .join(
                                    ProductSnapshotRecord,
                                    ProductSnapshotRecord.id == StoryboardVersionRecord.snapshot_id,
                                )
                                .join(
                                    ProductSourceRecord,
                                    ProductSourceRecord.id == ProductSnapshotRecord.source_id,
                                )
                                .where(
                                    StoryboardVersionRecord.id == payload.storyboard_id,
                                    ProductSourceRecord.tenant_id == account_context.tenant_id,
                                )
                            )
                        ).first()
                        if sb_row is not None:
                            gen_cfg = sb_row[1] if isinstance(sb_row[1], dict) else {}
                            raw_studio = gen_cfg.get("studio")
                            studio_meta = raw_studio if isinstance(raw_studio, dict) else {}
                            if str(studio_meta.get("project_id") or "") != str(draft_to_archive.id):
                                raise ApiProblem(
                                    status=409,
                                    code="STORYBOARD_BINDING_MISMATCH",
                                    title="Storyboard binding mismatch",
                                    detail="The specified storyboard does not belong to this draft project.",
                                )
                    # FACC-FIX-P condition #1: inherit all key fields from draft project.
                    effective_title = draft_to_archive.title or payload.title
                    effective_duration = (
                        15
                        if draft_to_archive.target_duration_seconds == 15
                        else (
                            30
                            if draft_to_archive.target_duration_seconds == 30
                            else payload.target_duration_seconds
                        )
                    )
                    inherited_aspect = str(
                        draft_to_archive.brief.get("aspect_ratio") or payload.aspect_ratio
                    )
                    if inherited_aspect not in {"9:16", "16:9", "1:1"}:
                        inherited_aspect = payload.aspect_ratio
                    brief["aspect_ratio"] = inherited_aspect
                    brief["duration_seconds"] = effective_duration
                    if draft_to_archive.brief.get("language"):
                        brief["language"] = str(draft_to_archive.brief["language"])
                    brief["origin_draft_project_id"] = str(draft_to_archive.id)
                    if isinstance(draft_to_archive.context_pointers, dict) and draft_to_archive.context_pointers:
                        effective_ctx_ptrs = dict(draft_to_archive.context_pointers)
                    effective_creator = draft_to_archive.created_by_user_id or effective_creator
                    effective_sell_card = draft_to_archive.sell_price_card_version

                project, _shots = await VideoShotService(
                    session, tenant_id=account_context.tenant_id
                ).create_project_from_storyboard(
                    StoryboardProjectCreateCommand(
                        storyboard_id=payload.storyboard_id,
                        scene=scene,
                        title=effective_title,
                        brief=brief,
                        target_duration_seconds=effective_duration,
                        skip_script_gate=payload.fast_mode,
                        approve_script_gate_from_storyboard=True,
                        sell_price_card_version=effective_sell_card,
                        created_by_user_id=effective_creator,
                        context_pointers=effective_ctx_ptrs,
                    )
                )
                if draft_to_archive is not None:
                    now_arch = datetime.now(UTC)
                    updated_draft_brief = {
                        **draft_to_archive.brief,
                        "promoted_to_project_id": str(project.id),
                    }
                    await session.execute(
                        sa_update(VideoProjectRecord)
                        .where(
                            VideoProjectRecord.id == draft_to_archive.id,
                            VideoProjectRecord.tenant_id == account_context.tenant_id,
                        )
                        .values(
                            archived_at=now_arch,
                            brief=updated_draft_brief,
                            updated_at=now_arch,
                        )
                    )
            else:
                bound_product_id: UUID | None = None
                bound_snapshot_id: UUID | None = None
                bound_fact_ids: tuple[UUID, ...] = ()
                fact_mode = FactBindingMode.EXEMPT
                if payload.product_id is not None:
                    product_view = await ProductService(session).get_product(payload.product_id)
                    brief["pending_product_id"] = str(product_view.product_id)
                    if product_view.snapshot.images:
                        brief["product_images"] = list(product_view.snapshot.images)
                    if scene is not SceneKey.FAST_MODE:
                        brief["product_name"] = product_view.snapshot.title[:200]
                        confirmed_claims = [
                            f.claim
                            for f in product_view.facts
                            if f.claim_type != "promotion"
                            and f.status in {FactStatus.CONFIRMED, FactStatus.LOCKED}
                        ][:8]
                        brief["selling_points"] = confirmed_claims
                    eligible = tuple(
                        f.id
                        for f in product_view.facts
                        if f.claim_type != "promotion"
                        and f.status in {FactStatus.CONFIRMED, FactStatus.LOCKED}
                    )
                    if eligible:
                        fact_mode = FactBindingMode.BOUND
                        bound_product_id = product_view.product_id
                        bound_snapshot_id = product_view.snapshot.id
                        bound_fact_ids = eligible
                        from app.domain.video.subject_prompt import (
                            build_product_subject_spec,
                            resolve_locked_appearance_text,
                        )

                        subject_spec = build_product_subject_spec(
                            snapshot=product_view.snapshot,
                            selected_facts=[
                                f for f in product_view.facts if f.id in set(eligible)
                            ],
                            brief=brief,
                            is_bound=True,
                        )
                        if subject_spec is not None and not brief.get("product_appearance_lock"):
                            brief["product_appearance_lock"] = resolve_locked_appearance_text(
                                subject_spec, brief=brief
                            )
                now = datetime.now(UTC)
                project = VideoProject.create(
                    scene=scene,
                    title=payload.title,
                    brief=brief,
                    now=now,
                    product_id=bound_product_id,
                    fact_snapshot_id=bound_snapshot_id,
                    fact_binding_mode=fact_mode,
                    selected_fact_ids=bound_fact_ids,
                    created_by_user_id=_actor_id(request, account_context),
                    target_duration_seconds=payload.target_duration_seconds,
                    context_pointers=ctx_ptrs,
                    sell_price_card_version=settings.sell_price_card_version,
                )
                await VideoProjectRepository(session, tenant_id=account_context.tenant_id).add(project)
                await VideoShotRepository(session, tenant_id=account_context.tenant_id).append_stream_event(
                    project.id,
                    EVENT_PROJECT_CREATED,
                    build_project_created_payload(
                        title=project.title,
                        status=derive_studio_project_status(project, ()).value,
                        target_duration_seconds=payload.target_duration_seconds,
                        aspect_ratio=payload.aspect_ratio,
                        shot_count=0,
                        storyboard_id=None,
                    ),
                    occurred_at=now,
                )
            out = await _project_detail_out(session, project, tenant_id=account_context.tenant_id)
            await store_idempotency_record(
                session,
                tenant_id=account_context.tenant_id,
                operation="create_studio_project",
                idempotency_key=idempotency_key,
                request_payload=req_dump,
                response_status=201,
                response_body=out.model_dump(mode="json"),
            )
    except ProductNotFoundError as exc:
        raise ApiProblem(status=404, code="PRODUCT_NOT_FOUND", title="Product not found", detail=str(exc)) from exc
    except RateLimitExceededError as exc:
        raise _raise_rate_limit(exc) from exc
    except StudioIdempotencyConflictError as exc:
        raise ApiProblem(status=409, code=exc.code, title="Idempotency conflict", detail=str(exc)) from exc
    except (FactSnapshotNotReady, FactBindingRequired) as exc:
        raise ApiProblem(status=409, code="FACTS_NOT_READY", title="Selling points not ready", detail=str(exc)) from exc
    except (FactSelectionInvalid, FactSnapshotMismatch) as exc:
        raise ApiProblem(status=422, code="FACT_SELECTION_INVALID", title="Fact selection invalid", detail=str(exc)) from exc
    except (
        ShotDomainError,
        StoryboardNotFoundError,
        VideoProjectNotFound,
        InvalidVideoProjectTransition,
    ) as exc:
        raise _shot_domain_problem(exc) from exc
    return out


@router.get(
    "/api/v1/studio/video-projects/{project_id}",
    response_model=StudioProjectDetailOutput,
)
async def get_studio_video_project(
    project_id: UUID,
    session: SessionDependency,
    account_context: AccountContextDependency,
) -> StudioProjectDetailOutput:
    project = await VideoProjectRepository(session, tenant_id=account_context.tenant_id).get(project_id)
    if project is None:
        raise ApiProblem(
            status=404,
            code="VIDEO_PROJECT_NOT_FOUND",
            title="Project not found",
            detail="The requested video project does not exist.",
        )
    return await _project_detail_out(session, project, tenant_id=account_context.tenant_id)


@router.post(
    "/api/v1/video-projects/{project_id}/cancel",
    response_model=ProjectCancelOutput,
)
async def cancel_video_project_route(
    project_id: UUID,
    session: SessionDependency,
    account_context: AccountContextDependency,
) -> ProjectCancelOutput:
    try:
        await enforce_tenant_rate_limit_committed(
            session,
            tenant_id=account_context.tenant_id,
            bucket_key=BUCKET_STUDIO_WRITE,
            limit=settings.studio_write_rate_limit_per_minute,
        )
        async with session.begin():
            proj_check = await VideoProjectRepository(
                session, tenant_id=account_context.tenant_id
            ).get(project_id)
            if proj_check is None:
                raise VideoProjectNotFound(str(project_id))
            if proj_check.status is VideoProjectStatus.COMPLETED:
                raise ApiProblem(
                    status=409,
                    code="RUN_FINISHED",
                    title="Project already finished",
                    detail="Completed projects cannot be cancelled.",
                )
            res = await VideoShotService(
                session, tenant_id=account_context.tenant_id
            ).cancel_project(project_id)
            if proj_check.batch_id is not None:
                from app.application.video_batches import (
                    handoff_or_cancel_owned_shared_artifacts,
                    promote_queued_batch_variants,
                    reconcile_batch_status,
                )

                await handoff_or_cancel_owned_shared_artifacts(
                    session,
                    tenant_id=account_context.tenant_id,
                    cancelled_project_id=project_id,
                )
                await reconcile_batch_status(
                    session,
                    tenant_id=account_context.tenant_id,
                    batch_id=proj_check.batch_id,
                )
                await promote_queued_batch_variants(
                    session,
                    tenant_id=account_context.tenant_id,
                    batch_id=proj_check.batch_id,
                )
            shots = await VideoShotRepository(
                session, tenant_id=account_context.tenant_id
            ).list_shots(project_id)
            ledger_summary = await PointsLedgerRepository(
                session, tenant_id=account_context.tenant_id
            ).get_project_summary(project_id)
            completed_ids = [s.id for s in shots if s.status is ShotStatus.SUCCEEDED]
            cancelled_ids = [s.id for s in shots if s.status is ShotStatus.CANCELLED]
            reconciling_ids = [
                s.id
                for s in shots
                if s.status in {ShotStatus.GENERATING, ShotStatus.RECONCILING}
            ]
            out_status = derive_studio_project_status(res.project, shots).value
            credits_released_total: int | None = (
                int(ledger_summary.credits_released)
                if ledger_summary.entry_count > 0
                else None
            )
    except RateLimitExceededError as exc:
        raise _raise_rate_limit(exc) from exc
    except VideoProjectNotFound as exc:
        raise ApiProblem(status=404, code="VIDEO_PROJECT_NOT_FOUND", title="Project not found", detail=str(exc)) from exc
    except ApiProblem:
        raise
    return ProjectCancelOutput(
        project_id=project_id,
        status=out_status,
        completed_shot_ids=completed_ids,
        cancelled_shot_ids=cancelled_ids,
        reconciling_shot_ids=reconciling_ids,
        credits_released_total=credits_released_total,
    )


@router.post(
    "/api/v1/video-projects/{project_id}/archive",
    response_model=StudioProjectDetailOutput,
)
async def archive_video_project(
    project_id: UUID,
    session: SessionDependency,
    account_context: AccountContextDependency,
) -> StudioProjectDetailOutput:
    try:
        async with session.begin():
            rec = await session.scalar(
                select(VideoProjectRecord)
                .where(
                    VideoProjectRecord.id == project_id,
                    VideoProjectRecord.tenant_id == account_context.tenant_id,
                )
                .with_for_update()
            )
            if rec is None:
                raise VideoProjectNotFound(str(project_id))
            if rec.status == VideoProjectStatus.RUNNING.value:
                raise ApiProblem(
                    status=409,
                    code="PROJECT_RUNNING",
                    title="Project is still running",
                    detail="Cancel or wait for the project to finish before archiving.",
                )
            if rec.archived_at is None:
                rec.archived_at = datetime.now(UTC)
                rec.updated_at = rec.archived_at
                await session.flush()
            project = await VideoProjectRepository(
                session, tenant_id=account_context.tenant_id
            ).get(project_id)
            assert project is not None
            return await _project_detail_out(session, project, tenant_id=account_context.tenant_id)
    except VideoProjectNotFound as exc:
        raise ApiProblem(status=404, code="VIDEO_PROJECT_NOT_FOUND", title="Project not found", detail=str(exc)) from exc


@router.post(
    "/api/v1/video-projects/{project_id}/unarchive",
    response_model=StudioProjectDetailOutput,
)
async def unarchive_video_project(
    project_id: UUID,
    session: SessionDependency,
    account_context: AccountContextDependency,
) -> StudioProjectDetailOutput:
    try:
        async with session.begin():
            rec = await session.scalar(
                select(VideoProjectRecord)
                .where(
                    VideoProjectRecord.id == project_id,
                    VideoProjectRecord.tenant_id == account_context.tenant_id,
                )
                .with_for_update()
            )
            if rec is None:
                raise VideoProjectNotFound(str(project_id))
            rec.archived_at = None
            rec.updated_at = datetime.now(UTC)
            await session.flush()
            project = await VideoProjectRepository(
                session, tenant_id=account_context.tenant_id
            ).get(project_id)
            assert project is not None
            return await _project_detail_out(session, project, tenant_id=account_context.tenant_id)
    except VideoProjectNotFound as exc:
        raise ApiProblem(status=404, code="VIDEO_PROJECT_NOT_FOUND", title="Project not found", detail=str(exc)) from exc


@router.post(
    "/api/v1/video-projects/{project_id}/budget-override",
    response_model=BudgetOverrideOutput,
)
async def override_project_budget(
    project_id: UUID,
    payload: BudgetOverrideInput,
    request: Request,
    session: SessionDependency,
    account_context: AccountContextDependency,
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=255)],
) -> BudgetOverrideOutput:
    try:
        await enforce_tenant_rate_limit_committed(
            session,
            tenant_id=account_context.tenant_id,
            bucket_key=BUCKET_STUDIO_WRITE,
            limit=settings.studio_write_rate_limit_per_minute,
        )
        async with session.begin():
            rec = await apply_budget_override(
                session,
                project_id=project_id,
                confirmed=payload.confirmed,
                additional_video_seconds=payload.additional_video_seconds,
                additional_credits=payload.additional_credits,
                additional_paid_submits=payload.additional_paid_submits,
                reason=payload.reason,
                confirmed_by_user_id=_actor_id(request, account_context) or "unknown",
                confirmed_by_role=str(account_context.role or "member"),
                idempotency_key=idempotency_key,
                operator_base_limits=settings.video_project_budget_limits(),
            )
    except RateLimitExceededError as exc:
        raise _raise_rate_limit(exc) from exc
    except VideoProjectNotFound as exc:
        raise ApiProblem(status=404, code="VIDEO_PROJECT_NOT_FOUND", title="Project not found", detail=str(exc)) from exc
    except ProjectCancelledError as exc:
        raise ApiProblem(status=409, code=exc.code, title="Project cancelled", detail=str(exc)) from exc
    except BudgetOverrideError as exc:
        raise ApiProblem(status=exc.status, code=exc.code, title="Budget override rejected", detail=exc.detail) from exc
    return BudgetOverrideOutput(
        override_id=rec.id,
        project_id=rec.project_id,
        max_video_seconds=float(rec.new_max_video_seconds),
        max_credits=int(rec.new_max_credits),
        max_paid_submits=int(rec.new_max_paid_submits),
        estimated_additional_credits=int(rec.estimated_additional_credits),
        provisional=True,
        created_at=_utc_iso(rec.created_at) or "",
    )


# =========================================================================
# 4. shots (delegates to B2 VideoShotService)
# =========================================================================


@router.get("/api/v1/video-projects/{project_id}/shots", response_model=ShotListOutput)
async def list_project_shots(
    project_id: UUID,
    session: SessionDependency,
    account_context: AccountContextDependency,
) -> ShotListOutput:
    try:
        shots = await VideoShotService(session, tenant_id=account_context.tenant_id).list_shots(project_id)
    except VideoProjectNotFound as exc:
        raise _shot_domain_problem(exc) from exc
    return ShotListOutput(
        project_id=project_id,
        total_duration_seconds=sum(s.duration_seconds for s in shots),
        is_legacy_single_clip=any(s.is_legacy_single_clip for s in shots),
        items=await _build_shot_outputs(
            session, tenant_id=account_context.tenant_id, shots=shots
        ),
    )


@router.post(
    "/api/v1/video-projects/{project_id}/shots",
    response_model=ShotOutput,
    status_code=status.HTTP_201_CREATED,
)
async def create_project_shot(
    project_id: UUID,
    payload: ShotCreateRequest,
    session: SessionDependency,
    account_context: AccountContextDependency,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key", max_length=255)] = None,
) -> ShotOutput | JSONResponse:
    idem_clean: str | None = None
    if idempotency_key is not None:
        idem_clean = idempotency_key.strip()
        if not idem_clean:
            raise ApiProblem(
                status=422,
                code="INVALID_REQUEST",
                title="Invalid Idempotency-Key",
                detail="Idempotency-Key must not be blank.",
            )
    req_dump = {"project_id": str(project_id), **payload.model_dump(mode="json")}
    try:
        await enforce_tenant_rate_limit_committed(
            session,
            tenant_id=account_context.tenant_id,
            bucket_key=BUCKET_STUDIO_WRITE,
            limit=settings.studio_write_rate_limit_per_minute,
        )
        async with session.begin():
            if idem_clean is not None:
                cached = await lookup_idempotency_record(
                    session,
                    tenant_id=account_context.tenant_id,
                    operation="create_project_shot",
                    idempotency_key=idem_clean,
                    request_payload=req_dump,
                )
                if cached is not None:
                    st, body = cached
                    return JSONResponse(status_code=st, content=body)

            from app.domain.video.avatar_rights import AiDisclosureError, TalentLicenseError
            from app.domain.video.locales import (
                LocaleNotSupportedError,
                TargetRegionInvalidError,
                TargetRegionNotEnabledError,
                TargetRegionRequiredError,
            )
            from app.domain.video.shots import ShotKind

            try:
                shot = await VideoShotService(session, tenant_id=account_context.tenant_id).create_shot(
                    project_id,
                    ServiceShotCreateInput(
                        visual_prompt=payload.visual_prompt,
                        voiceover_text=payload.voiceover_text,
                        caption_text=payload.caption_text,
                        duration_seconds=payload.duration_seconds,
                        transition_type=TransitionType(payload.transition_type),
                        transition_duration_seconds=(
                            0.4
                            if TransitionType(payload.transition_type) is not TransitionType.NONE
                            else 0.0
                        ),
                        bound_fact_ids=tuple(payload.bound_fact_ids),
                        position=payload.position,
                        shot_kind=ShotKind(payload.shot_kind),
                        avatar_asset_id=payload.avatar_asset_id,
                        avatar_owner_scope=payload.avatar_owner_scope,
                        voice_asset_id=payload.voice_asset_id,
                        voice_owner_scope=payload.voice_owner_scope,
                        locale=payload.locale if "locale" in payload.model_fields_set else None,
                        target_region=payload.target_region,
                        lip_sync_enabled=payload.lip_sync_enabled,
                    ),
                )
            except (TalentLicenseError, AiDisclosureError) as exc:
                raise ApiProblem(status=exc.http_status, code=exc.code, title=exc.code, detail=str(exc)) from exc
            except (
                LocaleNotSupportedError,
                TargetRegionRequiredError,
                TargetRegionInvalidError,
                TargetRegionNotEnabledError,
            ) as exc:
                raise ApiProblem(status=422, code=exc.code, title=exc.code, detail=str(exc)) from exc

            if idem_clean is not None:
                shot_out = (
                    await _build_shot_outputs(
                        session, tenant_id=account_context.tenant_id, shots=(shot,)
                    )
                )[0]
                await store_idempotency_record(
                    session,
                    tenant_id=account_context.tenant_id,
                    operation="create_project_shot",
                    idempotency_key=idem_clean,
                    request_payload=req_dump,
                    response_status=201,
                    response_body=shot_out.model_dump(mode="json"),
                )
                return shot_out
    except StudioIdempotencyConflictError as exc:
        raise ApiProblem(
            status=409,
            code="IDEMPOTENCY_CONFLICT",
            title="Idempotency conflict",
            detail=str(exc),
        ) from exc
    except RateLimitExceededError as exc:
        raise _raise_rate_limit(exc) from exc
    except (ShotDomainError, VideoProjectNotFound, InvalidVideoProjectTransition) as exc:
        raise _shot_domain_problem(exc) from exc
    return (
        await _build_shot_outputs(
            session, tenant_id=account_context.tenant_id, shots=(shot,)
        )
    )[0]


@router.put("/api/v1/video-projects/{project_id}/shots/order", response_model=ShotListOutput)
async def reorder_project_shots(
    project_id: UUID,
    payload: ShotOrderInput,
    session: SessionDependency,
    account_context: AccountContextDependency,
) -> ShotListOutput:
    try:
        await enforce_tenant_rate_limit_committed(
            session,
            tenant_id=account_context.tenant_id,
            bucket_key=BUCKET_STUDIO_WRITE,
            limit=settings.studio_write_rate_limit_per_minute,
        )
        async with session.begin():
            shots = await VideoShotService(session, tenant_id=account_context.tenant_id).reorder_shots(
                project_id,
                payload.shot_ids,
            )
    except RateLimitExceededError as exc:
        raise _raise_rate_limit(exc) from exc
    except (ShotDomainError, VideoProjectNotFound, InvalidVideoProjectTransition) as exc:
        raise _shot_domain_problem(exc) from exc
    return ShotListOutput(
        project_id=project_id,
        total_duration_seconds=sum(s.duration_seconds for s in shots),
        is_legacy_single_clip=False,
        items=await _build_shot_outputs(
            session, tenant_id=account_context.tenant_id, shots=shots
        ),
    )


@router.post(
    "/api/v1/video-projects/{project_id}/shots/generate-all",
    response_model=BatchShotDispatchOutput,
    status_code=status.HTTP_202_ACCEPTED,
)
async def generate_all_shots(
    project_id: UUID,
    session: SessionDependency,
    account_context: AccountContextDependency,
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=255)],
) -> BatchShotDispatchOutput | JSONResponse:
    req_dump = {"project_id": str(project_id), "op": "generate_all"}
    try:
        # Rework #1: commit rate-limit counter independently BEFORE business transaction.
        await enforce_tenant_rate_limit_committed(
            session,
            tenant_id=account_context.tenant_id,
            bucket_key=BUCKET_STUDIO_HIGH_COST,
            limit=settings.studio_high_cost_rate_limit_per_minute,
        )
        async with session.begin():
            cached = await lookup_idempotency_record(
                session,
                tenant_id=account_context.tenant_id,
                operation="generate_all_shots",
                idempotency_key=idempotency_key,
                request_payload=req_dump,
            )
            if cached is not None:
                st, body = cached
                return JSONResponse(status_code=st, content=body)
            from app.application.tenant_quotas import TenantQuotaService

            eff_quota = await TenantQuotaService(
                session, tenant_id=account_context.tenant_id
            ).get_effective_quota()
            await enforce_concurrent_project_limit(
                session,
                tenant_id=account_context.tenant_id,
                max_concurrent_projects=eff_quota.max_concurrent_projects,
                exclude_project_id=project_id,
            )
            from app.domain.video.avatar_rights import AiDisclosureError, TalentLicenseError
            from app.domain.video.locales import (
                LocaleNotSupportedError,
                TargetRegionInvalidError,
                TargetRegionNotEnabledError,
                TargetRegionRequiredError,
            )

            try:
                plan = await VideoShotService(
                    session, tenant_id=account_context.tenant_id
                ).dispatch_generate_all_shots_with_queue(project_id)
            except (TalentLicenseError, AiDisclosureError) as exc:
                raise ApiProblem(status=exc.http_status, code=exc.code, title=exc.code, detail=str(exc)) from exc
            except (
                LocaleNotSupportedError,
                TargetRegionRequiredError,
                TargetRegionInvalidError,
                TargetRegionNotEnabledError,
            ) as exc:
                raise ApiProblem(status=422, code=exc.code, title=exc.code, detail=str(exc)) from exc
            results = plan.dispatched
            dispatched: list[ShotDispatchOutput] = []
            ledger_repo = PointsLedgerRepository(session, tenant_id=account_context.tenant_id)
            reserved_vals: list[int] = []
            for r in results:
                act_cr, _set_cr, _rel_cr = await ledger_repo.get_shot_version_credit_totals(
                    project_id, r.version.id
                )
                cr_val = int(act_cr) if act_cr > 0 else None
                if cr_val is not None:
                    reserved_vals.append(cr_val)
                dispatched.append(
                    ShotDispatchOutput(
                        project_id=project_id,
                        shot_id=r.shot.id,
                        version=r.version.version_number,
                        status=r.version.status.value,
                        credits_reserved=cr_val,
                        provisional=True,
                        shot_kind=r.shot.shot_kind.value,  # type: ignore[arg-type]
                        avatar_asset_id=r.shot.avatar_asset_id,
                        avatar_owner_scope=r.shot.avatar_owner_scope,  # type: ignore[arg-type]
                        voice_asset_id=r.shot.voice_asset_id,
                        voice_owner_scope=r.shot.voice_owner_scope,  # type: ignore[arg-type]
                        locale=r.shot.locale or None,
                        target_region=r.shot.target_region,
                        lip_sync_enabled=bool(r.shot.lip_sync_enabled),
                    )
                )
            out = BatchShotDispatchOutput(
                project_id=project_id,
                dispatched=dispatched,
                queued_shot_ids=list(plan.queued_shot_ids),
                total_credits_reserved=sum(reserved_vals) if reserved_vals else None,
                provisional=True,
            )
            await store_idempotency_record(
                session,
                tenant_id=account_context.tenant_id,
                operation="generate_all_shots",
                idempotency_key=idempotency_key,
                request_payload=req_dump,
                response_status=202,
                response_body=out.model_dump(mode="json"),
            )
    except RateLimitExceededError as exc:
        raise _raise_rate_limit(exc) from exc
    except StudioIdempotencyConflictError as exc:
        raise ApiProblem(status=409, code=exc.code, title="Idempotency conflict", detail=str(exc)) from exc
    except (ShotDomainError, VideoProjectNotFound, InvalidVideoProjectTransition) as exc:
        raise _shot_domain_problem(exc) from exc

    for r in results:
        try:
            await publish_video_project_outbox(
                session, dispatch_video_project_step, outbox_id=r.outbox_id
            )
        except (OSError, SQLAlchemyError):
            LOGGER.warning("immediate shot outbox dispatch deferred", exc_info=True)
    return out


@router.patch("/api/v1/video-projects/{project_id}/shots/{shot_id}", response_model=ShotOutput)
async def update_project_shot(
    project_id: UUID,
    shot_id: UUID,
    payload: ShotUpdateRequest,
    session: SessionDependency,
    account_context: AccountContextDependency,
) -> ShotOutput:
    try:
        await enforce_tenant_rate_limit_committed(
            session,
            tenant_id=account_context.tenant_id,
            bucket_key=BUCKET_STUDIO_WRITE,
            limit=settings.studio_write_rate_limit_per_minute,
        )
        async with session.begin():
            from app.domain.video.avatar_rights import AiDisclosureError, TalentLicenseError
            from app.domain.video.locales import (
                LocaleNotSupportedError,
                TargetRegionInvalidError,
                TargetRegionNotEnabledError,
                TargetRegionRequiredError,
            )
            from app.domain.video.shots import ShotKind

            try:
                shot = await VideoShotService(session, tenant_id=account_context.tenant_id).update_shot(
                    project_id,
                    shot_id,
                    ServiceShotUpdateInput(
                        visual_prompt=payload.visual_prompt,
                        voiceover_text=payload.voiceover_text,
                        caption_text=payload.caption_text,
                        duration_seconds=payload.duration_seconds,
                        transition_type=(
                            TransitionType(payload.transition_type)
                            if payload.transition_type is not None
                            else None
                        ),
                        transition_duration_seconds=(
                            (
                                0.4
                                if TransitionType(payload.transition_type) is not TransitionType.NONE
                                else 0.0
                            )
                            if payload.transition_type is not None
                            else None
                        ),
                        bound_fact_ids=(
                            tuple(payload.bound_fact_ids)
                            if payload.bound_fact_ids is not None
                            else None
                        ),
                        shot_kind=ShotKind(payload.shot_kind) if payload.shot_kind is not None else None,
                        avatar_asset_id=payload.avatar_asset_id,
                        avatar_owner_scope=payload.avatar_owner_scope,
                        voice_asset_id=payload.voice_asset_id,
                        voice_owner_scope=payload.voice_owner_scope,
                        locale=payload.locale,
                        target_region=payload.target_region,
                        lip_sync_enabled=payload.lip_sync_enabled,
                    ),
                )
            except (TalentLicenseError, AiDisclosureError) as exc:
                raise ApiProblem(status=exc.http_status, code=exc.code, title=exc.code, detail=str(exc)) from exc
            except (
                LocaleNotSupportedError,
                TargetRegionRequiredError,
                TargetRegionInvalidError,
                TargetRegionNotEnabledError,
            ) as exc:
                raise ApiProblem(status=422, code=exc.code, title=exc.code, detail=str(exc)) from exc
    except RateLimitExceededError as exc:
        raise _raise_rate_limit(exc) from exc
    except (ShotDomainError, VideoProjectNotFound, InvalidVideoProjectTransition) as exc:
        raise _shot_domain_problem(exc) from exc
    return (
        await _build_shot_outputs(
            session, tenant_id=account_context.tenant_id, shots=(shot,)
        )
    )[0]


@router.delete("/api/v1/video-projects/{project_id}/shots/{shot_id}", response_model=ShotListOutput)
async def delete_project_shot(
    project_id: UUID,
    shot_id: UUID,
    session: SessionDependency,
    account_context: AccountContextDependency,
) -> ShotListOutput:
    try:
        await enforce_tenant_rate_limit_committed(
            session,
            tenant_id=account_context.tenant_id,
            bucket_key=BUCKET_STUDIO_WRITE,
            limit=settings.studio_write_rate_limit_per_minute,
        )
        async with session.begin():
            remaining = await VideoShotService(
                session, tenant_id=account_context.tenant_id
            ).archive_shot(project_id, shot_id)
    except RateLimitExceededError as exc:
        raise _raise_rate_limit(exc) from exc
    except (ShotDomainError, VideoProjectNotFound, InvalidVideoProjectTransition) as exc:
        raise _shot_domain_problem(exc) from exc
    return ShotListOutput(
        project_id=project_id,
        total_duration_seconds=sum(s.duration_seconds for s in remaining),
        is_legacy_single_clip=False,
        items=await _build_shot_outputs(
            session, tenant_id=account_context.tenant_id, shots=remaining
        ),
    )


async def _dispatch_single_shot(
    *,
    project_id: UUID,
    shot_id: UUID,
    operation: str,
    regenerate_reason: str | None,
    idempotency_key: str,
    session: AsyncSession,
    tenant_id: UUID,
) -> ShotDispatchOutput | JSONResponse:
    req_dump = {
        "project_id": str(project_id),
        "shot_id": str(shot_id),
        "op": operation,
        "reason": regenerate_reason,
    }
    try:
        await enforce_tenant_rate_limit_committed(
            session,
            tenant_id=tenant_id,
            bucket_key=BUCKET_STUDIO_HIGH_COST,
            limit=settings.studio_high_cost_rate_limit_per_minute,
        )
        async with session.begin():
            cached = await lookup_idempotency_record(
                session,
                tenant_id=tenant_id,
                operation=operation,
                idempotency_key=idempotency_key,
                request_payload=req_dump,
            )
            if cached is not None:
                st, body = cached
                return JSONResponse(status_code=st, content=body)
            from app.application.tenant_quotas import TenantQuotaService

            eff_quota = await TenantQuotaService(
                session, tenant_id=tenant_id
            ).get_effective_quota()
            await enforce_concurrent_project_limit(
                session,
                tenant_id=tenant_id,
                max_concurrent_projects=eff_quota.max_concurrent_projects,
                exclude_project_id=project_id,
            )
            from app.domain.video.avatar_rights import AiDisclosureError, TalentLicenseError
            from app.domain.video.locales import (
                LocaleNotSupportedError,
                TargetRegionInvalidError,
                TargetRegionNotEnabledError,
                TargetRegionRequiredError,
            )

            try:
                res = await VideoShotService(session, tenant_id=tenant_id).dispatch_shot_generation(
                    project_id,
                    shot_id,
                    regenerate_reason=regenerate_reason,
                )
            except (TalentLicenseError, AiDisclosureError) as exc:
                raise ApiProblem(status=exc.http_status, code=exc.code, title=exc.code, detail=str(exc)) from exc
            except (
                LocaleNotSupportedError,
                TargetRegionRequiredError,
                TargetRegionInvalidError,
                TargetRegionNotEnabledError,
            ) as exc:
                raise ApiProblem(status=422, code=exc.code, title=exc.code, detail=str(exc)) from exc
            act_cr, _set_cr, _rel_cr = await PointsLedgerRepository(
                session, tenant_id=tenant_id
            ).get_shot_version_credit_totals(project_id, res.version.id)
            out = ShotDispatchOutput(
                project_id=project_id,
                shot_id=shot_id,
                version=res.version.version_number,
                status=res.version.status.value,
                credits_reserved=int(act_cr) if act_cr > 0 else None,
                provisional=True,
                shot_kind=res.shot.shot_kind.value,  # type: ignore[arg-type]
                avatar_asset_id=res.shot.avatar_asset_id,
                avatar_owner_scope=res.shot.avatar_owner_scope,  # type: ignore[arg-type]
                voice_asset_id=res.shot.voice_asset_id,
                voice_owner_scope=res.shot.voice_owner_scope,  # type: ignore[arg-type]
                locale=res.shot.locale or None,
                target_region=res.shot.target_region,
                lip_sync_enabled=bool(res.shot.lip_sync_enabled),
            )
            await store_idempotency_record(
                session,
                tenant_id=tenant_id,
                operation=operation,
                idempotency_key=idempotency_key,
                request_payload=req_dump,
                response_status=202,
                response_body=out.model_dump(mode="json"),
            )
    except RateLimitExceededError as exc:
        raise _raise_rate_limit(exc) from exc
    except StudioIdempotencyConflictError as exc:
        raise ApiProblem(status=409, code=exc.code, title="Idempotency conflict", detail=str(exc)) from exc
    except (ShotDomainError, VideoProjectNotFound, InvalidVideoProjectTransition) as exc:
        raise _shot_domain_problem(exc) from exc

    try:
        await publish_video_project_outbox(
            session, dispatch_video_project_step, outbox_id=res.outbox_id
        )
    except (OSError, SQLAlchemyError):
        LOGGER.warning("immediate shot outbox dispatch deferred", exc_info=True)
    return out


@router.post(
    "/api/v1/video-projects/{project_id}/shots/{shot_id}/generate",
    response_model=ShotDispatchOutput,
    status_code=status.HTTP_202_ACCEPTED,
)
async def generate_single_shot(
    project_id: UUID,
    shot_id: UUID,
    session: SessionDependency,
    account_context: AccountContextDependency,
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=255)],
) -> ShotDispatchOutput | JSONResponse:
    return await _dispatch_single_shot(
        project_id=project_id,
        shot_id=shot_id,
        operation="generate_shot",
        regenerate_reason=None,
        idempotency_key=idempotency_key,
        session=session,
        tenant_id=account_context.tenant_id,
    )


@router.post(
    "/api/v1/video-projects/{project_id}/shots/{shot_id}/regenerate",
    response_model=ShotDispatchOutput,
    status_code=status.HTTP_202_ACCEPTED,
)
async def regenerate_single_shot(
    project_id: UUID,
    shot_id: UUID,
    session: SessionDependency,
    account_context: AccountContextDependency,
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=255)],
    payload: ShotRegenerateInput | None = None,
) -> ShotDispatchOutput | JSONResponse:
    return await _dispatch_single_shot(
        project_id=project_id,
        shot_id=shot_id,
        operation="regenerate_shot",
        regenerate_reason=payload.reason if payload is not None else None,
        idempotency_key=idempotency_key,
        session=session,
        tenant_id=account_context.tenant_id,
    )


@router.post("/api/v1/video-projects/{project_id}/shots/{shot_id}/cancel", response_model=ShotOutput)
async def cancel_single_shot(
    project_id: UUID,
    shot_id: UUID,
    session: SessionDependency,
    account_context: AccountContextDependency,
) -> ShotOutput:
    try:
        await enforce_tenant_rate_limit_committed(
            session,
            tenant_id=account_context.tenant_id,
            bucket_key=BUCKET_STUDIO_WRITE,
            limit=settings.studio_write_rate_limit_per_minute,
        )
        async with session.begin():
            shot_repo = VideoShotRepository(session, tenant_id=account_context.tenant_id)
            cur = await shot_repo.get_shot(project_id, shot_id)
            if cur is None:
                raise ShotNotFoundError(f"Shot {shot_id} was not found.")
            if cur.status is ShotStatus.SUCCEEDED:
                raise ApiProblem(
                    status=409,
                    code="RUN_FINISHED",
                    title="Shot already finished",
                    detail="Completed shots cannot be cancelled.",
                )
            shot = await VideoShotService(session, tenant_id=account_context.tenant_id).cancel_shot(
                project_id, shot_id
            )
    except RateLimitExceededError as exc:
        raise _raise_rate_limit(exc) from exc
    except (ShotDomainError, VideoProjectNotFound, InvalidVideoProjectTransition) as exc:
        raise _shot_domain_problem(exc) from exc
    return (
        await _build_shot_outputs(
            session, tenant_id=account_context.tenant_id, shots=(shot,)
        )
    )[0]


@router.get(
    "/api/v1/video-projects/{project_id}/shots/{shot_id}/versions",
    response_model=ShotVersionPage,
)
async def list_shot_versions(
    project_id: UUID,
    shot_id: UUID,
    session: SessionDependency,
    account_context: AccountContextDependency,
    cursor: Annotated[str | None, Query(max_length=256)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> ShotVersionPage:
    try:
        all_versions = await VideoShotService(
            session, tenant_id=account_context.tenant_id
        ).list_shot_versions(project_id, shot_id, limit=200)
    except (ShotDomainError, VideoProjectNotFound) as exc:
        raise _shot_domain_problem(exc) from exc

    filtered = sorted(all_versions, key=lambda v: v.version_number, reverse=True)
    if cursor:
        try:
            cur = decode_cursor(cursor)
            cur_ver = int(cur["v"])
        except (StudioCursorInvalidError, KeyError, ValueError) as exc:
            raise ApiProblem(status=422, code="CURSOR_INVALID", title="Invalid cursor", detail="Pagination cursor is invalid.") from exc
        filtered = [v for v in filtered if v.version_number < cur_ver]

    has_more = len(filtered) > limit
    page = filtered[:limit]
    items = [
        ShotVersionOutput(
            version=v.version_number,
            status=v.status.value,
            clip_url=(
                _shot_media_url(project_id, shot_id, v.version_number, "clip")
                if v.clip_storage_path
                else None
            ),
            keyframe_url=(
                _shot_media_url(project_id, shot_id, v.version_number, "keyframe")
                if v.keyframe_storage_path
                else None
            ),
            credits_charged=v.credits_settled,
            error_code=v.error_code,
            created_at=_utc_iso(v.created_at) or "",
        )
        for v in page
    ]
    next_cursor = encode_cursor({"v": page[-1].version_number}) if has_more and page else None
    return ShotVersionPage(items=items, next_cursor=next_cursor, has_more=has_more)


@router.get(
    "/api/v1/video-projects/{project_id}/shots/{shot_id}/versions/{version_number}/media/{media_kind}"
)
async def get_shot_version_media(
    project_id: UUID,
    shot_id: UUID,
    version_number: int,
    media_kind: Literal["clip", "keyframe"],
    session: SessionDependency,
    account_context: AccountContextDependency,
) -> FileResponse:
    """Stream tenant-isolated, waiver-guarded clip or keyframe bytes for a shot version (F-ACC-009)."""
    from app.adapters.storage.tenant_paths import (
        resolve_within_subdir,
        validate_project_storage_path,
    )
    from app.application.points_ledger import (
        ArtifactWaivedNotDeliverableError,
        PointsLedgerService,
    )

    project = await VideoProjectRepository(session, tenant_id=account_context.tenant_id).get(
        project_id
    )
    if project is None:
        raise ApiProblem(
            status=404,
            code="VIDEO_PROJECT_NOT_FOUND",
            title="Project not found",
            detail="The requested video project does not exist.",
        )
    all_versions = await VideoShotRepository(
        session, tenant_id=account_context.tenant_id
    ).list_shot_versions(project_id, shot_id, limit=200)
    target = next((v for v in all_versions if v.version_number == version_number), None)
    if target is None:
        raise ApiProblem(
            status=404,
            code="MEDIA_ASSET_NOT_FOUND",
            title="Shot media not found",
            detail="The requested shot version does not exist.",
        )
    rel_path = (
        target.clip_storage_path if media_kind == "clip" else target.keyframe_storage_path
    )
    stored_sha = target.clip_sha256 if media_kind == "clip" else target.keyframe_sha256
    if not rel_path:
        raise ApiProblem(
            status=404,
            code="MEDIA_ASSET_NOT_FOUND",
            title="Shot media not found",
            detail="No media file is available for this shot version.",
        )
    safe_rel = validate_project_storage_path(
        rel_path,
        tenant_id=account_context.tenant_id,
        project_id=project_id,
    )
    if safe_rel is None:
        raise ApiProblem(
            status=404,
            code="MEDIA_ASSET_NOT_FOUND",
            title="Shot media not found",
            detail="The requested shot media is unavailable.",
        )
    output_root = Path(settings.video_project_output_dir).resolve()
    expected_subdir = (
        f"tenants/{account_context.tenant_id}/{project_id}"
        if safe_rel.startswith("tenants/")
        else f"{project_id}"
    )
    materialized = await _object_store(output_root).materialize(safe_rel)
    resolved = (
        resolve_within_subdir(output_root, expected_subdir, materialized)
        if materialized is not None
        else None
    )
    if resolved is None:
        raise ApiProblem(
            status=404,
            code="MEDIA_ASSET_NOT_FOUND",
            title="Shot media not found",
            detail="The requested shot media is unavailable.",
        )
    try:
        await PointsLedgerService(
            session, tenant_id=account_context.tenant_id
        ).assert_shot_version_media_deliverable(
            project_id,
            shot_version_id=target.id,
            file_path=resolved,
            stored_sha256=stored_sha,
        )
    except ArtifactWaivedNotDeliverableError as exc:
        raise ApiProblem(
            status=409,
            code=exc.code,
            title="Artifact not deliverable",
            detail=str(exc),
        ) from exc
    if media_kind == "clip":
        media_type = "video/mp4"
    else:
        suffix = resolved.suffix.lower()
        media_type = {
            ".png": "image/png",
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".webp": "image/webp",
        }.get(suffix, "image/png")
    return FileResponse(
        resolved,
        media_type=media_type,
        filename=resolved.name,
        content_disposition_type="inline",
        headers={
            "Cache-Control": "private, max-age=300",
            "X-Content-Type-Options": "nosniff",
        },
    )


# =========================================================================
# 5. gates_assembly_delivery (ordinary member allowed on creation gates)
# =========================================================================


@router.post(
    "/api/v1/video-projects/{project_id}/gates/{gate_key}",
    response_model=StudioProjectDetailOutput,
)
async def decide_project_gate(
    project_id: UUID,
    gate_key: GateKeyLiteral,
    payload: GateDecisionInput,
    request: Request,
    session: SessionDependency,
    account_context: AccountContextDependency,
) -> StudioProjectDetailOutput:
    gate_map: dict[GateKeyLiteral, GateKey] = {
        "script": GateKey.SCRIPT,
        "keyframes": GateKey.KEYFRAME,
        "clips": GateKey.CLIP,
        "final": GateKey.FINAL,
    }
    try:
        await enforce_tenant_rate_limit_committed(
            session,
            tenant_id=account_context.tenant_id,
            bucket_key=BUCKET_STUDIO_WRITE,
            limit=settings.studio_write_rate_limit_per_minute,
        )
        async with session.begin():
            project = await VideoProjectRunner(session).decide_gate(
                project_id,
                decision=payload.decision,
                rationale=payload.rationale,
                actor_id=_actor_id(request, account_context),
            )
            await VideoShotRepository(
                session, tenant_id=account_context.tenant_id
            ).append_stream_event(
                project_id,
                EVENT_GATE_DECIDED,
                build_gate_decided_payload(
                    gate_key=gate_map[gate_key].value if gate_key in gate_map else gate_key,
                    decision=payload.decision,
                    rationale=payload.rationale,
                ),
            )
            return await _project_detail_out(session, project, tenant_id=account_context.tenant_id)
    except RateLimitExceededError as exc:
        raise _raise_rate_limit(exc) from exc
    except VideoProjectNotFound as exc:
        raise ApiProblem(status=404, code="VIDEO_PROJECT_NOT_FOUND", title="Project not found", detail=str(exc)) from exc
    except (InvalidVideoProjectTransition, VideoProjectRevisionConflict) as exc:
        raise ApiProblem(status=409, code=exc.code, title="Gate decision rejected", detail=str(exc)) from exc


@router.post(
    "/api/v1/video-projects/{project_id}/assemble",
    response_model=AssembleDispatchOutput,
    status_code=status.HTTP_202_ACCEPTED,
)
async def assemble_final_video(
    project_id: UUID,
    session: SessionDependency,
    account_context: AccountContextDependency,
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=255)],
    payload: AssembleInput | None = None,
) -> AssembleDispatchOutput | JSONResponse:
    req_dump = payload.model_dump(mode="json") if payload is not None else {}
    try:
        # Rework #1: commit rate-limit counter independently BEFORE business transaction.
        await enforce_tenant_rate_limit_committed(
            session,
            tenant_id=account_context.tenant_id,
            bucket_key=BUCKET_STUDIO_HIGH_COST,
            limit=settings.studio_high_cost_rate_limit_per_minute,
        )
        async with session.begin():
            cached = await lookup_idempotency_record(
                session,
                tenant_id=account_context.tenant_id,
                operation="assemble_final",
                idempotency_key=idempotency_key,
                request_payload=req_dump,
            )
            if cached is not None:
                st, body = cached
                return JSONResponse(status_code=st, content=body)

            repo = VideoProjectRepository(session, tenant_id=account_context.tenant_id)
            project = await repo.get_for_update(project_id)
            if project is None:
                raise VideoProjectNotFound(str(project_id))
            if project.cancelled_at is not None or project.cancel_requested_at is not None:
                raise ProjectCancelledError("This project has been cancelled.")
            shots = await VideoShotRepository(
                session, tenant_id=account_context.tenant_id
            ).list_shots(project_id)
            if not shots or any(s.status is not ShotStatus.SUCCEEDED for s in shots):
                raise ShotsIncompleteError("Complete all shots before assembling the final video.")
            target_dur = int(project.target_duration_seconds or 15)
            total_dur = sum(s.duration_seconds for s in shots)
            if total_dur != target_dur:
                raise ShotDurationSumMismatchError(
                    f"Sum of shot durations ({total_dur}s) must equal target ({target_dur}s)."
                )

            from app.domain.video.avatar_rights import (
                AiDisclosureError,
                resolve_project_ai_disclosure_policy,
            )
            from app.domain.video.locales import (
                TargetRegionInvalidError,
                TargetRegionNotEnabledError,
                TargetRegionRequiredError,
                validate_enabled_target_region,
            )

            try:
                disc_pol = resolve_project_ai_disclosure_policy(project=project, shots=shots)
                if disc_pol is not None:
                    validate_enabled_target_region(disc_pol.target_region, required=True)
            except AiDisclosureError as exc:
                raise ApiProblem(
                    status=exc.http_status, code=exc.code, title=exc.code, detail=str(exc)
                ) from exc
            except (
                TargetRegionRequiredError,
                TargetRegionInvalidError,
                TargetRegionNotEnabledError,
            ) as exc:
                raise ApiProblem(
                    status=422, code=exc.code, title=exc.code, detail=str(exc)
                ) from exc

            # B4 rework #3c: reinstate waived/frozen shots reused alongside new shots
            # under the tenant lock before dispatching assembly.
            used_sv_ids = [s.current_version_id for s in shots if s.current_version_id is not None]
            if used_sv_ids:
                from app.application.points_ledger import PointsLedgerService
                from app.ports.points_ledger import InsufficientCreditsError

                try:
                    await PointsLedgerService(
                        session, tenant_id=account_context.tenant_id
                    ).reinstate_waived_shots_for_assembly(
                        project_id,
                        used_sv_ids,
                        require_non_waived_change=True,
                    )
                except InsufficientCreditsError as exc:
                    raise ApiProblem(
                        status=409,
                        code="INSUFFICIENT_CREDITS",
                        title="Insufficient credits",
                        detail=str(exc),
                    ) from exc

            brief_updates: dict[str, Any] = {"multishot_assemble": True}
            if payload is not None:
                if payload.transition_type is not None:
                    brief_updates["transition_type"] = payload.transition_type
                if payload.voice_id is not None:
                    brief_updates["voice_id"] = payload.voice_id
                brief_updates["enable_background_music"] = payload.enable_background_music
            started = project.start_multishot_assembly(brief_updates=brief_updates)
            await repo.save(started)

            outbox_repo = VideoProjectOutboxRepository(
                session, tenant_id=account_context.tenant_id
            )
            dispatch_seq = await outbox_repo.next_dispatch_seq(project_id, started.revision)
            outbox = await outbox_repo.enqueue(
                project_id,
                step_key=StepKey.ASSEMBLE_FINAL.value,
                project_revision=started.revision,
                dispatch_seq=dispatch_seq,
                task_name=VIDEO_PROJECT_TASK_NAME,
                extra_payload={"multishot_assemble": True},
            )
            summary = await PointsLedgerRepository(
                session, tenant_id=account_context.tenant_id
            ).get_project_summary(project_id)
            out = AssembleDispatchOutput(
                project_id=project_id,
                status="running",
                credits_reserved=(
                    int(summary.credits_reserved_active)
                    if summary.entry_count > 0
                    else None
                ),
                provisional=True,
            )
            await store_idempotency_record(
                session,
                tenant_id=account_context.tenant_id,
                operation="assemble_final",
                idempotency_key=idempotency_key,
                request_payload=req_dump,
                response_status=202,
                response_body=out.model_dump(mode="json"),
            )
    except RateLimitExceededError as exc:
        raise _raise_rate_limit(exc) from exc
    except StudioIdempotencyConflictError as exc:
        raise ApiProblem(status=409, code=exc.code, title="Idempotency conflict", detail=str(exc)) from exc
    except (ShotDomainError, VideoProjectNotFound, InvalidVideoProjectTransition) as exc:
        raise _shot_domain_problem(exc) from exc

    try:
        await publish_video_project_outbox(
            session, dispatch_video_project_step, outbox_id=outbox.id
        )
    except (OSError, SQLAlchemyError):
        LOGGER.warning("immediate assemble outbox dispatch deferred", exc_info=True)
    return out


# =========================================================================
# 6. media_assets (seller-sanitized views)
# =========================================================================


def _derive_media_aspect_ratio(
    record: MediaAssetRecord,
    *,
    project_brief: dict[str, Any] | None,
) -> str | None:
    if record.asset_kind in {"voiceover_audio", "subtitle_track"}:
        return None
    if record.width and record.height and record.width > 0 and record.height > 0:
        ratio = record.width / record.height
        if abs(ratio - (9 / 16)) <= 0.03 * (9 / 16):
            return "9:16"
        if abs(ratio - (16 / 9)) <= 0.03 * (16 / 9):
            return "16:9"
        if abs(ratio - 1.0) <= 0.03:
            return "1:1"
        g = math.gcd(int(record.width), int(record.height))
        return f"{int(record.width) // g}:{int(record.height) // g}"
    if isinstance(project_brief, dict):
        ar = project_brief.get("aspect_ratio")
        if isinstance(ar, str) and ar in {"9:16", "16:9", "1:1"}:
            return ar
    return None


def _studio_asset_item(
    record: MediaAssetRecord,
    *,
    now: datetime,
    source_project_title: str | None = None,
    thumbnail_url: str | None = None,
    aspect_ratio: str | None = None,
    waiver_blocked: bool = False,
) -> StudioMediaAssetItem:
    availability = resolve_media_asset_availability(
        asset_kind=record.asset_kind,
        storage_status=record.storage_status,
        review_verdict=record.review_verdict,
        rights_status=record.rights_status,
        rights_expires_at=record.rights_expires_at,
        archived_at=record.archived_at,
        now=now,
        waiver_blocked=waiver_blocked,
    )
    return StudioMediaAssetItem(
        id=record.id,
        title=record.title,
        asset_kind=record.asset_kind,
        source_project_id=record.source_project_id,
        source_project_title=source_project_title,
        duration_seconds=record.duration_seconds,
        mime_type=record.mime_type,
        file_url=f"/api/v1/media-assets/{record.id}/file",
        thumbnail_url=thumbnail_url,
        aspect_ratio=aspect_ratio,
        downloadable=availability.downloadable,
        download_block_reason=availability.download_block_reason,
        reusable=availability.reusable,
        reuse_block_reason=availability.reuse_block_reason,
        tags=list(record.tags or []),
        created_at=_utc_iso(record.created_at) or "",
    )


async def _studio_asset_items(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    records: Sequence[MediaAssetRecord],
    now: datetime,
) -> list[StudioMediaAssetItem]:
    if not records:
        return []
    asset_ids = [r.id for r in records]
    project_ids = {r.source_project_id for r in records}
    proj_map: dict[UUID, tuple[str, dict[str, Any] | None]] = {}
    if project_ids:
        proj_rows = await session.execute(
            select(VideoProjectRecord.id, VideoProjectRecord.title, VideoProjectRecord.brief).where(
                VideoProjectRecord.tenant_id == tenant_id,
                VideoProjectRecord.id.in_(project_ids),
            )
        )
        for pid, title, brief in proj_rows.all():
            proj_map[pid] = (str(title), brief if isinstance(brief, dict) else None)

    proxy_thumb_ids = set(
        (
            await session.scalars(
                select(AssetRenditionRecord.asset_id).where(
                    AssetRenditionRecord.asset_id.in_(asset_ids),
                    AssetRenditionRecord.rendition_role == "proxy_thumbnail",
                    AssetRenditionRecord.storage_status != "missing_artifact",
                )
            )
        ).all()
    )

    video_project_ids = {
        r.source_project_id
        for r in records
        if r.asset_kind in {"final_video", "video_clip"} and r.id not in proxy_thumb_ids
    }
    fallback_thumb_by_project: dict[UUID, UUID] = {}
    if video_project_ids:
        fb_rows = await session.execute(
            select(
                MediaAssetRecord.source_project_id,
                MediaAssetRecord.id,
                MediaAssetRecord.asset_kind,
                MediaAssetRecord.created_at,
            )
            .where(
                MediaAssetRecord.tenant_id == tenant_id,
                MediaAssetRecord.source_project_id.in_(video_project_ids),
                MediaAssetRecord.asset_kind.in_(("thumbnail_image", "keyframe_image")),
                MediaAssetRecord.archived_at.is_(None),
                MediaAssetRecord.storage_status != "missing_artifact",
            )
            .order_by(MediaAssetRecord.created_at.desc(), MediaAssetRecord.id.desc())
        )
        # Prefer thumbnail_image over keyframe_image (latest first within each kind).
        by_proj_kind: dict[tuple[UUID, str], UUID] = {}
        for pid, aid, kind, _ts in fb_rows.all():
            by_proj_kind.setdefault((pid, str(kind)), aid)
        for pid in video_project_ids:
            chosen = by_proj_kind.get((pid, "thumbnail_image")) or by_proj_kind.get(
                (pid, "keyframe_image")
            )
            if chosen is not None:
                fallback_thumb_by_project[pid] = chosen

    from app.application.points_ledger import PointsLedgerService

    waiver_blocked_ids = await PointsLedgerService(
        session, tenant_id=tenant_id
    ).batch_media_asset_waiver_blocked(records)

    out: list[StudioMediaAssetItem] = []
    for record in records:
        proj_info = proj_map.get(record.source_project_id)
        proj_title = proj_info[0] if proj_info is not None else None
        proj_brief = proj_info[1] if proj_info is not None else None
        if record.id in proxy_thumb_ids:
            thumb_url: str | None = f"/api/v1/media-assets/{record.id}/file?rendition=proxy_thumbnail"
        elif (
            record.asset_kind in {"keyframe_image", "thumbnail_image"}
            and record.storage_status != "missing_artifact"
        ):
            thumb_url = f"/api/v1/media-assets/{record.id}/file"
        elif record.asset_kind in {"final_video", "video_clip"}:
            fb_id = fallback_thumb_by_project.get(record.source_project_id)
            thumb_url = f"/api/v1/media-assets/{fb_id}/file" if fb_id is not None else None
        else:
            thumb_url = None
        aspect = _derive_media_aspect_ratio(record, project_brief=proj_brief)
        out.append(
            _studio_asset_item(
                record,
                now=now,
                source_project_title=proj_title,
                thumbnail_url=thumb_url,
                aspect_ratio=aspect,
                waiver_blocked=record.id in waiver_blocked_ids,
            )
        )
    return out


@router.get("/api/v1/studio/media-assets", response_model=StudioMediaAssetPage)
async def list_studio_media_assets(
    session: SessionDependency,
    account_context: AccountContextDependency,
    cursor: Annotated[str | None, Query(max_length=256)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 24,
    asset_kind: Annotated[MediaAssetKind | None, Query()] = None,
    product_id: Annotated[UUID | None, Query()] = None,
    q: Annotated[str | None, Query(max_length=120)] = None,
    include_archived: Annotated[bool, Query()] = False,
) -> StudioMediaAssetPage:
    try:
        items, next_cursor, has_more = await MediaAssetRepository(session).search(
            product_id=product_id,
            asset_kind=asset_kind,
            include_archived=include_archived,
            query_text=q,
            cursor=cursor,
            limit=limit,
        )
    except MediaAssetError as exc:
        raise ApiProblem(status=422, code=exc.code, title="Invalid asset query", detail=str(exc)) from exc
    now = datetime.now(UTC)
    return StudioMediaAssetPage(
        items=await _studio_asset_items(
            session,
            tenant_id=account_context.tenant_id,
            records=items,
            now=now,
        ),
        next_cursor=next_cursor,
        has_more=has_more,
    )


@router.get("/api/v1/studio/media-assets/{asset_id}", response_model=StudioMediaAssetDetail)
async def get_studio_media_asset(
    asset_id: UUID,
    session: SessionDependency,
    account_context: AccountContextDependency,
) -> StudioMediaAssetDetail:
    try:
        asset, _renditions, _events = await MediaAssetService(session).get_detail(asset_id)
    except MediaAssetNotFoundError as exc:
        raise ApiProblem(
            status=404,
            code=exc.code,
            title="Media asset not found",
            detail="The requested media asset does not exist.",
        ) from exc
    base = (
        await _studio_asset_items(
            session,
            tenant_id=account_context.tenant_id,
            records=(asset,),
            now=datetime.now(UTC),
        )
    )[0]
    return StudioMediaAssetDetail(
        **base.model_dump(),
        content_hash=asset.sha256,
        known_unknowns=[],
    )


@router.post(
    "/api/v1/studio/media-assets/{asset_id}/reuse",
    response_model=StudioProjectDetailOutput,
    status_code=status.HTTP_201_CREATED,
)
async def reuse_media_asset_in_project(
    asset_id: UUID,
    payload: AssetReuseInput,
    request: Request,
    session: SessionDependency,
    account_context: AccountContextDependency,
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=255)],
) -> StudioProjectDetailOutput | JSONResponse:
    from app.domain.video.media_assets import ReusedAssetSelection

    output_root = Path(settings.video_project_output_dir).resolve()
    store = _object_store(output_root)
    req_dump = {"asset_id": str(asset_id), **payload.model_dump(mode="json")}
    try:
        await enforce_tenant_rate_limit_committed(
            session,
            tenant_id=account_context.tenant_id,
            bucket_key=BUCKET_STUDIO_WRITE,
            limit=settings.studio_write_rate_limit_per_minute,
        )
        async with session.begin():
            cached = await lookup_idempotency_record(
                session,
                tenant_id=account_context.tenant_id,
                operation="reuse_asset",
                idempotency_key=idempotency_key,
                request_payload=req_dump,
            )
            if cached is not None:
                st, body = cached
                return JSONResponse(status_code=st, content=body)

            asset_svc = MediaAssetService(session, output_root=output_root, object_store=store)
            record, _r, _e = await asset_svc.get_detail(asset_id)
            role_opt = default_reuse_role_for_kind(record.asset_kind)
            if role_opt is None:
                raise ApiProblem(
                    status=422,
                    code="MEDIA_ASSET_UNAVAILABLE",
                    title="Media asset cannot be reused",
                    detail="Unsupported media asset kind for project reuse.",
                )
            role: MediaAssetReuseRole = role_opt
            await asset_svc.validate_and_resolve_reuse(
                (ReusedAssetSelection(asset_id=asset_id, role=role),),
                actor_id=_actor_id(request, account_context),
                record_event=False,
            )
            now = datetime.now(UTC)
            project = VideoProject.create(
                scene=SceneKey.FAST_MODE,
                title=payload.title,
                brief={
                    "prompt": payload.title,
                    "aspect_ratio": payload.aspect_ratio,
                    "duration_seconds": payload.target_duration_seconds,
                    "reused_asset_ids": [str(asset_id)],
                },
                now=now,
                fact_binding_mode=FactBindingMode.EXEMPT,
                created_by_user_id=_actor_id(request, account_context),
                target_duration_seconds=payload.target_duration_seconds,
                context_pointers={"tenant_id": str(account_context.tenant_id)},
                sell_price_card_version=settings.sell_price_card_version,
            )
            await VideoProjectRepository(session, tenant_id=account_context.tenant_id).add(project)
            await VideoShotRepository(session, tenant_id=account_context.tenant_id).append_stream_event(
                project.id,
                EVENT_PROJECT_CREATED,
                build_project_created_payload(
                    title=project.title,
                    status=derive_studio_project_status(project, ()).value,
                    target_duration_seconds=payload.target_duration_seconds,
                    aspect_ratio=payload.aspect_ratio,
                    shot_count=0,
                    storyboard_id=None,
                ),
                occurred_at=now,
            )
            out = await _project_detail_out(session, project, tenant_id=account_context.tenant_id)
            await store_idempotency_record(
                session,
                tenant_id=account_context.tenant_id,
                operation="reuse_asset",
                idempotency_key=idempotency_key,
                request_payload=req_dump,
                response_status=201,
                response_body=out.model_dump(mode="json"),
            )
    except RateLimitExceededError as exc:
        raise _raise_rate_limit(exc) from exc
    except StudioIdempotencyConflictError as exc:
        raise ApiProblem(status=409, code=exc.code, title="Idempotency conflict", detail=str(exc)) from exc
    except MediaAssetNotFoundError as exc:
        raise ApiProblem(status=404, code=exc.code, title="Media asset not found", detail=str(exc)) from exc
    except (MediaAssetReviewNotPassedError, MediaAssetRightsBlockedError) as exc:
        raise ApiProblem(status=403, code=exc.code, title="Asset reuse blocked", detail=str(exc)) from exc
    except ArtifactWaivedNotDeliverableError as exc:
        raise ApiProblem(
            status=409,
            code=exc.code,
            title="Artifact not deliverable",
            detail=str(exc),
        ) from exc
    except MediaAssetError as exc:
        raise ApiProblem(status=422, code=exc.code, title="Invalid asset reuse", detail=str(exc)) from exc
    return out


# =========================================================================
# 7. credits/estimate (B3 provisional; aligned with B2 provider-rounded seconds)
# =========================================================================


@router.post("/api/v1/credits/estimate", response_model=CreditEstimateOutput)
async def estimate_credits(
    payload: CreditEstimateInput,
    session: SessionDependency,
    account_context: AccountContextDependency,
) -> CreditEstimateOutput:
    try:
        await enforce_tenant_rate_limit_committed(
            session,
            tenant_id=account_context.tenant_id,
            bucket_key=BUCKET_STUDIO_WRITE,
            limit=settings.studio_write_rate_limit_per_minute,
        )
        from app.adapters.db.tenant_repository import TenantRepository
        from app.application.studio_credits import ShotEstimateSpec

        tenant_row = await TenantRepository(session).get_tenant(account_context.tenant_id)
        parsed_specs = (
            [
                ShotEstimateSpec(
                    duration_seconds=s.duration_seconds,
                    shot_kind=s.shot_kind,
                    lip_sync_enabled=s.lip_sync_enabled,
                )
                for s in payload.shot_specs
            ]
            if payload.shot_specs is not None
            else None
        )
        res = await estimate_studio_credits_with_balance(
            session,
            tenant_id=account_context.tenant_id,
            billing_account_id=tenant_row.billing_account_id if tenant_row else None,
            target_duration_seconds=payload.target_duration_seconds,
            aspect_ratio=payload.aspect_ratio,
            shot_count=payload.shot_count,
            quality_tier=payload.quality_tier,
            include_voiceover=payload.include_voiceover,
            shot_durations=payload.shot_durations,
            shot_specs=parsed_specs,
            scope=payload.scope,
        )
    except RateLimitExceededError as exc:
        raise _raise_rate_limit(exc) from exc
    except PriceSpecNotFoundError as exc:
        raise ApiProblem(status=422, code=exc.code, title="Specification unavailable", detail=str(exc)) from exc
    except (ShotDurationInvalidError, ShotDurationSumMismatchError) as exc:
        raise ApiProblem(status=422, code=exc.code, title="Invalid shot durations", detail=str(exc)) from exc
    return CreditEstimateOutput(
        estimated_credits=res.estimated_credits,
        breakdown=[
            CreditEstimateBreakdownItem(
                item_key=item.item_key,
                label=item.label,
                credits=item.credits,
            )
            for item in res.breakdown
        ],
        price_card_version=res.price_card_version,
        provisional=res.provisional,
        available_credits=res.available_credits,
        sufficient_balance=res.sufficient_balance,
    )


# =========================================================================
# 8. studio_metadata
# =========================================================================


@router.get("/api/v1/studio/metadata", response_model=StudioMetadataOutput)
async def get_studio_metadata(
    session: SessionDependency,
    account_context: AccountContextDependency,
) -> StudioMetadataOutput:
    if settings.studio_feature_avatar_dubbing:
        from app.application.talent_rights import TalentRightsService

        authorized_voices = await TalentRightsService(
            session, tenant_id=account_context.tenant_id
        ).list_authorized_platform_assets(subject_type="voice")
        voice_items = [
            StudioVoiceItem(
                id=str(v.id),
                label=v.display_label,
                language=v.supported_locales[0] if v.supported_locales else "zh-CN",
            )
            for v in authorized_voices
        ]
    else:
        voice_items = [
            StudioVoiceItem(id="voice-warm-zh-1", label="温暖女声", language="zh-CN"),
            StudioVoiceItem(id="voice-clear-en-1", label="Clear Studio Voice", language="en-US"),
        ]
    return StudioMetadataOutput(
        durations_seconds=[15, 30],
        aspect_ratios=["9:16", "16:9", "1:1"],
        quality_tiers=[
            StudioOptionItem(key="standard", label="标准画质"),
            StudioOptionItem(key="high", label="高清画质"),
        ],
        transitions=[
            StudioOptionItem(key="none", label="无转场"),
            StudioOptionItem(key="fade", label="淡入淡出"),
            StudioOptionItem(key="dissolve", label="柔和叠化"),
            StudioOptionItem(key="wipe_left", label="向左擦除"),
            StudioOptionItem(key="slide_left", label="向左滑动"),
        ],
        voices=voice_items,
        upload_limits=StudioUploadLimitsOutput(
            image_max_bytes=settings.studio_upload_image_max_bytes,
            video_max_bytes=settings.studio_upload_video_max_bytes,
            image_mime_types=sorted(IMAGE_MIME_TYPES),
            video_mime_types=sorted(VIDEO_MIME_TYPES),
        ),
        feature_flags=StudioFeatureFlagsOutput(
            reference_video_intent=settings.viral_replication_enabled,
            viral_replication=settings.viral_replication_enabled,
            batch_variants=settings.studio_feature_batch_variants,
            multi_aspect_ratio=settings.studio_feature_multi_aspect_ratio,
            avatar_dubbing=settings.studio_feature_avatar_dubbing,
            ticket_auth=settings.web_ticket_auth_enabled,
        ),
        links=StudioLinksOutput(
            billing_manage_url=settings.studio_billing_manage_url.strip() or None,
            help_url=settings.studio_help_url.strip() or None,
            terms_url=settings.studio_terms_url.strip() or None,
            privacy_url=settings.studio_privacy_url.strip() or None,
        ),
    )
