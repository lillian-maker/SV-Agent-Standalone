from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.domain.video.assets import AssetKind, StorageSyncState, VideoProjectAsset
from app.domain.video.contracts import scene_requires_motion_video
from app.domain.video.media_assets import MediaAssetReuseRole
from app.domain.video.projects import VideoProject, VideoProjectStatus, VideoStepStatus
from app.domain.video.scenes import SceneDefinition, SceneInputKind, SceneKey


class SceneInputOutput(BaseModel):
    key: str
    label: str
    kind: SceneInputKind
    asset_kind: str | None
    required: bool


class SceneStepOutput(BaseModel):
    key: str
    label: str
    gate_after: str | None
    provider_kind: str | None


class VideoSceneOutput(BaseModel):
    key: SceneKey
    code: str
    label: str
    description: str
    inputs: list[SceneInputOutput]
    steps: list[SceneStepOutput]
    fact_binding_required: bool = True


class ReusedAssetInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    asset_id: UUID
    role: MediaAssetReuseRole


class VideoProjectInput(BaseModel):
    scene_key: SceneKey
    title: str = Field(min_length=1, max_length=500)
    brief: dict[str, Any] = Field(default_factory=dict)
    product_id: UUID | None = None
    fact_snapshot_id: UUID | None = None
    selected_fact_ids: list[UUID] | None = None
    excluded_fact_ids: list[UUID] = Field(default_factory=list)
    reused_assets: list[ReusedAssetInput] = Field(default_factory=list, max_length=4)
    context_pointers: dict[str, Any] | None = None


class VideoProjectDuplicateInput(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=500)
    product_id: UUID | None = None
    fact_snapshot_id: UUID | None = None
    selected_fact_ids: list[UUID] | None = None
    excluded_fact_ids: list[UUID] | None = None


class VideoProjectBriefUpdateInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, min_length=1, max_length=500)
    brief: dict[str, Any] = Field(default_factory=dict)


class VideoProjectStepOutput(BaseModel):
    key: str
    label: str
    gate_after: str | None
    status: VideoStepStatus
    output: dict[str, Any] | None
    error_code: str | None
    error_message: str | None
    started_at: datetime | None
    finished_at: datetime | None


class VideoProjectBudgetOutput(BaseModel):
    usage: dict[str, float]
    limits: dict[str, float]
    remaining: dict[str, float | None]
    exhausted: bool
    exceeded_dimensions: list[str] = Field(default_factory=list)
    credits_reserved: int = 0
    credits_settled: int = 0
    credits_released: int = 0
    estimated_cost_cny: str | None = None
    price_card_version: str | None = None
    price_card_versions: list[str] = Field(default_factory=list)
    pricing_mode: Literal["synthetic", "live", "legacy_unpriced"] = "legacy_unpriced"
    is_legacy_unpriced: bool = False
    live_charge_enabled: bool = False


class PointsLedgerEntryOutput(BaseModel):
    id: UUID
    sequence: int
    reservation_id: UUID
    entry_type: Literal["reserve", "settle", "release"]
    scope_type: Literal["video_project", "script_generation", "standalone"]
    step_key: str | None = None
    operation: Literal["text", "image", "video", "tts"]
    provider: str
    model: str
    price_card_version: str
    pricing_mode: Literal["synthetic", "live"]
    live_charge_applied: bool
    credits: int
    estimated_cost_cny: str
    cost_per_credit_cny: str
    units: dict[str, Any]
    outcome: str
    reason_code: str | None = None
    reporting_mode: str
    cost_cap_breach_post_hoc: bool = False
    usage_estimated: bool = False
    created_at: datetime


class VideoProjectLedgerOutput(BaseModel):
    project_id: UUID
    entry_count: int
    credits_reserved_active: int
    credits_settled: int
    credits_released: int
    estimated_cost_cny: str | None
    price_card_versions: list[str]
    pricing_mode: Literal["synthetic", "live", "legacy_unpriced"]
    is_legacy_unpriced: bool
    live_charge_enabled: bool
    entries: list[PointsLedgerEntryOutput]


class VideoProjectAssetOutput(BaseModel):
    id: UUID
    kind: AssetKind
    sha256: str
    mime_type: str
    size_bytes: int
    duration_seconds: float | None
    width: int | None
    height: int | None
    video_codec: str | None
    has_audio: bool | None
    created_at: datetime
    storage_sync: StorageSyncState = "local_only"


