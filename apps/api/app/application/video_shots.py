"""Commit-free application service for unified storyboard→shots orchestration (B2 / AD-3)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.points_ledger_repository import PointsLedgerRepository
from app.adapters.db.repositories import ProductRepository, ScriptRepository
from app.adapters.db.video_project_outbox_repository import VideoProjectOutboxRepository
from app.adapters.db.video_project_repository import VideoProjectRepository
from app.adapters.db.video_project_submit_repository import ACTIVE_ATTEMPT_STATUSES
from app.adapters.db.video_shot_repository import VideoShotRepository
from app.application.outbox import VIDEO_PROJECT_TASK_NAME
from app.application.video_project_facts import (
    resolve_and_validate_binding,
    verify_bound_facts_for_update,
)
from app.application.video_projects import VideoProjectNotFound
from app.domain.common.canonical import canonical_digest
from app.domain.products.entities import FactStatus
from app.domain.video.budget import BudgetLimits
from app.domain.video.consistency import validate_shots_provider_duration_preflight
from app.domain.video.context_pointers import (
    EcosystemContextPointers,
    validate_context_pointers,
)
from app.domain.video.projects import (
    FactBindingMode,
    FactSnapshotNotReady,
    ProjectCancelledError,
    VideoProject,
    VideoProjectStatus,
    VideoStepStatus,
)
from app.domain.video.scenes import GateKey, SceneKey, StepKey
from app.domain.video.shots import (
    DEFAULT_TRANSITION_DURATION_SECONDS,
    MAX_CONCURRENT_ACTIVE_SHOTS_PER_PROJECT,
    FactBindingInvalidError,
    FactNotConfirmedError,
    LegacyProjectReadOnlyError,
    ShotConcurrencyLimitError,
    ShotDurationInvalidError,
    ShotDurationSumMismatchError,
    ShotKind,
    ShotLimitExceededError,
    ShotNotFoundError,
    ShotOrderInvalidError,
    ShotReconcileRequiredError,
    ShotStatus,
    ShotSubmitActiveError,
    StoryboardBindingMismatchError,
    StoryboardNotApprovedError,
    StoryboardStaleError,
    TransitionType,
    VideoShot,
    VideoShotVersion,
    derive_studio_project_status,
    max_shots_for_target_duration,
    project_legacy_single_clip_shot,
    shot_version_idempotency_key,
    validate_shot_duration,
    validate_shot_voiceover_duration,
    validate_transition_duration,
)
from app.domain.video.stream_events import (
    EVENT_GATE_AWAITING_DECISION,
    EVENT_PROJECT_CANCELLED,
    EVENT_PROJECT_CREATED,
    EVENT_SHOT_CANCELLED,
    EVENT_SHOT_GENERATION_STARTED,
    EVENT_SHOT_QUEUED,
    EVENT_SHOT_REGENERATING,
    EVENT_SHOT_UPDATED,
    build_gate_awaiting_decision_payload,
    build_project_cancelled_payload,
    build_project_created_payload,
    build_shot_cancelled_payload,
    build_shot_generation_started_payload,
    build_shot_queued_payload,
    build_shot_regenerating_payload,
    build_shot_updated_payload,
)

_PRIOR_TEXT_STEP_KEYS: frozenset[StepKey] = frozenset(
    {
        StepKey.VIDEO_ANALYSIS,
        StepKey.STRATEGY,
        StepKey.COMPLIANCE,
        StepKey.CHARACTER_IDENTITY,
        StepKey.VLOG_STRATEGY,
        StepKey.SCRIPTS,
        StepKey.REMIX_SCRIPT,
        StepKey.STORYBOARDS,
        StepKey.FAST_DRAFT,
    }
)


SHOT_ROUTING_METADATA_KEY = "shot_routing_metadata"


def compose_shot_visual_prompt(raw_shot: Mapping[str, Any], *, index: int = 1) -> str:
    """Compose a shot visual prompt retaining visual, action, and camera fields (W6-I2)."""
    visual = str(
        raw_shot.get("visual")
        or raw_shot.get("visual_prompt")
        or raw_shot.get("prompt")
        or f"Shot {index}"
    ).strip()
    action = str(raw_shot.get("action") or "").strip()
    camera = str(raw_shot.get("camera") or raw_shot.get("camera_motion") or "").strip()
    parts = [visual]
    if action and action.lower() not in visual.lower():
        parts.append(f"Action: {action}")
    if camera and camera.lower() not in visual.lower():
        parts.append(f"Camera: {camera}")
    return ". ".join(p.rstrip(".") for p in parts if p).strip()


def extract_shot_routing_entry(raw_shot: Mapping[str, Any]) -> dict[str, Any]:
    """Extract structured camera/action/execution_class/endcard metadata for brief JSONB persistence."""
    entry: dict[str, Any] = {}
    camera = str(raw_shot.get("camera") or raw_shot.get("camera_motion") or "").strip()
    if camera:
        entry["camera"] = camera
    action = str(raw_shot.get("action") or "").strip()
    if action:
        entry["action"] = action
    exec_cls = str(
        raw_shot.get("shot_execution_class")
        or raw_shot.get("execution_class")
        or raw_shot.get("suggested_shot_type")
        or ""
    ).strip()
    if exec_cls:
        entry["execution_class"] = exec_cls
    purpose = str(raw_shot.get("purpose") or "").strip()
    if purpose:
        entry["purpose"] = purpose
    for key in (
        "endcard_headline",
        "endcard_cta",
        "endcard_image_url",
        "framing_boundary",
        "human_and_wardrobe",
    ):
        val = raw_shot.get(key)
        if isinstance(val, str) and val.strip():
            entry[key] = val.strip()
    return entry


@dataclass(frozen=True, slots=True)
class ShotCreateInput:
    visual_prompt: str
    duration_seconds: int
    voiceover_text: str = ""
    caption_text: str = ""
    transition_type: TransitionType = TransitionType.NONE
    transition_duration_seconds: float = 0.0
    bound_fact_ids: tuple[UUID, ...] = ()
    position: int | None = None
    source_storyboard_shot_index: int | None = None
    shot_kind: ShotKind = ShotKind.STANDARD_GEN
    avatar_asset_id: UUID | None = None
    avatar_owner_scope: str | None = None
    voice_asset_id: UUID | None = None
    voice_owner_scope: str | None = None
    locale: str | None = None
    target_region: str | None = None
    lip_sync_enabled: bool = False
    camera: str | None = None
    action: str | None = None
    execution_class: str | None = None


def _resolve_project_default_locale(brief: Mapping[str, Any] | None) -> str:
    """Resolve default shot locale from project brief (source_locale -> language -> zh-CN)."""
    from app.domain.video.locales import normalize_locale_bcp47

    if isinstance(brief, Mapping):
        raw = brief.get("source_locale") or brief.get("language")
        if isinstance(raw, str) and raw.strip():
            return normalize_locale_bcp47(raw)
    return "zh-CN"


def _resolve_item_locale(raw_locale: object, brief: Mapping[str, Any] | None) -> str:
    from app.domain.video.locales import normalize_locale_bcp47

    if isinstance(raw_locale, str) and raw_locale.strip():
        return normalize_locale_bcp47(raw_locale)
    return _resolve_project_default_locale(brief)


@dataclass(frozen=True, slots=True)
class ShotUpdateInput:
    visual_prompt: str | None = None
    voiceover_text: str | None = None
    caption_text: str | None = None
    duration_seconds: int | None = None
    transition_type: TransitionType | None = None
    transition_duration_seconds: float | None = None
    bound_fact_ids: tuple[UUID, ...] | None = None
    shot_kind: ShotKind | None = None
    avatar_asset_id: UUID | None = None
    avatar_owner_scope: str | None = None
    voice_asset_id: UUID | None = None
    voice_owner_scope: str | None = None
    locale: str | None = None
    target_region: str | None = None
    lip_sync_enabled: bool | None = None
    camera: str | None = None
    action: str | None = None
    execution_class: str | None = None


def compute_shot_version_input_digest(
    *,
    shot_id: UUID,
    version: int,
    visual_prompt: str,
    voiceover_text: str,
    caption_text: str,
    duration_seconds: int,
    bound_fact_ids: Sequence[UUID],
    model: str | None,
    resolution: str | None,
    aspect_ratio: str | None,
    seed: int | None,
    shot_kind: ShotKind = ShotKind.STANDARD_GEN,
    avatar_asset_id: UUID | None = None,
    avatar_owner_scope: str | None = None,
    voice_asset_id: UUID | None = None,
    voice_owner_scope: str | None = None,
    locale: str = "zh-CN",
    target_region: str | None = None,
    lip_sync_enabled: bool = False,
) -> str:
    """Compute shot version input digest preserving c76600d golden bytes for standard_gen zh-CN."""
    payload: dict[str, Any] = {
        "shot_id": str(shot_id),
        "version": version,
        "visual_prompt": visual_prompt,
        "voiceover_text": voiceover_text,
        "caption_text": caption_text,
        "duration_seconds": duration_seconds,
        "bound_fact_ids": [str(f) for f in bound_fact_ids],
        "model": model,
        "resolution": resolution,
        "aspect_ratio": aspect_ratio,
        "seed": seed,
    }
    if (
        shot_kind is not ShotKind.STANDARD_GEN
        or avatar_asset_id is not None
        or voice_asset_id is not None
        or locale != "zh-CN"
        or target_region is not None
        or lip_sync_enabled
    ):
        payload["shot_kind"] = shot_kind.value
        payload["avatar_asset_id"] = str(avatar_asset_id) if avatar_asset_id else None
        payload["avatar_owner_scope"] = avatar_owner_scope
        payload["voice_asset_id"] = str(voice_asset_id) if voice_asset_id else None
        payload["voice_owner_scope"] = voice_owner_scope
        payload["locale"] = locale
        payload["target_region"] = target_region
        payload["lip_sync_enabled"] = bool(lip_sync_enabled)
    return canonical_digest(payload)


@dataclass(frozen=True, slots=True)
class StoryboardProjectCreateCommand:
    storyboard_id: UUID
    scene: SceneKey = SceneKey.S1_PRODUCT_DIRECT
    title: str = ""
    brief: Mapping[str, Any] | None = None
    target_duration_seconds: int = 15
    skip_script_gate: bool = False
    approve_script_gate_from_storyboard: bool = False
    sell_price_card_version: str | None = None
    created_by_user_id: str | None = None
    context_pointers: EcosystemContextPointers | Mapping[str, Any] | None = None


GENERATE_ALL_QUEUE_KEY = "generate_all_queue"
CANCEL_REQUESTED_SHOT_IDS_KEY = "cancel_requested_shot_ids"


def _is_quota_or_balance_code(error_code: str | None) -> bool:
    return bool(
        error_code and (error_code == "INSUFFICIENT_CREDITS" or error_code.startswith("QUOTA_"))
    )


def read_generate_all_queue(project: VideoProject) -> tuple[list[UUID], str | None]:
    """Read persisted generate-all queue state from video_projects.brief."""
    if not isinstance(project.brief, dict):
        return [], None
    raw = project.brief.get(GENERATE_ALL_QUEUE_KEY)
    if not isinstance(raw, Mapping):
        return [], None
    raw_ids = raw.get("shot_ids")
    shot_ids: list[UUID] = []
    if isinstance(raw_ids, list):
        seen: set[UUID] = set()
        for item in raw_ids:
            try:
                parsed = UUID(str(item))
            except ValueError:
                continue
            if parsed not in seen:
                seen.add(parsed)
                shot_ids.append(parsed)
    raw_reason = raw.get("paused_reason")
    paused_reason = str(raw_reason).strip() if isinstance(raw_reason, str) and raw_reason.strip() else None
    return shot_ids, paused_reason


def active_queued_shot_ids(project: VideoProject) -> set[UUID]:
    """Return shot IDs actively queued (empty when paused or cancelled)."""
    if project.cancel_requested_at is not None or project.cancelled_at is not None:
        return set()
    shot_ids, paused_reason = read_generate_all_queue(project)
    if paused_reason is not None:
        return set()
    return set(shot_ids)


def _read_cancel_requested_shot_ids(project: VideoProject) -> list[str]:
    if not isinstance(project.brief, dict):
        return []
    raw = project.brief.get(CANCEL_REQUESTED_SHOT_IDS_KEY)
    if not isinstance(raw, list):
        return []
    return [str(item) for item in raw if item]


@dataclass(frozen=True, slots=True)
class ShotDispatchResult:
    shot: VideoShot
    version: VideoShotVersion
    outbox_id: UUID
    is_regeneration: bool


@dataclass(frozen=True, slots=True)
class BatchShotDispatchPlan:
    dispatched: list[ShotDispatchResult]
    queued_shot_ids: tuple[UUID, ...]


@dataclass(frozen=True, slots=True)
class CancelProjectResult:
    project: VideoProject
    completed_shot_count: int
    cancelled_shot_count: int
    reconciling_shot_count: int


class StoryboardNotFoundError(Exception):
    code = "STORYBOARD_NOT_FOUND"


def _estimate_shot_reserved_credits(
    project: VideoProject,
    shot: VideoShot,
    *,
    model: str | None,
    resolution: str,
    aspect_ratio: str,
    reuse_paid_clip: bool = False,
) -> int:
    """Estimate integer credits reserved when a shot version starts or regenerates (F-ACC-010)."""
    from app.domain.billing.sell_price_card import load_sell_price_card_registry
    from app.domain.video.consistency import resolve_provider_duration
    from app.domain.video.contracts import video_route
    from app.settings import settings

    registry = load_sell_price_card_registry()
    has_b9_dim = (
        shot.shot_kind in (ShotKind.AVATAR_TALKING_HEAD, ShotKind.PRODUCT_HOLDING_LIVE)
        or shot.lip_sync_enabled
        or (shot.locale or "zh-CN") != "zh-CN"
    )
    version = project.sell_price_card_version or (
        settings.avatar_dubbing_sell_price_card_version
        if has_b9_dim
        else settings.sell_price_card_version
    )
    effective_model = model or video_route(project.scene).primary
    provider_dur = resolve_provider_duration(effective_model, float(shot.duration_seconds))
    b9_dur = max(1, int(shot.duration_seconds))
    tier = registry.quality_tier_for_resolution(resolution)
    if reuse_paid_clip:
        total = 0
    elif shot.shot_kind in (ShotKind.AVATAR_TALKING_HEAD, ShotKind.PRODUCT_HOLDING_LIVE):
        total = int(
            registry.quote_avatar_video(
                provider_duration_seconds=b9_dur,
                quality_tier=tier,
                aspect_ratio=aspect_ratio,
                version=version,
            ).credits
        )
    else:
        total = int(
            registry.quote_shot_video(
                provider_duration_seconds=provider_dur,
                quality_tier=tier,
                aspect_ratio=aspect_ratio,
                version=version,
            ).credits
        )
    if shot.voiceover_text.strip():
        from app.domain.video.avatar_rights import shot_requires_licensed_voice

        if shot.voice_asset_id is not None or shot_requires_licensed_voice(
            shot_kind=shot.shot_kind.value,
            lip_sync_enabled=shot.lip_sync_enabled,
            locale=shot.locale,
            derivation_kind=project.derivation_kind,
            brief=project.brief,
        ):
            total += int(registry.quote_dubbing_tts(version=version).credits)
        else:
            total += int(registry.quote_shot_tts_assembly(version=version).credits)
    if shot.lip_sync_enabled:
        total += int(
            registry.quote_lip_sync(
                provider_duration_seconds=b9_dur, version=version
            ).credits
        )
    return max(0, total)


class VideoShotService:
    """Commit-free domain service managing multi-shot projects, versions, and cancellation."""

    def __init__(
        self,
        session: AsyncSession,
        *,
        tenant_id: UUID | None = None,
        base_limits: BudgetLimits | None = None,
    ) -> None:
        self._session = session
        self._projects = VideoProjectRepository(session, tenant_id=tenant_id)
        self._shots = VideoShotRepository(session, tenant_id=tenant_id)
        self._scripts = ScriptRepository(session, tenant_id=tenant_id)
        self._products = ProductRepository(session, tenant_id=tenant_id)
        self._outbox = VideoProjectOutboxRepository(session, tenant_id=tenant_id)
        self._ledger = PointsLedgerRepository(session, tenant_id=tenant_id)
        # Override merge hook (B3 / Req #3): caller may supply explicit base_limits
        # (including operator global caps merged with video_project_budget_overrides).
        # When omitted, create_shot/update_shot load the latest project override directly
        # from PostgreSQL via app.application.budget_overrides.
        self._base_limits = base_limits

    async def _effective_preflight_limits(
        self,
        project_id: UUID,
        target_duration_seconds: int,
    ) -> BudgetLimits | None:
        if self._base_limits is not None:
            return self._base_limits
        from app.application.budget_overrides import resolve_effective_project_budget_limits
        from app.settings import settings

        return await resolve_effective_project_budget_limits(
            self._session,
            project_id,
            target_duration_seconds,
            operator_base_limits=settings.video_project_budget_limits(),
        )

    async def create_project_from_storyboard(
        self,
        command: StoryboardProjectCreateCommand,
    ) -> tuple[VideoProject, list[VideoShot]]:
        storyboard = await self._scripts.get_storyboard(command.storyboard_id, for_update=True)
        if storyboard is None:
            raise StoryboardNotFoundError(f"Storyboard {command.storyboard_id} was not found.")
        validation = storyboard.validation_report if isinstance(storyboard.validation_report, dict) else {}
        if (
            validation.get("acceptable") is False
            or validation.get("ok") is False
            or validation.get("passed") is False
        ):
            raise StoryboardNotApprovedError("Storyboard validation has blocking failures.")
        latest_approval = await self._scripts.get_latest_approval_event(storyboard.id)
        if latest_approval is None or latest_approval.decision != "approved":
            raise StoryboardNotApprovedError(
                "Storyboard must be explicitly approved before creating a project."
            )
        # Re-verify freshness against locked product facts for real compiled storyboards.
        script_version = await self._scripts.get_version(storyboard.script_version_id)
        if script_version is not None:
            generation = await self._scripts.get_generation(script_version.generation_id)
            cfg = generation.configuration if generation is not None and isinstance(generation.configuration, dict) else {}
            if generation is not None and isinstance(cfg.get("pattern_definition"), Mapping):
                from app.application.storyboards import StoryboardPreflightService

                preflight = await StoryboardPreflightService(self._session).load(
                    script_id=generation.id,
                    version_id=script_version.id,
                    lock_facts=True,
                )
                if preflight.status != "ready":
                    raise StoryboardStaleError(
                        "Storyboard facts or contract are no longer ready; regenerate before creating a project."
                    )
        if command.target_duration_seconds not in (15, 30):
            raise ShotDurationInvalidError("target_duration_seconds must be 15 or 30.")
        max_shots = max_shots_for_target_duration(command.target_duration_seconds)

        raw_draft = storyboard.draft if isinstance(storyboard.draft, dict) else {}
        raw_shots = raw_draft.get("shots")
        if not isinstance(raw_shots, list) or not raw_shots:
            raise StoryboardNotApprovedError("Storyboard contains no shots.")
        if len(raw_shots) > max_shots:
            raise ShotLimitExceededError(
                f"Storyboard has {len(raw_shots)} shots, exceeding limit {max_shots} "
                f"for {command.target_duration_seconds}s project."
            )

        snapshot = await self._products.get_snapshot(storyboard.snapshot_id)
        if snapshot is None:
            raise StoryboardBindingMismatchError("Storyboard product snapshot was not found.")

        selected_fact_ids = tuple(UUID(str(x)) for x in (storyboard.selected_fact_ids or ()))
        excluded_fact_ids = tuple(UUID(str(x)) for x in (storyboard.excluded_fact_ids or ()))
        try:
            binding = await resolve_and_validate_binding(
                self._session,
                scene=command.scene,
                product_id=snapshot.source_id,
                fact_snapshot_id=storyboard.snapshot_id,
                selected_fact_ids=selected_fact_ids,
                excluded_fact_ids=excluded_fact_ids,
            )
        except FactSnapshotNotReady as exc:
            raise StoryboardStaleError(str(exc)) from exc

        brief = dict(command.brief or {})
        brief.setdefault("product_name", snapshot.title)
        if snapshot.images and not brief.get("product_images"):
            brief["product_images"] = list(snapshot.images)
        if not brief.get("product_appearance_lock"):
            from app.domain.video.subject_prompt import (
                build_product_subject_spec,
                resolve_locked_appearance_text,
            )

            all_snap_facts = {f.id: f for f in await self._products.list_facts(snapshot.id)}
            sel_facts = [
                all_snap_facts[fid]
                for fid in binding.selected_fact_ids
                if fid in all_snap_facts
            ]
            excl_facts = {
                fid: all_snap_facts[fid]
                for fid in binding.excluded_fact_ids
                if fid in all_snap_facts
            }
            subject_spec = build_product_subject_spec(
                snapshot=snapshot,
                selected_facts=sel_facts,
                excluded_facts=excl_facts,
                brief=brief,
                is_bound=True,
            )
            if subject_spec is not None:
                brief["product_appearance_lock"] = resolve_locked_appearance_text(
                    subject_spec, brief=brief
                )
        brief.setdefault("duration_seconds", command.target_duration_seconds)
        brief.setdefault("aspect_ratio", str(raw_draft.get("aspect_ratio") or "9:16"))
        if raw_draft.get("language"):
            brief.setdefault("language", str(raw_draft["language"]))
        language = str(brief.get("language") or "zh-CN")
        speed = _safe_float(brief.get("tts_speed"), 1.0)

        validated_ctx = validate_context_pointers(
            command.context_pointers,
            authenticated_tenant_id=self._projects._tenant_id,
        )
        now = datetime.now(UTC)
        from app.settings import settings

        project = VideoProject.create(
            scene=command.scene,
            title=command.title or snapshot.title or "Untitled Studio Project",
            brief=brief,
            now=now,
            product_id=binding.product_id,
            fact_snapshot_id=binding.fact_snapshot_id,
            fact_binding_mode=binding.mode,
            selected_fact_ids=binding.selected_fact_ids,
            excluded_fact_ids=binding.excluded_fact_ids,
            created_by_user_id=command.created_by_user_id,
            source_storyboard_version_id=storyboard.id,
            source_script_version_id=storyboard.script_version_id,
            target_duration_seconds=command.target_duration_seconds,
            sell_price_card_version=(
                command.sell_price_card_version or settings.sell_price_card_version
            ),
            context_pointers=validated_ctx.to_dict(),
        )

        # Skip prior text steps; Q5-A: only skip script gate when explicitly approved via
        # studio route AND verified above against latest storyboard approval event.
        auto_approve_script_gate = bool(
            command.approve_script_gate_from_storyboard and latest_approval.decision == "approved"
        )
        updated_steps = []
        pause_index: int | None = None
        first_media_index: int | None = None
        for idx, step in enumerate(project.steps):
            if step.key in _PRIOR_TEXT_STEP_KEYS:
                status = VideoStepStatus.SKIPPED
                output: dict[str, Any] = {
                    "skipped": True,
                    "reason": "bound_to_storyboard_version",
                    "source_storyboard_version_id": str(storyboard.id),
                }
                if step.gate_after is GateKey.SCRIPT:
                    if auto_approve_script_gate:
                        output = {
                            **output,
                            "gate_decision": "approved",
                            "gate_rationale": "approved_via_storyboard_review",
                            "storyboard_approval_event_id": str(latest_approval.id),
                        }
                    elif not command.skip_script_gate:
                        pause_index = idx
                updated_steps.append(
                    replace(step, status=status, output=output, started_at=now, finished_at=now)
                )
            else:
                if first_media_index is None:
                    first_media_index = idx
                updated_steps.append(step)

        if pause_index is not None:
            project = replace(
                project,
                status=VideoProjectStatus.AWAITING_APPROVAL,
                steps=tuple(updated_steps),
                current_step_index=pause_index,
                updated_at=now,
            )
        else:
            project = replace(
                project,
                status=VideoProjectStatus.DRAFT,
                steps=tuple(updated_steps),
                current_step_index=first_media_index if first_media_index is not None else 0,
                updated_at=now,
            )

        parsed_shots: list[VideoShot] = []
        routing_metadata: dict[str, dict[str, Any]] = {}
        for idx, item in enumerate(raw_shots, start=1):
            if not isinstance(item, dict):
                continue
            shot_id = uuid4()
            visual = compose_shot_visual_prompt(item, index=idx)
            shot_meta = extract_shot_routing_entry(item)
            if shot_meta:
                routing_metadata[str(shot_id)] = shot_meta
            voiceover = str(item.get("voiceover") or item.get("voiceover_text") or "").strip()
            caption = str(
                item.get("caption")
                or item.get("on_screen_text")
                or item.get("caption_text")
                or ""
            ).strip()
            start_sec = item.get("start_seconds")
            end_sec = item.get("end_seconds")
            if (
                isinstance(start_sec, (int, float))
                and not isinstance(start_sec, bool)
                and isinstance(end_sec, (int, float))
                and not isinstance(end_sec, bool)
                and float(end_sec) > float(start_sec)
            ):
                raw_dur: float = float(end_sec) - float(start_sec)
            else:
                raw_dur = float(
                    item.get(
                        "duration_seconds",
                        max(1, command.target_duration_seconds // len(raw_shots)),
                    )
                )
            dur = validate_shot_duration(round(raw_dur))
            validate_shot_voiceover_duration(
                voiceover,
                duration_seconds=dur,
                language=language,
                speed=speed,
            )
            raw_fact_ids = item.get("supported_fact_ids")
            if not raw_fact_ids:
                raw_fact_ids = item.get("bound_fact_ids")
            shot_fact_ids = tuple(UUID(str(fid)) for fid in (raw_fact_ids or ()))
            if shot_fact_ids:
                await self._verify_shot_fact_ids(project, shot_fact_ids)
            raw_t = str(item.get("transition_type") or "none").strip().lower()
            try:
                t_type = TransitionType(raw_t)
            except ValueError:
                t_type = TransitionType.NONE
            t_dur = validate_transition_duration(
                t_type,
                _safe_float(item.get("transition_duration_seconds"), DEFAULT_TRANSITION_DURATION_SECONDS)
                if t_type is not TransitionType.NONE
                else 0.0,
            )
            parsed_shots.append(
                VideoShot(
                    id=shot_id,
                    project_id=project.id,
                    position=idx,
                    source_storyboard_shot_index=int(item.get("index", idx)),
                    visual_prompt=visual,
                    voiceover_text=voiceover,
                    caption_text=caption,
                    duration_seconds=dur,
                    transition_type=t_type,
                    transition_duration_seconds=t_dur,
                    bound_fact_ids=shot_fact_ids,
                    status=ShotStatus.PENDING,
                    current_version_id=None,
                    current_version_number=0,
                    invalidated_downstream=False,
                    created_at=now,
                    updated_at=now,
                    locale=_resolve_item_locale(item.get("locale"), project.brief),
                )
            )

        total_shot_duration = sum(s.duration_seconds for s in parsed_shots)
        if total_shot_duration != command.target_duration_seconds:
            raise ShotDurationSumMismatchError(
                f"Storyboard shot durations sum to {total_shot_duration}s, "
                f"expected {command.target_duration_seconds}s."
            )
        if parsed_shots:
            validate_shots_provider_duration_preflight(
                [s.duration_seconds for s in parsed_shots],
                scene=command.scene,
                target_duration_seconds=command.target_duration_seconds,
            )
        # F-ACC-R1-002: validate every non-empty bound shot voiceover with the same fact gate
        # used at TTS execution time so invalid voiceover cannot be promoted.
        if project.fact_binding_mode is FactBindingMode.BOUND:
            from app.application.video_project_facts import verify_bound_facts_for_update
            from app.domain.video.fact_gate import (
                build_shot_upstream_claims_from_snapshot_shot,
                validate_voiceover_for_tts,
            )

            bound_bundle = await verify_bound_facts_for_update(self._session, project)
            if bound_bundle is not None:
                for shot_item, raw_item in zip(parsed_shots, raw_shots, strict=False):
                    if not shot_item.voiceover_text.strip():
                        continue
                    upstream_claims = (
                        build_shot_upstream_claims_from_snapshot_shot(
                            raw_item, bundle=bound_bundle
                        )
                        if isinstance(raw_item, Mapping)
                        else []
                    )
                    tts_gate = validate_voiceover_for_tts(
                        voiceover_text=shot_item.voiceover_text,
                        upstream_claims=upstream_claims,
                        bundle=bound_bundle,
                    )
                    if not tts_gate.passed:
                        detail = "; ".join(f.message for f in tts_gate.findings[:3])
                        raise StoryboardNotApprovedError(
                            f"Storyboard shot {shot_item.position} voiceover failed fact gate: {detail}"
                        )
        if routing_metadata:
            project = replace(
                project,
                brief={**project.brief, SHOT_ROUTING_METADATA_KEY: routing_metadata},
            )
        elif SHOT_ROUTING_METADATA_KEY in project.brief:
            cleaned_brief = {
                k: v for k, v in project.brief.items() if k != SHOT_ROUTING_METADATA_KEY
            }
            project = replace(project, brief=cleaned_brief)
        await self._projects.add(project)
        await self._shots.add_shots(parsed_shots)
        studio_status = derive_studio_project_status(project, parsed_shots)
        await self._shots.append_stream_event(
            project.id,
            EVENT_PROJECT_CREATED,
            build_project_created_payload(
                title=project.title,
                status=studio_status.value,
                target_duration_seconds=command.target_duration_seconds,
                aspect_ratio=str(brief.get("aspect_ratio") or "9:16"),
                shot_count=len(parsed_shots),
                storyboard_id=storyboard.id,
            ),
            occurred_at=now,
        )
        if pause_index is not None:
            await self._shots.append_stream_event(
                project.id,
                EVENT_GATE_AWAITING_DECISION,
                build_gate_awaiting_decision_payload(gate_key="script"),
                occurred_at=now,
            )
        elif auto_approve_script_gate:
            from app.domain.video.stream_events import (
                EVENT_GATE_DECIDED,
                build_gate_decided_payload,
            )

            await self._shots.append_stream_event(
                project.id,
                EVENT_GATE_DECIDED,
                build_gate_decided_payload(
                    gate_key="script",
                    decision="approved",
                    rationale="approved_via_storyboard_review",
                ),
                occurred_at=now,
            )
        return project, parsed_shots

    async def expand_shots_from_step_output(
        self,
        project_id: UUID,
        raw_shots: Sequence[Mapping[str, Any]],
        *,
        target_duration_seconds: int = 15,
    ) -> list[VideoShot]:
        project = await self._projects.get_for_update(project_id)
        if project is None:
            raise VideoProjectNotFound(str(project_id))
        existing = await self._shots.list_shots(project_id)
        if existing:
            return existing
        if not raw_shots:
            return []
        max_shots = max_shots_for_target_duration(target_duration_seconds)
        if len(raw_shots) > max_shots:
            raise ShotLimitExceededError(
                f"Cannot expand {len(raw_shots)} shots; limit is {max_shots}."
            )
        now = datetime.now(UTC)
        language = str(project.brief.get("language") or "zh-CN")
        speed = _safe_float(project.brief.get("tts_speed"), 1.0)
        created: list[VideoShot] = []
        routing_metadata: dict[str, dict[str, Any]] = {}
        for idx, item in enumerate(raw_shots, start=1):
            dur = validate_shot_duration(round(float(item.get("duration_seconds", 3))))
            voiceover = str(item.get("voiceover") or item.get("voiceover_text") or "").strip()
            if voiceover:
                validate_shot_voiceover_duration(
                    voiceover,
                    duration_seconds=dur,
                    language=language,
                    speed=speed,
                )
            raw_fact_ids = item.get("supported_fact_ids")
            if not raw_fact_ids:
                raw_fact_ids = item.get("bound_fact_ids")
            shot_fact_ids = tuple(UUID(str(fid)) for fid in (raw_fact_ids or ()))
            if shot_fact_ids and project.fact_binding_mode is FactBindingMode.BOUND:
                await self._verify_shot_fact_ids(project, shot_fact_ids)
            shot_id = uuid4()
            shot_meta = extract_shot_routing_entry(item)
            if shot_meta:
                routing_metadata[str(shot_id)] = shot_meta
            created.append(
                VideoShot(
                    id=shot_id,
                    project_id=project_id,
                    position=idx,
                    source_storyboard_shot_index=int(item.get("index", idx)),
                    visual_prompt=compose_shot_visual_prompt(item, index=idx),
                    voiceover_text=voiceover,
                    caption_text=str(
                        item.get("on_screen_text") or item.get("caption_text") or ""
                    ).strip(),
                    duration_seconds=dur,
                    transition_type=TransitionType.NONE,
                    transition_duration_seconds=0.0,
                    bound_fact_ids=shot_fact_ids,
                    status=ShotStatus.PENDING,
                    current_version_id=None,
                    current_version_number=0,
                    invalidated_downstream=False,
                    created_at=now,
                    updated_at=now,
                    locale=_resolve_item_locale(item.get("locale"), project.brief),
                )
            )
        if created:
            validate_shots_provider_duration_preflight(
                [s.duration_seconds for s in created],
                scene=project.scene,
                target_duration_seconds=target_duration_seconds,
            )
        if routing_metadata:
            await self._projects.update_brief_fields(
                project_id,
                {SHOT_ROUTING_METADATA_KEY: routing_metadata},
                updated_at=now,
            )
        elif SHOT_ROUTING_METADATA_KEY in project.brief:
            await self._projects.update_brief_fields(
                project_id,
                {},
                remove_keys=(SHOT_ROUTING_METADATA_KEY,),
                updated_at=now,
            )
        await self._shots.add_shots(created)
        return created

    async def list_shots(self, project_id: UUID) -> list[VideoShot]:
        project = await self._projects.get(project_id)
        if project is None:
            raise VideoProjectNotFound(str(project_id))
        shots = await self._shots.list_shots(project_id)
        if shots:
            return shots
        legacy = project_legacy_single_clip_shot(project)
        return [legacy] if legacy is not None else []

    async def create_shot(self, project_id: UUID, data: ShotCreateInput) -> VideoShot:
        project = await self._require_mutable_project(project_id)
        existing = await self._shots.list_shots(project_id)
        target_duration = _effective_target_duration(project)
        max_shots = max_shots_for_target_duration(target_duration)
        if len(existing) >= max_shots:
            raise ShotLimitExceededError(
                f"Project already has {len(existing)} shots (max {max_shots} "
                f"for {target_duration}s target duration)."
            )
        dur = validate_shot_duration(data.duration_seconds)
        effective_limits = await self._effective_preflight_limits(project_id, target_duration)
        validate_shots_provider_duration_preflight(
            [s.duration_seconds for s in existing] + [dur],
            scene=project.scene,
            target_duration_seconds=target_duration,
            base_limits=effective_limits,
        )
        t_dur = validate_transition_duration(data.transition_type, data.transition_duration_seconds)
        validate_shot_voiceover_duration(
            data.voiceover_text,
            duration_seconds=dur,
            language=str(project.brief.get("language") or "zh-CN"),
            speed=_safe_float(project.brief.get("tts_speed"), 1.0),
        )
        if data.bound_fact_ids:
            await self._verify_shot_fact_ids(project, data.bound_fact_ids)
        eff_locale = _resolve_item_locale(data.locale, project.brief)
        eff_region = await self._validate_b9_shot_fields(
            project,
            shot_kind=data.shot_kind,
            avatar_asset_id=data.avatar_asset_id,
            avatar_owner_scope=data.avatar_owner_scope,
            voice_asset_id=data.voice_asset_id,
            voice_owner_scope=data.voice_owner_scope,
            locale=eff_locale,
            target_region=data.target_region,
            lip_sync_enabled=data.lip_sync_enabled,
            action="shot_create_rights_check",
        )
        now = datetime.now(UTC)
        pos = len(existing) + 1
        shot = VideoShot(
            id=uuid4(),
            project_id=project_id,
            position=pos,
            source_storyboard_shot_index=data.source_storyboard_shot_index,
            visual_prompt=data.visual_prompt.strip(),
            voiceover_text=data.voiceover_text.strip(),
            caption_text=data.caption_text.strip(),
            duration_seconds=dur,
            transition_type=data.transition_type,
            transition_duration_seconds=t_dur,
            bound_fact_ids=data.bound_fact_ids,
            status=ShotStatus.PENDING,
            current_version_id=None,
            current_version_number=0,
            invalidated_downstream=False,
            created_at=now,
            updated_at=now,
            shot_kind=data.shot_kind,
            avatar_asset_id=data.avatar_asset_id,
            avatar_owner_scope=data.avatar_owner_scope,
            voice_asset_id=data.voice_asset_id,
            voice_owner_scope=data.voice_owner_scope,
            locale=eff_locale,
            target_region=eff_region,
            lip_sync_enabled=data.lip_sync_enabled,
        )
        await self._shots.add_shot(shot)
        shot_meta = extract_shot_routing_entry(
            {
                "camera": data.camera,
                "action": data.action,
                "execution_class": data.execution_class,
            }
        )
        if shot_meta:
            existing_meta = project.brief.get(SHOT_ROUTING_METADATA_KEY)
            merged_meta = dict(existing_meta) if isinstance(existing_meta, Mapping) else {}
            merged_meta[str(shot.id)] = shot_meta
            await self._projects.update_brief_fields(
                project_id,
                {SHOT_ROUTING_METADATA_KEY: merged_meta},
                updated_at=now,
            )
        await self._maybe_upgrade_project_sell_card_for_b9_shot(project, shot)
        await self._projects.update_stale_flags(
            project_id, assembly_stale=True, review_stale=True, updated_at=now
        )
        await self._shots.append_stream_event(
            project_id,
            EVENT_SHOT_UPDATED,
            build_shot_updated_payload(
                shot_id=shot.id,
                position=shot.position,
                invalidated_downstream=False,
                shot_kind=shot.shot_kind.value if shot.shot_kind is not ShotKind.STANDARD_GEN else None,
                locale=shot.locale if shot.locale != "zh-CN" else None,
            ),
            occurred_at=now,
        )
        return shot

    async def update_shot(
        self,
        project_id: UUID,
        shot_id: UUID,
        data: ShotUpdateInput,
    ) -> VideoShot:
        project = await self._require_mutable_project(project_id)
        shot = await self._shots.get_shot(project_id, shot_id, for_update=True)
        if shot is None:
            raise ShotNotFoundError(f"Shot {shot_id} was not found.")
        new_duration = (
            validate_shot_duration(data.duration_seconds)
            if data.duration_seconds is not None
            else shot.duration_seconds
        )
        existing_all = await self._shots.list_shots(project_id)
        projected_durations = [
            new_duration if s.id == shot_id else s.duration_seconds for s in existing_all
        ]
        target_duration = _effective_target_duration(project)
        effective_limits = await self._effective_preflight_limits(project_id, target_duration)
        validate_shots_provider_duration_preflight(
            projected_durations,
            scene=project.scene,
            target_duration_seconds=target_duration,
            base_limits=effective_limits,
        )
        new_voiceover = (
            data.voiceover_text.strip()
            if data.voiceover_text is not None
            else shot.voiceover_text
        )
        validate_shot_voiceover_duration(
            new_voiceover,
            duration_seconds=new_duration,
            language=str(project.brief.get("language") or "zh-CN"),
            speed=_safe_float(project.brief.get("tts_speed"), 1.0),
        )
        new_t_type = data.transition_type if data.transition_type is not None else shot.transition_type
        new_t_dur = (
            data.transition_duration_seconds
            if data.transition_duration_seconds is not None
            else (
                shot.transition_duration_seconds
                if shot.transition_duration_seconds > 0
                else DEFAULT_TRANSITION_DURATION_SECONDS
            )
        )
        validated_t_dur = validate_transition_duration(
            new_t_type,
            0.0 if new_t_type is TransitionType.NONE else new_t_dur,
        )
        if data.bound_fact_ids is not None and data.bound_fact_ids:
            await self._verify_shot_fact_ids(project, data.bound_fact_ids)
        values: dict[str, Any] = {
            "duration_seconds": new_duration,
            "voiceover_text": new_voiceover,
            "transition_type": new_t_type.value,
            "transition_duration_seconds": validated_t_dur,
        }
        if data.visual_prompt is not None:
            values["visual_prompt"] = data.visual_prompt.strip()
        if data.caption_text is not None:
            values["caption_text"] = data.caption_text.strip()
        if data.bound_fact_ids is not None:
            values["bound_fact_ids"] = [str(fid) for fid in data.bound_fact_ids]
        b9_touched = any(
            v is not None
            for v in (
                data.shot_kind,
                data.avatar_asset_id,
                data.avatar_owner_scope,
                data.voice_asset_id,
                data.voice_owner_scope,
                data.locale,
                data.target_region,
                data.lip_sync_enabled,
            )
        )
        if b9_touched:
            eff_kind = data.shot_kind if data.shot_kind is not None else shot.shot_kind
            eff_avatar_id = (
                data.avatar_asset_id if data.avatar_asset_id is not None else shot.avatar_asset_id
            )
            eff_avatar_scope = (
                data.avatar_owner_scope
                if data.avatar_owner_scope is not None
                else shot.avatar_owner_scope
            )
            eff_voice_id = (
                data.voice_asset_id if data.voice_asset_id is not None else shot.voice_asset_id
            )
            eff_voice_scope = (
                data.voice_owner_scope
                if data.voice_owner_scope is not None
                else shot.voice_owner_scope
            )
            eff_locale = data.locale if data.locale is not None else shot.locale
            eff_region_in = (
                data.target_region if data.target_region is not None else shot.target_region
            )
            eff_lip_sync = (
                data.lip_sync_enabled if data.lip_sync_enabled is not None else shot.lip_sync_enabled
            )
            eff_region = await self._validate_b9_shot_fields(
                project,
                shot_kind=eff_kind,
                avatar_asset_id=eff_avatar_id,
                avatar_owner_scope=eff_avatar_scope,
                voice_asset_id=eff_voice_id,
                voice_owner_scope=eff_voice_scope,
                locale=eff_locale,
                target_region=eff_region_in,
                lip_sync_enabled=eff_lip_sync,
                action="shot_update_rights_check",
            )
            values.update(
                {
                    "shot_kind": eff_kind.value,
                    "avatar_asset_id": eff_avatar_id,
                    "avatar_owner_scope": eff_avatar_scope,
                    "voice_asset_id": eff_voice_id,
                    "voice_owner_scope": eff_voice_scope,
                    "locale": eff_locale,
                    "target_region": eff_region,
                    "lip_sync_enabled": eff_lip_sync,
                }
            )
        routing_touched = any(
            v is not None for v in (data.camera, data.action, data.execution_class)
        )
        mark_stale = shot.current_version_id is not None or data.duration_seconds is not None
        if mark_stale:
            values["invalidated_downstream"] = True
        now = datetime.now(UTC)
        updated = await self._shots.update_shot(project_id, shot_id, values=values, updated_at=now)
        assert updated is not None
        if routing_touched:
            existing_meta = project.brief.get(SHOT_ROUTING_METADATA_KEY)
            merged_meta = dict(existing_meta) if isinstance(existing_meta, Mapping) else {}
            raw_entry = merged_meta.get(str(shot_id))
            entry = dict(raw_entry) if isinstance(raw_entry, Mapping) else {}
            for key, raw_val in (
                ("camera", data.camera),
                ("action", data.action),
                ("execution_class", data.execution_class),
            ):
                if raw_val is None:
                    continue
                cleaned_val = raw_val.strip()
                if cleaned_val:
                    entry[key] = cleaned_val
                else:
                    entry.pop(key, None)
            if entry:
                merged_meta[str(shot_id)] = entry
                await self._projects.update_brief_fields(
                    project_id,
                    {SHOT_ROUTING_METADATA_KEY: merged_meta},
                    updated_at=now,
                )
            else:
                merged_meta.pop(str(shot_id), None)
                if merged_meta:
                    await self._projects.update_brief_fields(
                        project_id,
                        {SHOT_ROUTING_METADATA_KEY: merged_meta},
                        updated_at=now,
                    )
                elif SHOT_ROUTING_METADATA_KEY in project.brief:
                    await self._projects.update_brief_fields(
                        project_id,
                        {},
                        remove_keys=(SHOT_ROUTING_METADATA_KEY,),
                        updated_at=now,
                    )
        if b9_touched:
            await self._maybe_upgrade_project_sell_card_for_b9_shot(project, updated)
        if mark_stale:
            await self._projects.update_stale_flags(
                project_id, assembly_stale=True, review_stale=True, updated_at=now
            )
        await self._shots.append_stream_event(
            project_id,
            EVENT_SHOT_UPDATED,
            build_shot_updated_payload(
                shot_id=updated.id,
                position=updated.position,
                invalidated_downstream=updated.invalidated_downstream,
                shot_kind=updated.shot_kind.value if updated.shot_kind is not ShotKind.STANDARD_GEN else None,
                locale=updated.locale if updated.locale != "zh-CN" else None,
            ),
            occurred_at=now,
        )
        return updated

    async def reorder_shots(
        self,
        project_id: UUID,
        ordered_shot_ids: Sequence[UUID],
    ) -> list[VideoShot]:
        await self._require_mutable_project(project_id)
        existing = await self._shots.list_shots(project_id)
        existing_ids = {s.id for s in existing}
        requested_ids = list(ordered_shot_ids)
        if len(requested_ids) != len(existing_ids) or set(requested_ids) != existing_ids:
            raise ShotOrderInvalidError(
                "ordered_shot_ids must contain every active shot ID exactly once."
            )
        now = datetime.now(UTC)
        reordered = await self._shots.reorder_shots(project_id, requested_ids, updated_at=now)
        await self._projects.update_stale_flags(
            project_id, assembly_stale=True, review_stale=True, updated_at=now
        )
        if reordered:
            await self._shots.append_stream_event(
                project_id,
                EVENT_SHOT_UPDATED,
                build_shot_updated_payload(
                    shot_id=reordered[0].id,
                    position=reordered[0].position,
                    invalidated_downstream=True,
                ),
                occurred_at=now,
            )
        return reordered

    async def archive_shot(self, project_id: UUID, shot_id: UUID) -> list[VideoShot]:
        project = await self._require_mutable_project(project_id)
        target = await self._shots.get_shot(project_id, shot_id, for_update=True)
        if target is None:
            raise ShotNotFoundError(f"Shot {shot_id} was not found.")
        active = await self._shots.get_active_version_for_shot(shot_id)
        if active is not None:
            if active.status is ShotStatus.RECONCILING:
                raise ShotReconcileRequiredError("Cannot archive a shot awaiting reconciliation.")
            raise ShotSubmitActiveError("Cannot archive a shot while generation is active.")
        now = datetime.now(UTC)
        queued_ids, paused_reason = read_generate_all_queue(project)
        if shot_id in queued_ids:
            remaining_q = [str(sid) for sid in queued_ids if sid != shot_id]
            if remaining_q:
                await self._projects.update_brief_fields(
                    project_id,
                    {GENERATE_ALL_QUEUE_KEY: {"shot_ids": remaining_q, "paused_reason": paused_reason}},
                    updated_at=now,
                )
            else:
                await self._projects.update_brief_fields(
                    project_id, {}, remove_keys=(GENERATE_ALL_QUEUE_KEY,), updated_at=now
                )
        existing_meta = project.brief.get(SHOT_ROUTING_METADATA_KEY)
        if isinstance(existing_meta, Mapping) and str(shot_id) in existing_meta:
            merged_meta = {k: v for k, v in existing_meta.items() if k != str(shot_id)}
            if merged_meta:
                await self._projects.update_brief_fields(
                    project_id,
                    {SHOT_ROUTING_METADATA_KEY: merged_meta},
                    updated_at=now,
                )
            else:
                await self._projects.update_brief_fields(
                    project_id,
                    {},
                    remove_keys=(SHOT_ROUTING_METADATA_KEY,),
                    updated_at=now,
                )
        remaining = await self._shots.archive_shot(project_id, shot_id, archived_at=now)
        await self._projects.update_stale_flags(
            project_id, assembly_stale=True, review_stale=True, updated_at=now
        )
        await self._shots.append_stream_event(
            project_id,
            EVENT_SHOT_UPDATED,
            build_shot_updated_payload(
                shot_id=shot_id,
                position=target.position,
                invalidated_downstream=True,
            ),
            occurred_at=now,
        )
        return remaining

    async def list_shot_versions(
        self,
        project_id: UUID,
        shot_id: UUID,
        *,
        limit: int = 50,
    ) -> list[VideoShotVersion]:
        project = await self._projects.get(project_id)
        if project is None:
            raise VideoProjectNotFound(str(project_id))
        shot = await self._shots.get_shot(project_id, shot_id, include_archived=True)
        if shot is None:
            raise ShotNotFoundError(f"Shot {shot_id} was not found.")
        return await self._shots.list_shot_versions(project_id, shot_id, limit=limit)

    async def dispatch_shot_generation(
        self,
        project_id: UUID,
        shot_id: UUID,
        *,
        regenerate_reason: str | None = None,
        model: str | None = None,
        resolution: str | None = None,
        aspect_ratio: str | None = None,
        seed: int | None = None,
    ) -> ShotDispatchResult:
        project = await self._require_mutable_project(project_id)
        # Fixed lock order: video_projects (already locked above) -> video_project_shots.
        shot = await self._shots.get_shot(project_id, shot_id, for_update=True)
        if shot is None:
            raise ShotNotFoundError(f"Shot {shot_id} was not found.")
        active_ver = await self._shots.get_active_version_for_shot(shot_id)
        if active_ver is not None:
            if active_ver.status is ShotStatus.RECONCILING:
                raise ShotReconcileRequiredError(
                    f"Shot {shot_id} version {active_ver.version_number} requires reconciliation."
                )
            # Round 2 I-5: allow resuming a quota/balance-blocked PENDING shot version cleanly.
            if active_ver.status is ShotStatus.PENDING and active_ver.error_code and (
                active_ver.error_code == "INSUFFICIENT_CREDITS"
                or active_ver.error_code.startswith("QUOTA_")
            ):
                now = datetime.now(UTC)
                cleared = await self._shots.update_shot_version(
                    active_ver.id,
                    values={
                        "error_code": None,
                        "error_detail": None,
                        "finished_at": None,
                    },
                    updated_at=now,
                )
                outbox = await self._outbox.enqueue_shot(
                    project_id,
                    shot_id=shot.id,
                    shot_version_id=active_ver.id,
                    step_key=StepKey.SEEDANCE_CLIPS.value,
                    project_revision=project.revision,
                    task_name=VIDEO_PROJECT_TASK_NAME,
                )
                return ShotDispatchResult(
                    shot=shot,
                    version=cleared or active_ver,
                    outbox_id=outbox.id,
                    is_regeneration=False,
                )
            raise ShotSubmitActiveError(
                f"Shot {shot_id} already has an active version ({active_ver.version_number})."
            )
        active_count = await self._shots.count_active_versions(project_id)
        if active_count >= MAX_CONCURRENT_ACTIVE_SHOTS_PER_PROJECT:
            raise ShotConcurrencyLimitError(
                f"Project already has {active_count} active shot generations "
                f"(max {MAX_CONCURRENT_ACTIVE_SHOTS_PER_PROJECT})."
            )
        if project.fact_binding_mode is FactBindingMode.BOUND:
            await verify_bound_facts_for_update(self._session, project)
        if shot.bound_fact_ids:
            await self._verify_shot_fact_ids(project, shot.bound_fact_ids)
        from app.domain.video.avatar_rights import shot_requires_licensed_voice

        if (
            shot.shot_kind is not ShotKind.STANDARD_GEN
            or shot.avatar_asset_id is not None
            or shot.voice_asset_id is not None
            or shot.lip_sync_enabled
            or shot_requires_licensed_voice(
                shot_kind=shot.shot_kind.value,
                lip_sync_enabled=shot.lip_sync_enabled,
                locale=shot.locale,
                derivation_kind=project.derivation_kind,
                brief=project.brief,
            )
        ):
            await self._validate_b9_shot_fields(
                project,
                shot_kind=shot.shot_kind,
                avatar_asset_id=shot.avatar_asset_id,
                avatar_owner_scope=shot.avatar_owner_scope,
                voice_asset_id=shot.voice_asset_id,
                voice_owner_scope=shot.voice_owner_scope,
                locale=shot.locale,
                target_region=shot.target_region,
                lip_sync_enabled=shot.lip_sync_enabled,
                action="shot_dispatch_rights_check",
            )
        validate_shot_voiceover_duration(
            shot.voiceover_text,
            duration_seconds=shot.duration_seconds,
            language=shot.locale if shot.locale != "zh-CN" else str(project.brief.get("language") or "zh-CN"),
            speed=_safe_float(project.brief.get("tts_speed"), 1.0),
        )

        previous_version = shot.current_version_number
        next_version = previous_version + 1
        is_regen = previous_version >= 1
        now = datetime.now(UTC)
        # Clear any stale single-shot cancel marker or queued entry for this shot.
        cancel_ids = _read_cancel_requested_shot_ids(project)
        queued_ids, paused_reason = read_generate_all_queue(project)
        brief_updates: dict[str, Any] = {}
        brief_removes: list[str] = []
        if str(shot.id) in cancel_ids:
            next_cancel_ids = [cid for cid in cancel_ids if cid != str(shot.id)]
            if next_cancel_ids:
                brief_updates[CANCEL_REQUESTED_SHOT_IDS_KEY] = next_cancel_ids
            else:
                brief_removes.append(CANCEL_REQUESTED_SHOT_IDS_KEY)
        if shot.id in queued_ids:
            next_queued_ids = [str(sid) for sid in queued_ids if sid != shot.id]
            if next_queued_ids:
                brief_updates[GENERATE_ALL_QUEUE_KEY] = {
                    "shot_ids": next_queued_ids,
                    "paused_reason": paused_reason,
                }
            else:
                brief_removes.append(GENERATE_ALL_QUEUE_KEY)
        if brief_updates or brief_removes:
            await self._projects.update_brief_fields(
                project_id,
                brief_updates,
                remove_keys=tuple(brief_removes),
                updated_at=now,
            )
        # F-ACC-R1-003: when retrying a failed/cancelled shot whose paid video clip already
        # succeeded and whose visual inputs are unchanged, carry the clip forward so the
        # worker reuses it without charging video credits a second time.
        reuse_clip_path: str | None = None
        reuse_clip_sha256: str | None = None
        reuse_clip_duration: float | None = None
        reuse_provider_duration: int | None = None
        if not regenerate_reason and shot.current_version_id is not None:
            prev_ver = await self._shots.get_shot_version(shot.current_version_id)
            if (
                prev_ver is not None
                and prev_ver.status in (ShotStatus.FAILED, ShotStatus.CANCELLED)
                and prev_ver.clip_storage_path
                and prev_ver.clip_sha256
            ):
                from app.domain.video.contracts import video_route

                default_model = video_route(project.scene).primary
                eff_model = model or default_model
                prev_model = prev_ver.model or default_model
                eff_aspect = aspect_ratio or str(project.brief.get("aspect_ratio") or "9:16")
                prev_aspect = prev_ver.aspect_ratio or str(
                    project.brief.get("aspect_ratio") or "9:16"
                )
                eff_res = resolution or prev_ver.resolution
                if (
                    prev_ver.prompt_snapshot == shot.visual_prompt
                    and prev_ver.duration_seconds == shot.duration_seconds
                    and prev_model == eff_model
                    and prev_ver.resolution == eff_res
                    and prev_aspect == eff_aspect
                    and prev_ver.seed == seed
                    and prev_ver.shot_kind is shot.shot_kind
                    and prev_ver.avatar_asset_id == shot.avatar_asset_id
                    and prev_ver.avatar_owner_scope == shot.avatar_owner_scope
                ):
                    reuse_clip_path = prev_ver.clip_storage_path
                    reuse_clip_sha256 = prev_ver.clip_sha256
                    reuse_clip_duration = prev_ver.clip_duration_seconds
                    reuse_provider_duration = prev_ver.requested_provider_duration_seconds
        digest = compute_shot_version_input_digest(
            shot_id=shot.id,
            version=next_version,
            visual_prompt=shot.visual_prompt,
            voiceover_text=shot.voiceover_text,
            caption_text=shot.caption_text,
            duration_seconds=shot.duration_seconds,
            bound_fact_ids=shot.bound_fact_ids,
            model=model,
            resolution=resolution,
            aspect_ratio=aspect_ratio,
            seed=seed,
            shot_kind=shot.shot_kind,
            avatar_asset_id=shot.avatar_asset_id,
            avatar_owner_scope=shot.avatar_owner_scope,
            voice_asset_id=shot.voice_asset_id,
            voice_owner_scope=shot.voice_owner_scope,
            locale=shot.locale,
            target_region=shot.target_region,
            lip_sync_enabled=shot.lip_sync_enabled,
        )
        version_id = uuid4()
        version = VideoShotVersion(
            id=version_id,
            shot_id=shot.id,
            project_id=project_id,
            version_number=next_version,
            status=ShotStatus.PENDING,
            prompt_snapshot=shot.visual_prompt,
            voiceover_snapshot=shot.voiceover_text,
            caption_snapshot=shot.caption_text,
            duration_seconds=shot.duration_seconds,
            requested_provider_duration_seconds=reuse_provider_duration,
            bound_fact_ids_snapshot=shot.bound_fact_ids,
            model=model,
            resolution=resolution,
            aspect_ratio=aspect_ratio or str(project.brief.get("aspect_ratio") or "9:16"),
            seed=seed,
            consistency_mode="text_only",
            degraded_fields=(),
            input_digest=digest,
            idempotency_key=shot_version_idempotency_key(
                project_id,
                StepKey.SEEDANCE_CLIPS.value,
                shot.id,
                next_version,
                digest,
            ),
            keyframe_storage_path=None,
            keyframe_sha256=None,
            clip_storage_path=reuse_clip_path,
            clip_sha256=reuse_clip_sha256,
            clip_duration_seconds=reuse_clip_duration,
            tts_storage_path=None,
            tts_sha256=None,
            tts_duration_seconds=None,
            credits_reserved=0,
            credits_settled=0,
            credits_released=0,
            error_code=None,
            error_detail=None,
            regenerate_reason=regenerate_reason[:500] if regenerate_reason else None,
            created_at=now,
            updated_at=now,
            shot_kind=shot.shot_kind,
            avatar_asset_id=shot.avatar_asset_id,
            avatar_owner_scope=shot.avatar_owner_scope,
            voice_asset_id=shot.voice_asset_id,
            voice_owner_scope=shot.voice_owner_scope,
            locale=shot.locale,
            target_region=shot.target_region,
            lip_sync_enabled=shot.lip_sync_enabled,
        )
        await self._shots.create_shot_version(version)
        updated_shot = await self._shots.update_shot(
            project_id,
            shot.id,
            values={
                "status": ShotStatus.PENDING.value,
                "current_version_id": version_id,
                "current_version_number": next_version,
                "invalidated_downstream": True if is_regen else shot.invalidated_downstream,
            },
            updated_at=now,
        )
        assert updated_shot is not None
        if is_regen:
            await self._projects.update_stale_flags(
                project_id, assembly_stale=True, review_stale=True, updated_at=now
            )
        outbox = await self._outbox.enqueue_shot(
            project_id,
            shot_id=shot.id,
            shot_version_id=version_id,
            step_key=StepKey.SEEDANCE_CLIPS.value,
            project_revision=project.revision,
            task_name=VIDEO_PROJECT_TASK_NAME,
        )
        reserved_credits = _estimate_shot_reserved_credits(
            project,
            shot,
            model=model,
            resolution=resolution or "720p",
            aspect_ratio=aspect_ratio or str(project.brief.get("aspect_ratio") or "9:16"),
            reuse_paid_clip=reuse_clip_path is not None,
        )
        if is_regen:
            await self._shots.append_stream_event(
                project_id,
                EVENT_SHOT_REGENERATING,
                build_shot_regenerating_payload(
                    shot_id=shot.id,
                    version=next_version,
                    previous_version=previous_version,
                    credits_reserved=reserved_credits,
                    shot_kind=shot.shot_kind.value if shot.shot_kind is not ShotKind.STANDARD_GEN else None,
                    locale=shot.locale if shot.locale != "zh-CN" else None,
                ),
                occurred_at=now,
            )
        else:
            await self._shots.append_stream_event(
                project_id,
                EVENT_SHOT_GENERATION_STARTED,
                build_shot_generation_started_payload(
                    shot_id=shot.id,
                    version=next_version,
                    credits_reserved=reserved_credits,
                    shot_kind=shot.shot_kind.value if shot.shot_kind is not ShotKind.STANDARD_GEN else None,
                    locale=shot.locale if shot.locale != "zh-CN" else None,
                ),
                occurred_at=now,
            )
        return ShotDispatchResult(
            shot=updated_shot,
            version=version,
            outbox_id=outbox.id,
            is_regeneration=is_regen,
        )

    async def dispatch_generate_all_shots_with_queue(
        self,
        project_id: UUID,
        *,
        only_pending_or_failed: bool = True,
        enqueue_overflow: bool = True,
    ) -> BatchShotDispatchPlan:
        """Dispatch up to the per-project concurrency cap and queue remaining shots (F-ACC-R2-002)."""
        project = await self._require_mutable_project(project_id)
        shots = await self._shots.list_shots(project_id)
        results: list[ShotDispatchResult] = []
        queued_shots: list[VideoShot] = []
        active_count = await self._shots.count_active_versions(project_id)
        available = max(0, MAX_CONCURRENT_ACTIVE_SHOTS_PER_PROJECT - active_count)
        for shot in shots:
            if only_pending_or_failed and shot.status not in (
                ShotStatus.PENDING,
                ShotStatus.FAILED,
                ShotStatus.CANCELLED,
            ):
                continue
            active_ver = await self._shots.get_active_version_for_shot(shot.id)
            if active_ver is not None:
                # Round 2 I-5: resuming a quota/balance-blocked PENDING version does not add a new active slot.
                if active_ver.status is ShotStatus.PENDING and _is_quota_or_balance_code(
                    active_ver.error_code
                ):
                    results.append(await self.dispatch_shot_generation(project_id, shot.id))
                continue
            if available > 0:
                results.append(await self.dispatch_shot_generation(project_id, shot.id))
                available -= 1
            elif enqueue_overflow:
                queued_shots.append(shot)

        now = datetime.now(UTC)
        # Clear single-shot cancel markers for shots re-queued/dispatched and persist fresh queue.
        cancel_ids = _read_cancel_requested_shot_ids(project)
        target_ids = {str(s.id) for s in queued_shots} | {str(r.shot.id) for r in results}
        next_cancel_ids = [cid for cid in cancel_ids if cid not in target_ids]
        updates: dict[str, Any] = {}
        removes: list[str] = []
        if enqueue_overflow:
            if queued_shots:
                updates[GENERATE_ALL_QUEUE_KEY] = {
                    "shot_ids": [str(s.id) for s in queued_shots],
                    "paused_reason": None,
                }
            else:
                removes.append(GENERATE_ALL_QUEUE_KEY)
        if len(next_cancel_ids) != len(cancel_ids):
            if next_cancel_ids:
                updates[CANCEL_REQUESTED_SHOT_IDS_KEY] = next_cancel_ids
            else:
                removes.append(CANCEL_REQUESTED_SHOT_IDS_KEY)
        if updates or removes:
            await self._projects.update_brief_fields(
                project_id,
                updates,
                remove_keys=tuple(removes),
                updated_at=now,
            )

        for queue_pos, queued_shot in enumerate(queued_shots, start=1):
            await self._shots.append_stream_event(
                project_id,
                EVENT_SHOT_QUEUED,
                build_shot_queued_payload(
                    shot_id=queued_shot.id,
                    position=queued_shot.position,
                    queue_position=queue_pos,
                ),
                occurred_at=now,
            )

        return BatchShotDispatchPlan(
            dispatched=results,
            queued_shot_ids=tuple(s.id for s in queued_shots),
        )

    async def pause_queued_shots(self, project_id: UUID, *, reason: str) -> bool:
        """Pause queued shots on balance/quota exhaustion without marking them failed."""
        project = await self._projects.get_for_update(project_id)
        if project is None:
            return False
        queued_ids, _existing_reason = read_generate_all_queue(project)
        if not queued_ids:
            return False
        await self._projects.update_brief_fields(
            project_id,
            {
                GENERATE_ALL_QUEUE_KEY: {
                    "shot_ids": [str(sid) for sid in queued_ids],
                    "paused_reason": reason[:64],
                }
            },
            updated_at=datetime.now(UTC),
        )
        return True

    async def clear_queued_shots(self, project_id: UUID) -> list[UUID]:
        """Clear any queued shots for a project, returning the previously queued shot IDs."""
        project = await self._projects.get_for_update(project_id)
        if project is None:
            return []
        queued_ids, _reason = read_generate_all_queue(project)
        if queued_ids or (
            isinstance(project.brief, dict) and GENERATE_ALL_QUEUE_KEY in project.brief
        ):
            await self._projects.update_brief_fields(
                project_id,
                {},
                remove_keys=(GENERATE_ALL_QUEUE_KEY,),
                updated_at=datetime.now(UTC),
            )
        return queued_ids

    async def advance_queued_shots(self, project_id: UUID) -> list[ShotDispatchResult]:
        """Idempotently dispatch queued shots up to the concurrency cap under project FOR UPDATE lock."""
        project = await self._projects.get_for_update(project_id)
        if project is None:
            return []
        queued_ids, paused_reason = read_generate_all_queue(project)
        if not queued_ids:
            return []
        now = datetime.now(UTC)
        if (
            project.cancel_requested_at is not None
            or project.cancelled_at is not None
            or project.archived_at is not None
        ):
            await self._projects.update_brief_fields(
                project_id,
                {},
                remove_keys=(GENERATE_ALL_QUEUE_KEY,),
                updated_at=now,
            )
            return []
        if paused_reason is not None:
            return []

        # Pause queue instead of auto-dispatching if any active version is already quota/balance-paused.
        all_shots = await self._shots.list_shots(project_id)
        for existing_shot in all_shots:
            active_ver = await self._shots.get_active_version_for_shot(existing_shot.id)
            if (
                active_ver is not None
                and active_ver.status is ShotStatus.PENDING
                and _is_quota_or_balance_code(active_ver.error_code)
            ):
                await self._projects.update_brief_fields(
                    project_id,
                    {
                        GENERATE_ALL_QUEUE_KEY: {
                            "shot_ids": [str(sid) for sid in queued_ids],
                            "paused_reason": str(active_ver.error_code)[:64],
                        }
                    },
                    updated_at=now,
                )
                return []

        active_count = await self._shots.count_active_versions(project_id)
        available = max(0, MAX_CONCURRENT_ACTIVE_SHOTS_PER_PROJECT - active_count)
        if available <= 0:
            return []

        dispatched: list[ShotDispatchResult] = []
        remaining_ids: list[UUID] = []
        for sid in queued_ids:
            shot = await self._shots.get_shot(project_id, sid)
            if (
                shot is None
                or shot.archived_at is not None
                or shot.status not in (ShotStatus.PENDING, ShotStatus.FAILED, ShotStatus.CANCELLED)
            ):
                continue
            if await self._shots.get_active_version_for_shot(sid) is not None:
                continue
            if available > 0:
                try:
                    res = await self.dispatch_shot_generation(project_id, sid)
                except ShotSubmitActiveError:
                    continue
                except ShotConcurrencyLimitError:
                    remaining_ids.append(sid)
                    available = 0
                    continue
                dispatched.append(res)
                available -= 1
            else:
                remaining_ids.append(sid)

        if remaining_ids:
            await self._projects.update_brief_fields(
                project_id,
                {
                    GENERATE_ALL_QUEUE_KEY: {
                        "shot_ids": [str(sid) for sid in remaining_ids],
                        "paused_reason": None,
                    }
                },
                updated_at=now,
            )
        else:
            await self._projects.update_brief_fields(
                project_id,
                {},
                remove_keys=(GENERATE_ALL_QUEUE_KEY,),
                updated_at=now,
            )
        return dispatched

    async def cancel_shot(
        self,
        project_id: UUID,
        shot_id: UUID,
    ) -> VideoShot:
        project = await self._projects.get_for_update(project_id)
        if project is None:
            raise VideoProjectNotFound(str(project_id))
        shot = await self._shots.get_shot(project_id, shot_id, for_update=True)
        if shot is None:
            raise ShotNotFoundError(f"Shot {shot_id} was not found.")
        now = datetime.now(UTC)
        # F-ACC-R2-002: cancelling a single shot stops auto-continuation of queued shots.
        prev_queued_ids = await self.clear_queued_shots(project_id)
        active_ver = await self._shots.get_active_version_for_shot(shot_id)
        if active_ver is not None and active_ver.status is ShotStatus.PENDING:
            _act_cr, _set_cr, rel_cr = await self._ledger.get_shot_version_credit_totals(
                project_id, active_ver.id
            )
            await self._shots.update_shot_version(
                active_ver.id,
                values={
                    "status": ShotStatus.CANCELLED.value,
                    "credits_released": rel_cr,
                    "finished_at": now,
                },
                updated_at=now,
            )
            shot = await self._shots.update_shot(
                project_id,
                shot.id,
                values={"status": ShotStatus.CANCELLED.value},
                updated_at=now,
            ) or shot
            await self._shots.append_stream_event(
                project_id,
                EVENT_SHOT_CANCELLED,
                build_shot_cancelled_payload(
                    shot_id=shot.id,
                    version=active_ver.version_number,
                    credits_released=rel_cr if rel_cr > 0 else None,
                ),
                occurred_at=now,
            )
        elif active_ver is not None and active_ver.status is ShotStatus.GENERATING:
            cancel_ids = _read_cancel_requested_shot_ids(project)
            if str(shot.id) not in cancel_ids:
                await self._projects.update_brief_fields(
                    project_id,
                    {CANCEL_REQUESTED_SHOT_IDS_KEY: [*cancel_ids, str(shot.id)]},
                    updated_at=now,
                )
        elif shot.id in prev_queued_ids and shot.status is ShotStatus.PENDING:
            shot = await self._shots.update_shot(
                project_id,
                shot.id,
                values={"status": ShotStatus.CANCELLED.value},
                updated_at=now,
            ) or shot
            await self._shots.append_stream_event(
                project_id,
                EVENT_SHOT_CANCELLED,
                build_shot_cancelled_payload(
                    shot_id=shot.id,
                    version=shot.current_version_number,
                    credits_released=None,
                ),
                occurred_at=now,
            )
        for other_qid in prev_queued_ids:
            if other_qid == shot.id:
                continue
            other_shot = await self._shots.get_shot(project_id, other_qid)
            if other_shot is not None:
                await self._shots.append_stream_event(
                    project_id,
                    EVENT_SHOT_UPDATED,
                    build_shot_updated_payload(
                        shot_id=other_shot.id,
                        position=other_shot.position,
                        invalidated_downstream=other_shot.invalidated_downstream,
                    ),
                    occurred_at=now,
                )
        return shot

    async def cancel_project(self, project_id: UUID) -> CancelProjectResult:
        """Stop new paid submits while letting in-flight provider tasks finish reconciling."""
        project = await self._projects.get_for_update(project_id)
        if project is None:
            raise VideoProjectNotFound(str(project_id))
        now = datetime.now(UTC)
        if project.cancel_requested_at is None:
            await self._projects.set_cancel_requested(project_id, requested_at=now)
        prev_queued_ids = set(await self.clear_queued_shots(project_id))

        shots = await self._shots.list_shots(project_id)
        completed_count = 0
        cancelled_count = 0
        reconciling_count = 0
        for shot in shots:
            active_ver = await self._shots.get_active_version_for_shot(shot.id)
            if active_ver is not None:
                if active_ver.status is ShotStatus.PENDING:
                    # Fixed lock order: video_projects (held) -> video_project_shots -> video_project_shot_versions.
                    locked_shot = await self._shots.get_shot(
                        project_id, shot.id, for_update=True
                    )
                    if locked_shot is None:
                        continue
                    _act_cr, _set_cr, rel_cr = await self._ledger.get_shot_version_credit_totals(
                        project_id, active_ver.id
                    )
                    await self._shots.update_shot_version(
                        active_ver.id,
                        values={
                            "status": ShotStatus.CANCELLED.value,
                            "credits_released": rel_cr,
                            "finished_at": now,
                        },
                        updated_at=now,
                    )
                    await self._shots.update_shot(
                        project_id,
                        shot.id,
                        values={"status": ShotStatus.CANCELLED.value},
                        updated_at=now,
                    )
                    await self._shots.append_stream_event(
                        project_id,
                        EVENT_SHOT_CANCELLED,
                        build_shot_cancelled_payload(
                            shot_id=shot.id,
                            version=active_ver.version_number,
                            credits_released=rel_cr if rel_cr > 0 else None,
                        ),
                        occurred_at=now,
                    )
                    cancelled_count += 1
                else:
                    # Already submitted (generating/reconciling): MUST keep polling/reconciling.
                    reconciling_count += 1
            elif shot.id in prev_queued_ids and shot.status is ShotStatus.PENDING:
                await self._shots.update_shot(
                    project_id,
                    shot.id,
                    values={"status": ShotStatus.CANCELLED.value},
                    updated_at=now,
                )
                await self._shots.append_stream_event(
                    project_id,
                    EVENT_SHOT_CANCELLED,
                    build_shot_cancelled_payload(
                        shot_id=shot.id,
                        version=shot.current_version_number,
                        credits_released=None,
                    ),
                    occurred_at=now,
                )
                cancelled_count += 1
            elif shot.status is ShotStatus.SUCCEEDED:
                completed_count += 1
            elif shot.status is ShotStatus.CANCELLED:
                cancelled_count += 1

        # Refresh project entity before calling mark_cancelled.
        project = await self._projects.get_for_update(project_id) or project
        if reconciling_count == 0 and project.cancelled_at is None:
            proj_summary = await self._ledger.get_project_summary(project_id)
            cancelled_project = project.mark_cancelled(now=now)
            await self._projects.save(cancelled_project)
            project = cancelled_project
            await self._shots.append_stream_event(
                project_id,
                EVENT_PROJECT_CANCELLED,
                build_project_cancelled_payload(
                    completed_shot_count=completed_count,
                    cancelled_shot_count=cancelled_count,
                    reconciling_shot_count=0,
                    credits_released_total=(
                        proj_summary.credits_released
                        if proj_summary.entry_count > 0
                        else None
                    ),
                ),
                occurred_at=now,
            )
        return CancelProjectResult(
            project=project,
            completed_shot_count=completed_count,
            cancelled_shot_count=cancelled_count,
            reconciling_shot_count=reconciling_count,
        )

    async def _require_mutable_project(self, project_id: UUID) -> VideoProject:
        project = await self._projects.get_for_update(project_id)
        if project is None:
            raise VideoProjectNotFound(str(project_id))
        if project.cancelled_at is not None or project.cancel_requested_at is not None:
            raise ProjectCancelledError("This project has been cancelled.")
        persisted_shots = await self._shots.list_shots(project_id, include_archived=True)
        if not persisted_shots and project_legacy_single_clip_shot(project) is not None:
            raise LegacyProjectReadOnlyError(
                "Historical single-clip projects are read-only and cannot modify shots."
            )
        return project

    async def _verify_shot_fact_ids(
        self,
        project: VideoProject,
        fact_ids: Sequence[UUID],
    ) -> None:
        if not fact_ids:
            return
        if project.fact_binding_mode is not FactBindingMode.BOUND:
            raise FactBindingInvalidError("Unbound projects cannot bind facts to shots.")
        selected = set(project.selected_fact_ids)
        for fid in fact_ids:
            if fid not in selected:
                raise FactBindingInvalidError(
                    f"Fact {fid} is not in project.selected_fact_ids."
                )
        facts_by_id = await self._products.get_facts(list(fact_ids))
        for fid in fact_ids:
            fact = facts_by_id.get(fid)
            if (
                fact is None
                or fact.snapshot_id != project.fact_snapshot_id
                or fact.status not in {FactStatus.CONFIRMED, FactStatus.LOCKED}
            ):
                raise FactNotConfirmedError(
                    f"Fact {fid} is not confirmed or locked for this project snapshot."
                )

    async def _validate_b9_shot_fields(
        self,
        project: VideoProject,
        *,
        shot_kind: ShotKind,
        avatar_asset_id: UUID | None,
        avatar_owner_scope: str | None,
        voice_asset_id: UUID | None,
        voice_owner_scope: str | None,
        locale: str,
        target_region: str | None,
        lip_sync_enabled: bool = False,
        action: str,
    ) -> str | None:
        from app.application.talent_rights import TalentRightsService
        from app.domain.video.avatar_rights import shot_requires_licensed_voice
        from app.domain.video.locales import (
            validate_enabled_target_region,
            validate_supported_dubbing_locale,
            validate_target_region,
        )

        requires_voice = (
            shot_requires_licensed_voice(
                shot_kind=shot_kind.value,
                lip_sync_enabled=lip_sync_enabled,
                locale=locale,
                derivation_kind=project.derivation_kind,
                brief=project.brief,
            )
            or voice_asset_id is not None
        )
        requires_avatar = shot_kind is not ShotKind.STANDARD_GEN or avatar_asset_id is not None
        needs_talent = requires_avatar or requires_voice
        if not needs_talent and not lip_sync_enabled and locale == "zh-CN" and target_region is None:
            return None

        norm_locale = validate_supported_dubbing_locale(locale)
        eff_region = target_region or (
            str(project.brief.get("target_region"))
            if isinstance(project.brief, dict) and project.brief.get("target_region")
            else None
        )
        if not needs_talent:
            if lip_sync_enabled or norm_locale != "zh-CN":
                return validate_enabled_target_region(eff_region, required=False)
            return validate_target_region(eff_region, required=False)

        validated_region = validate_enabled_target_region(eff_region, required=True)
        rights_shot_kind = (
            ShotKind.AVATAR_TALKING_HEAD.value
            if (shot_kind is ShotKind.STANDARD_GEN and lip_sync_enabled)
            else shot_kind.value
        )
        rights_svc = TalentRightsService(self._session, tenant_id=self._projects._tenant_id)
        if requires_avatar:
            await rights_svc.assert_authorized(
                asset_id=avatar_asset_id,
                owner_scope=avatar_owner_scope or "platform",
                expected_subject_type="avatar_likeness",
                target_region=validated_region,
                locale=norm_locale,
                shot_kind=rights_shot_kind,
                actor_id=project.created_by_user_id or "studio",
                actor_channel="studio",
                action=action,
            )
        if requires_voice:
            await rights_svc.assert_authorized(
                asset_id=voice_asset_id,
                owner_scope=voice_owner_scope or "platform",
                expected_subject_type="voice",
                target_region=validated_region,
                locale=norm_locale,
                shot_kind=rights_shot_kind,
                actor_id=project.created_by_user_id or "studio",
                actor_channel="studio",
                action=action,
            )
        return validated_region

    async def _maybe_upgrade_project_sell_card_for_b9_shot(
        self,
        project: VideoProject,
        shot: VideoShot,
    ) -> None:
        needs_b9_card = (
            shot.shot_kind is not ShotKind.STANDARD_GEN
            or shot.lip_sync_enabled
            or (shot.locale or "zh-CN") != "zh-CN"
            or shot.avatar_asset_id is not None
            or shot.voice_asset_id is not None
        )
        if not needs_b9_card:
            return
        from sqlalchemy import update as sa_update

        from app.adapters.db.video_project_models import VideoProjectRecord
        from app.settings import settings

        target_ver = settings.avatar_dubbing_sell_price_card_version
        if project.sell_price_card_version == target_ver:
            return
        summary = await self._ledger.get_project_summary(project.id)
        if summary.entry_count > 0:
            return
        await self._session.execute(
            sa_update(VideoProjectRecord)
            .where(
                VideoProjectRecord.id == project.id,
                VideoProjectRecord.tenant_id == self._projects._tenant_id,
            )
            .values(sell_price_card_version=target_ver)
        )


def _effective_target_duration(project: VideoProject) -> int:
    if project.target_duration_seconds in (15, 30):
        return int(project.target_duration_seconds)
    raw = project.brief.get("duration_seconds")
    if isinstance(raw, (int, float)) and not isinstance(raw, bool) and int(raw) in (15, 30):
        return int(raw)
    return 15


def _safe_float(value: object, default: float) -> float:
    if isinstance(value, bool):
        return default
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return default
    return default


def attempt_status_is_active(status: str) -> bool:
    return status in ACTIVE_ATTEMPT_STATUSES