class VideoProjectOutput(BaseModel):
    id: UUID
    scene_key: SceneKey
    title: str
    brief: dict[str, Any]
    status: VideoProjectStatus
    current_step_index: int
    steps: list[VideoProjectStepOutput]
    revision: int
    created_at: datetime
    updated_at: datetime
    assets: list[VideoProjectAssetOutput]
    product_id: UUID | None = None
    fact_snapshot_id: UUID | None = None
    fact_binding_mode: Literal["bound", "exempt", "legacy_unbound"] = "legacy_unbound"
    selected_fact_ids: list[UUID] = Field(default_factory=list)
    excluded_fact_ids: list[UUID] = Field(default_factory=list)
    context_pointers: dict[str, Any] = Field(default_factory=dict)


class VideoProjectReceiptOutput(BaseModel):
    sequence: int
    event_type: str
    payload: dict[str, Any]
    created_at: datetime


class VideoProjectSkipInput(BaseModel):
    reason: str = Field(min_length=1, max_length=2000)


class VideoProjectDecisionInput(BaseModel):
    decision: Literal["approved", "rejected", "revise"]
    rationale: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def revise_requires_rationale(self) -> "VideoProjectDecisionInput":
        if self.decision == "revise" and (
            self.rationale is None or not self.rationale.strip()
        ):
            raise ValueError("revise requires a rationale")
        return self


class MotionReferencePresetInput(BaseModel):
    preset_key: str = Field(min_length=1, max_length=128, pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._-]*$")
    label: str = Field(min_length=1, max_length=160)
    description: str = Field(default="", max_length=1000)
    duration_seconds: float = Field(gt=0, le=300)
    object_key: str = Field(min_length=1, max_length=512)
    storage_scope: str = Field(default="tenant", max_length=16)


class MotionReferencePresetOutput(BaseModel):
    key: str
    label: str
    description: str
    duration_seconds: float
    object_key: str
    storage_scope: Literal["tenant", "raw"]


class MotionReferenceUploadOutput(BaseModel):
    filename: str
    sha256: str
    size_bytes: int
    duration_seconds: float | None
    width: int | None
    height: int | None
    object_key: str
    download_path: str
    storage_backend: Literal["cos", "local", "local_only_degraded"]


def video_scene_output(scene: SceneDefinition) -> VideoSceneOutput:
    requires_motion = scene_requires_motion_video(scene.key)
    return VideoSceneOutput(
        key=scene.key,
        code=scene.code,
        label=scene.label,
        description=scene.description,
        inputs=[
            SceneInputOutput(
                key=item.key,
                label=item.label,
                kind=item.kind,
                asset_kind=item.asset_kind,
                required=item.required
                or (item.key == "motion_video_url" and requires_motion),
            )
            for item in scene.inputs
        ],
        steps=[
            SceneStepOutput(
                key=step.key.value,
                label=step.label,
                gate_after=step.gate_after.value if step.gate_after else None,
                provider_kind=(
                    step.provider_kind.value if step.provider_kind is not None else None
                ),
            )
            for step in scene.steps
        ],
        fact_binding_required=scene.fact_binding_required,
    )


def video_project_output(project: VideoProject) -> VideoProjectOutput:
    return VideoProjectOutput(
        id=project.id,
        scene_key=project.scene,
        title=project.title,
        brief=project.brief,
        status=project.status,
        current_step_index=project.current_step_index,
        steps=[
            VideoProjectStepOutput(
                key=step.key.value,
                label=step.label,
                gate_after=step.gate_after.value if step.gate_after else None,
                status=step.status,
                output=step.output,
                error_code=step.error_code,
                error_message=step.error_message,
                started_at=step.started_at,
                finished_at=step.finished_at,
            )
            for step in project.steps
        ],
        revision=project.revision,
        created_at=project.created_at,
        updated_at=project.updated_at,
        assets=[video_project_asset_output(asset) for asset in project.assets],
        product_id=project.product_id,
        fact_snapshot_id=project.fact_snapshot_id,
        fact_binding_mode=project.fact_binding_mode.value,
        selected_fact_ids=list(project.selected_fact_ids),
        excluded_fact_ids=list(project.excluded_fact_ids),
        context_pointers=dict(project.context_pointers or {}),
    )


def video_project_asset_output(
    asset: VideoProjectAsset,
) -> VideoProjectAssetOutput:
    return VideoProjectAssetOutput(
        id=asset.id,
        kind=asset.kind,
        sha256=asset.sha256,
        mime_type=asset.mime_type,
        size_bytes=asset.size_bytes,
        duration_seconds=asset.duration_seconds,
        width=asset.width,
        height=asset.height,
        video_codec=asset.video_codec,
        has_audio=asset.has_audio,
        created_at=asset.created_at,
        storage_sync=asset.storage_sync,
    )
