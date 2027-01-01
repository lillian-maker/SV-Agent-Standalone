"""Multi-aspect-ratio derivation service (B8 / AD-11).

Rules (Coordinator approval Q1=A, M1=A + PR #13 rework items #10, #11, #12):
- Each derived aspect ratio creates an independent child VideoProject linked via parent_project_id.
- `crop_reframe`:
  - Request transaction validates readiness/waiver, enforces quotas, reserves 20 credits on
    `sell-provisional-v2` (`operation='aspect_reframe'`), and enqueues an outbox job.
    NO FFmpeg runs inside the HTTP request or while holding the tenant points lock.
  - Worker (`execute_aspect_reframe_project`) re-composes from RAW shot clips (NEVER final.mp4),
    re-burns subtitles for the target dimensions, stores output at
    `tenants/{tenant_id}/{child_id}/final.mp4`, settles 20 credits, and mints delivery envelope.
- `regenerate`:
  - Clones storyboard/shots into a child project with target aspect ratio, reuses confirmed TTS
    audio at 0 credits, enqueues every shot onto the outbox (NO fake `credits_charged` at
    creation), and auto-assembles on completion.
- Derived projects count toward active project concurrency and daily/monthly credit quotas.
- Parent waiver/freeze blocks derivation and propagates to derived child delivery via lineage.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.adapters.db.points_ledger_repository import PointsLedgerRepository
from app.adapters.db.video_project_models import VideoProjectRecord
from app.adapters.db.video_project_outbox_repository import VideoProjectOutboxRepository
from app.adapters.db.video_project_repository import VideoProjectRepository
from app.adapters.db.video_shot_repository import VideoShotRepository
from app.adapters.media.ffmpeg_assembler import FfmpegMediaAssembler
from app.adapters.storage.tenant_paths import tenant_project_relative_prefix
from app.application.fair_scheduler import QUEUE_VIDEO_INTERACTIVE
from app.application.outbox import VIDEO_PROJECT_TASK_NAME
from app.application.points_ledger import (
    ArtifactWaivedNotDeliverableError,
    PointsLedgerService,
)
from app.application.talent_rights import TalentRightsService
from app.application.tenant_quotas import TenantQuotaService
from app.domain.billing.sell_price_card import (
    DEFAULT_B8_SELL_PRICE_CARD_VERSION,
    load_sell_price_card_registry,
)
from app.domain.common.canonical import canonical_digest
from app.domain.sage_contracts.error_codes import seller_user_message
from app.domain.video.aspect_ratio import (
    ALLOWED_ASPECT_RATIOS,
    ALLOWED_CROP_ANCHORS,
    resolve_output_dimensions,
    resolve_reframe_fit_mode,
)
from app.domain.video.avatar_rights import (
    AiDisclosureError,
    AiDisclosurePolicy,
    TalentLicenseError,
    evaluate_talent_rights,
    resolve_ai_disclosure_policy,
    resolve_project_ai_disclosure_policy,
    shot_requires_licensed_voice,
)
from app.domain.video.contracts import video_model, video_route
from app.domain.video.locales import (
    LocaleNotSupportedError,
    TargetRegionInvalidError,
    TargetRegionNotEnabledError,
    TargetRegionRequiredError,
    validate_enabled_target_region,
    validate_supported_dubbing_locale,
    validate_target_region,
)
from app.domain.video.projects import (
    VideoProject,
    VideoProjectStatus,
    VideoProjectStep,
    VideoStepStatus,
)
from app.domain.video.scenes import StepKey
from app.domain.video.shots import (
    ShotKind,
    ShotStatus,
    TransitionType,
    VideoShot,
    VideoShotVersion,
    compute_multishot_timeline,
)
from app.observability.logging import redact_text
from app.ports.media_assembly import (
    MediaAssembler,
    MediaAssemblyError,
    MediaAssemblyRequest,
    TimedAudioTrack,
    TransitionSpec,
)
from app.ports.media_quality import MediaQualityError, MediaQualityProbe
from app.ports.object_store import ObjectStore
from app.settings import settings

DerivationMode = Literal["crop_reframe", "regenerate"]


class AspectDerivationError(Exception):
    def __init__(self, code: str, http_status: int, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.http_status = http_status


@dataclass(frozen=True, slots=True)
class DerivedAspectResult:
    project_id: UUID | None
    parent_project_id: UUID
    aspect_ratio: str
    mode: DerivationMode
    crop_anchor: str
    status: str
    credits_charged: int
    sell_price_card_version: str
    width: int
    height: int
    estimated_credits: int = 0
    outbox_ids: tuple[UUID, ...] = ()
    storage_path: str | None = None
    sha256: str | None = None
    subtitles_path: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "project_id": str(self.project_id),
            "parent_project_id": str(self.parent_project_id),
            "aspect_ratio": self.aspect_ratio,
            "derivation_kind": "aspect_ratio",
            "derivation_mode": self.mode,
            "crop_anchor": self.crop_anchor,
            "status": self.status,
            "credits_charged": self.credits_charged,
            "estimated_credits": self.estimated_credits,
            "sell_price_card_version": self.sell_price_card_version,
            "width": self.width,
            "height": self.height,
            "storage_path": self.storage_path,
            "sha256": self.sha256,
            "subtitles_path": self.subtitles_path,
        }


def _srt_timestamp(seconds: float) -> str:
    ms_total = max(0, round(seconds * 1000))
    hours, rem = divmod(ms_total, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    secs, ms = divmod(rem, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{ms:03d}"


def _extract_source_aspect_ratio(project: VideoProject) -> str:
    raw = str(project.brief.get("aspect_ratio") or "9:16").strip()
    return raw if raw in ALLOWED_ASPECT_RATIOS else "9:16"


def _provider_resolution_for_tier(model_id: str, quality_tier: str) -> str:
    spec = video_model(model_id)
    tier = quality_tier.strip().lower()
    if tier == "high":
        for cand in ("1080p", "2K", "4k"):
            if cand in spec.resolutions:
                return cand
    for cand in ("768P", "720p", "540p"):
        if cand in spec.resolutions:
            return cand
    return spec.resolutions[0]


def _resolve_raw_clips_and_captions(
    project: VideoProject,
    shots: Sequence[VideoShot],
    output_root: Path,
) -> tuple[
    tuple[Path, ...],
    tuple[float, ...],
    tuple[TransitionSpec, ...],
    tuple[TimedAudioTrack, ...],
    Path | None,
    list[tuple[float, float, str]],
]:
    """Locate RAW shot clips (never final.mp4) plus audio tracks and caption cues."""
    if shots and all(s.status is ShotStatus.SUCCEEDED and s.clip_storage_path for s in shots):
        ordered = sorted(shots, key=lambda s: s.position)
        windows = compute_multishot_timeline(
            ordered, target_duration_seconds=project.target_duration_seconds
        )
        clip_paths: list[Path] = []
        for s in ordered:
            candidate = (output_root / str(s.clip_storage_path)).resolve()
            if not candidate.is_file():
                raise AspectDerivationError(
                    "SOURCE_CLIPS_UNAVAILABLE",
                    409,
                    f"Raw clip file for shot {s.position} is missing on disk.",
                )
            clip_paths.append(candidate)
        clip_durations = tuple(w.prepared_duration_seconds for w in windows)
        transitions = tuple(
            TransitionSpec(
                transition_type=w.transition_out.value,
                duration_seconds=w.transition_out_duration_seconds,
            )
            for w in windows[:-1]
        )
        timed_vo = tuple(
            TimedAudioTrack(
                path=(output_root / str(s.tts_storage_path)).resolve(),
                start_seconds=w.start_seconds,
                duration_seconds=w.logical_duration_seconds,
            )
            for s, w in zip(ordered, windows, strict=True)
            if s.tts_storage_path and (output_root / str(s.tts_storage_path)).resolve().is_file()
        )
        cues = [
            (w.start_seconds, w.end_seconds, (s.caption_text or s.voiceover_text).strip())
            for s, w in zip(ordered, windows, strict=True)
            if (s.caption_text or s.voiceover_text).strip()
        ]
        return tuple(clip_paths), clip_durations, transitions, timed_vo, None, cues

    # Legacy single-clip fallback: ONLY allow raw seedance_clips.mp4, NEVER final.mp4.
    legacy_clip: Path | None = None
    legacy_vo: Path | None = None
    for step in project.steps:
        if step.key is StepKey.SEEDANCE_CLIPS and isinstance(step.output, dict):
            data = step.output.get("data")
            if isinstance(data, dict) and isinstance(data.get("storage_path"), str):
                candidate = (output_root / data["storage_path"]).resolve()
                if candidate.is_file() and candidate.name != "final.mp4":
                    legacy_clip = candidate
        if step.key is StepKey.TTS_AUDIO and isinstance(step.output, dict):
            data = step.output.get("data")
            if isinstance(data, dict) and isinstance(data.get("storage_path"), str):
                candidate = (output_root / data["storage_path"]).resolve()
                if candidate.is_file():
                    legacy_vo = candidate
    if legacy_clip is None:
        raise AspectDerivationError(
            "SOURCE_CLIPS_UNAVAILABLE",
            409,
            "Source project has no raw shot clips available for subtitle-free crop reframe.",
        )
    return (legacy_clip,), (), (), (), legacy_vo, []


def _prepare_child_steps(
    child: VideoProject,
    *,
    now: datetime,
    assemble_running: bool,
) -> VideoProject:
    assemble_idx = len(child.steps) - 1
    seen_assemble = False
    updated_steps: list[VideoProjectStep] = []
    for idx, st in enumerate(child.steps):
        if st.key is StepKey.ASSEMBLE_FINAL:
            assemble_idx = idx
            seen_assemble = True
            updated_steps.append(
                VideoProjectStep(
                    key=st.key,
                    label=st.label,
                    gate_after=None,  # Derived aspect children auto-complete to COMPLETED.
                    status=VideoStepStatus.RUNNING if assemble_running else VideoStepStatus.PENDING,
                    started_at=now if assemble_running else None,
                )
            )
        elif seen_assemble:
            updated_steps.append(
                VideoProjectStep(
                    key=st.key,
                    label=st.label,
                    gate_after=None,
                    status=VideoStepStatus.PENDING,
                )
            )
        else:
            updated_steps.append(
                VideoProjectStep(
                    key=st.key,
                    label=st.label,
                    gate_after=st.gate_after,
                    status=VideoStepStatus.SKIPPED,
                    output={"skipped": True, "reason": "aspect_ratio_derivation"},
                    started_at=now,
                    finished_at=now,
                )
            )
    return replace(
        child,
        status=VideoProjectStatus.RUNNING,
        steps=tuple(updated_steps),
        current_step_index=assemble_idx,
        updated_at=now,
    )


async def derive_aspect_ratios(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    source_project_id: UUID,
    target_aspect_ratios: Sequence[str],
    mode: DerivationMode = "crop_reframe",
    crop_anchor: str = "center",
    actor_user_id: str | None = None,
    output_root: Path | None = None,
    channel: str = "studio",
    dry_run: bool = False,
) -> list[DerivedAspectResult]:
    """Reserve/validate and enqueue async child projects for derived aspect ratios.

    Never runs FFmpeg inside the HTTP transaction or while holding the tenant ledger lock.
    """
    if mode not in {"crop_reframe", "regenerate"}:
        raise AspectDerivationError(
            "ASPECT_DERIVATION_INVALID",
            422,
            f"Unsupported derivation mode: {mode!r}.",
        )
    anchor = (crop_anchor or "center").strip().lower()
    if anchor not in ALLOWED_CROP_ANCHORS:
        raise AspectDerivationError(
            "ASPECT_DERIVATION_INVALID",
            422,
            f"Unsupported crop_anchor: {crop_anchor!r}.",
        )
    cleaned_ratios: list[str] = []
    for raw in target_aspect_ratios:
        ratio = str(raw).strip()
        if ratio not in ALLOWED_ASPECT_RATIOS:
            raise AspectDerivationError(
                "ASPECT_DERIVATION_INVALID",
                422,
                f"Unsupported aspect ratio: {ratio!r}.",
            )
        if ratio not in cleaned_ratios:
            cleaned_ratios.append(ratio)
    if not cleaned_ratios:
        raise AspectDerivationError(
            "ASPECT_DERIVATION_INVALID",
            422,
            "At least one target aspect ratio is required.",
        )

    p_repo = VideoProjectRepository(session, tenant_id=tenant_id)
    s_repo = VideoShotRepository(session, tenant_id=tenant_id)
    outbox_repo = VideoProjectOutboxRepository(session, tenant_id=tenant_id)
    source = await p_repo.get(source_project_id)
    if source is None:
        raise AspectDerivationError("NOT_FOUND", 404, "Source video project not found.")

    source_ratio = _extract_source_aspect_ratio(source)
    if source_ratio in cleaned_ratios:
        raise AspectDerivationError(
            "ASPECT_DERIVATION_INVALID",
            422,
            f"Target aspect ratio must differ from source aspect ratio {source_ratio}.",
        )

    has_final = any(
        step.key is StepKey.ASSEMBLE_FINAL
        and step.status is VideoStepStatus.COMPLETED
        and isinstance(step.output, dict)
        for step in source.steps
    )
    if source.status is not VideoProjectStatus.COMPLETED and not has_final:
        raise AspectDerivationError(
            "ASPECT_SOURCE_NOT_READY",
            409,
            "Source project must complete assembly before aspect-ratio derivation.",
        )

    ledger = PointsLedgerService(
        session,
        tenant_id=tenant_id,
        sell_price_card_version=DEFAULT_B8_SELL_PRICE_CARD_VERSION,
    )
    try:
        await ledger.assert_project_artifact_deliverable(source.id)
    except ArtifactWaivedNotDeliverableError as exc:
        raise AspectDerivationError("ARTIFACT_WAIVED_NOT_DELIVERABLE", 409, str(exc)) from exc

    shots = await s_repo.list_shots(source.id)
    source_versions = {v.id: v for v in await s_repo.list_project_versions(source.id)}
    root = (output_root or Path(settings.video_project_output_dir)).resolve()
    sell_registry = load_sell_price_card_registry()
    has_b9 = _project_has_b9_shots(source, shots)
    brief_target_region = (
        str(source.brief.get("target_region")).strip()
        if isinstance(source.brief, dict) and source.brief.get("target_region")
        else None
    )
    # W4-ACC-004: validate enabled target region (BOTH modes, incl. dry_run)
    # and talent licenses (regenerate mode, incl. dry_run) BEFORE any child project
    # creation, tenant lock, quota check, or ledger reserve.
    try:
        reframe_policy = _resolve_reframe_ai_disclosure_policy(source, shots)
        if reframe_policy is not None:
            validate_enabled_target_region(reframe_policy.target_region, required=True)
        if brief_target_region:
            validate_enabled_target_region(brief_target_region, required=True)
        for s in shots:
            shot_is_b9 = (
                s.shot_kind is not ShotKind.STANDARD_GEN
                or s.avatar_asset_id is not None
                or s.voice_asset_id is not None
                or bool(s.lip_sync_enabled)
                or (bool(s.locale) and s.locale != "zh-CN")
            )
            if s.target_region or shot_is_b9:
                validate_enabled_target_region(
                    s.target_region or brief_target_region, required=shot_is_b9
                )
        if mode == "regenerate":
            rights_svc = TalentRightsService(session, tenant_id=tenant_id)
            for s in shots:
                requires_avatar = (
                    s.shot_kind is not ShotKind.STANDARD_GEN or s.avatar_asset_id is not None
                )
                requires_voice = (
                    shot_requires_licensed_voice(
                        shot_kind=s.shot_kind.value,
                        lip_sync_enabled=bool(s.lip_sync_enabled),
                        locale=s.locale,
                        derivation_kind=source.derivation_kind,
                        brief=source.brief,
                    )
                    or s.voice_asset_id is not None
                )
                if not requires_avatar and not requires_voice:
                    continue
                eff_region = validate_enabled_target_region(
                    s.target_region or brief_target_region, required=True
                )
                eff_locale = validate_supported_dubbing_locale(s.locale or "zh-CN")
                rights_shot_kind = (
                    ShotKind.AVATAR_TALKING_HEAD.value
                    if (s.shot_kind is ShotKind.STANDARD_GEN and s.lip_sync_enabled)
                    else s.shot_kind.value
                )
                if requires_avatar:
                    if dry_run:
                        if s.avatar_asset_id is None:
                            raise TalentLicenseError(
                                "TALENT_LICENSE_NOT_FOUND",
                                422,
                                "Licensed avatar_asset_id is required.",
                            )
                        a_scope: Literal["platform", "tenant"] = (
                            "tenant" if s.avatar_owner_scope == "tenant" else "platform"
                        )
                        a_asset = await rights_svc.get_asset(s.avatar_asset_id, owner_scope=a_scope)
                        evaluate_talent_rights(
                            a_asset,
                            expected_subject_type="avatar_likeness",
                            target_region=eff_region,
                            locale=eff_locale,
                            shot_kind=rights_shot_kind,
                        )
                    else:
                        await rights_svc.assert_authorized(
                            asset_id=s.avatar_asset_id,
                            owner_scope=s.avatar_owner_scope or "platform",
                            expected_subject_type="avatar_likeness",
                            target_region=eff_region,
                            locale=eff_locale,
                            shot_kind=rights_shot_kind,
                            actor_id=actor_user_id or "studio",
                            actor_channel=channel,
                            action="aspect_regenerate_avatar_rights_check",
                        )
                if requires_voice:
                    if dry_run:
                        if s.voice_asset_id is None:
                            raise TalentLicenseError(
                                "TALENT_LICENSE_NOT_FOUND",
                                422,
                                "Licensed voice_asset_id is required.",
                            )
                        v_scope: Literal["platform", "tenant"] = (
                            "tenant" if s.voice_owner_scope == "tenant" else "platform"
                        )
                        v_asset = await rights_svc.get_asset(s.voice_asset_id, owner_scope=v_scope)
                        evaluate_talent_rights(
                            v_asset,
                            expected_subject_type="voice",
                            target_region=eff_region,
                            locale=eff_locale,
                            shot_kind=rights_shot_kind,
                        )
                    else:
                        await rights_svc.assert_authorized(
                            asset_id=s.voice_asset_id,
                            owner_scope=s.voice_owner_scope or "platform",
                            expected_subject_type="voice",
                            target_region=eff_region,
                            locale=eff_locale,
                            shot_kind=rights_shot_kind,
                            actor_id=actor_user_id or "studio",
                            actor_channel=channel,
                            action="aspect_regenerate_voice_rights_check",
                        )
    except (
        TalentLicenseError,
        AiDisclosureError,
        LocaleNotSupportedError,
        TargetRegionRequiredError,
        TargetRegionInvalidError,
        TargetRegionNotEnabledError,
    ) as exc:
        raise AspectDerivationError(
            exc.code,
            getattr(exc, "http_status", 422),
            str(exc),
        ) from exc

    effective_card_version = (
        settings.avatar_dubbing_sell_price_card_version
        if has_b9
        else DEFAULT_B8_SELL_PRICE_CARD_VERSION
    )
    ledger = PointsLedgerService(
        session,
        tenant_id=tenant_id,
        sell_price_card_version=effective_card_version,
    )
    quality_tier = str(source.brief.get("quality_tier") or "standard").strip().lower()
    if quality_tier not in sell_registry.get_card(
        effective_card_version
    ).video_credits_per_request_second:
        quality_tier = "standard"

    # Estimate upfront and enforce tenant lock + quotas + concurrency.
    per_ratio_credits: dict[str, int] = {}
    if mode == "crop_reframe":
        # Fast existence check only — NO FFmpeg inside the request/lock!
        _resolve_raw_clips_and_captions(source, shots, root)
        for ratio in cleaned_ratios:
            quote = sell_registry.quote_aspect_reframe(
                aspect_ratio=ratio,
                version=effective_card_version,
            )
            per_ratio_credits[ratio] = quote.credits
    else:
        if not shots:
            raise AspectDerivationError(
                "SOURCE_CLIPS_UNAVAILABLE",
                409,
                "Source project has no shots available for regenerate derivation.",
            )
        from app.application.studio_credits import ShotEstimateSpec, quote_shot_specs

        model_id = video_route(source.scene).primary
        shot_specs: list[ShotEstimateSpec] = []
        for s in shots:
            src_ver = (
                source_versions.get(s.current_version_id)
                if s.current_version_id is not None
                else None
            )
            reused_tts_path = (
                src_ver.tts_storage_path
                if src_ver is not None and src_ver.tts_storage_path
                else s.tts_storage_path
            )
            has_vo = bool((s.voiceover_text or "").strip())
            needs_tts = has_vo and not bool(reused_tts_path)
            use_dubbing = needs_tts and (
                s.voice_asset_id is not None
                or shot_requires_licensed_voice(
                    shot_kind=s.shot_kind.value,
                    lip_sync_enabled=bool(s.lip_sync_enabled),
                    locale=s.locale,
                    derivation_kind=source.derivation_kind,
                    brief=source.brief,
                )
            )
            shot_specs.append(
                ShotEstimateSpec(
                    duration_seconds=max(1, int(s.duration_seconds)),
                    shot_kind=(
                        "avatar_talking_head"
                        if s.shot_kind is ShotKind.AVATAR_TALKING_HEAD
                        else (
                            "product_holding_live"
                            if s.shot_kind is ShotKind.PRODUCT_HOLDING_LIVE
                            else "standard_gen"
                        )
                    ),
                    lip_sync_enabled=bool(s.lip_sync_enabled) and bool(reused_tts_path or has_vo),
                    include_voiceover=needs_tts,
                    use_dubbing_tts=use_dubbing,
                )
            )
        for ratio in cleaned_ratios:
            sq = quote_shot_specs(
                shot_specs,
                aspect_ratio=ratio,
                quality_tier=quality_tier,
                model_id=model_id,
                registry=sell_registry,
                version=effective_card_version,
            )
            per_ratio_credits[ratio] = int(sq.total_credits)

    total_credits = sum(per_ratio_credits.values())
    if dry_run:
        dry_results: list[DerivedAspectResult] = []
        for ratio in cleaned_ratios:
            width, height = resolve_output_dimensions(
                None, aspect_ratio=ratio, quality_tier=quality_tier
            )
            dry_results.append(
                DerivedAspectResult(
                    project_id=None,
                    parent_project_id=source.id,
                    aspect_ratio=ratio,
                    mode=mode,
                    crop_anchor=anchor,
                    status="dry_run",
                    credits_charged=0,
                    estimated_credits=per_ratio_credits[ratio],
                    outbox_ids=(),
                    sell_price_card_version=effective_card_version,
                    width=width,
                    height=height,
                )
            )
        return dry_results

    await PointsLedgerRepository(session, tenant_id=tenant_id).lock_tenant_account()
    quota_svc = TenantQuotaService(session, tenant_id=tenant_id)
    await quota_svc.enforce_concurrent_projects(additional=len(cleaned_ratios), channel=channel)
    await quota_svc.enforce_credit_quotas(
        required_credits=total_credits,
        is_batch=len(cleaned_ratios) > 1,
        channel=channel,
    )

    now = datetime.now(UTC)
    src_w, src_h = resolve_output_dimensions(source.brief, aspect_ratio=source_ratio)
    results: list[DerivedAspectResult] = []
    for ratio in cleaned_ratios:
        width, height = resolve_output_dimensions(
            None, aspect_ratio=ratio, quality_tier=quality_tier
        )
        reframe_fit_mode = (
            resolve_reframe_fit_mode(
                source_width=src_w,
                source_height=src_h,
                target_width=width,
                target_height=height,
            )
            if mode == "crop_reframe"
            else "pad"
        )
        child_brief = dict(source.brief)
        child_brief["aspect_ratio"] = ratio
        child_brief["source_aspect_ratio"] = source_ratio
        child_brief["width"] = width
        child_brief["height"] = height
        child_brief["fit_mode"] = reframe_fit_mode
        child_brief["crop_anchor"] = anchor
        child_brief["parent_project_id"] = str(source.id)

        if mode == "crop_reframe":
            res_id = uuid4()
            child_brief["aspect_reframe_async"] = True
            child_brief["aspect_reframe_reservation_id"] = str(res_id)
            child = VideoProject.create(
                scene=source.scene,
                title=f"{source.title} ({ratio})",
                brief=child_brief,
                now=now,
                product_id=source.product_id,
                fact_snapshot_id=source.fact_snapshot_id,
                fact_binding_mode=source.fact_binding_mode,
                selected_fact_ids=source.selected_fact_ids,
                excluded_fact_ids=source.excluded_fact_ids,
                created_by_user_id=actor_user_id or source.created_by_user_id,
                source_storyboard_version_id=source.source_storyboard_version_id,
                source_script_version_id=source.source_script_version_id,
                target_duration_seconds=source.target_duration_seconds,
                context_pointers=dict(source.context_pointers or {}),
                sell_price_card_version=effective_card_version,
                parent_project_id=source.id,
                derivation_kind="aspect_ratio",
                derivation_mode=mode,
                crop_anchor=anchor,
            )
            child = _prepare_child_steps(child, now=now, assemble_running=True)
            await p_repo.add(child)

            await ledger.reserve_sell(
                reservation_id=res_id,
                idempotency_key=f"aspect-reframe:{child.id}:{ratio}",
                scope_type="video_project",
                operation="aspect_reframe",
                provider="local_ffmpeg",
                model="ffmpeg-crop-reframe-v1",
                units={"exports": 1},
                project_id=child.id,
                step_key=StepKey.ASSEMBLE_FINAL.value,
                aspect_ratio=ratio,
                lock_tenant=False,  # tenant lock already held above
                metadata={"parent_project_id": str(source.id), "crop_anchor": anchor},
            )
            ob = await outbox_repo.enqueue(
                child.id,
                step_key=StepKey.ASSEMBLE_FINAL.value,
                project_revision=child.revision,
                task_name=VIDEO_PROJECT_TASK_NAME,
                queue_name=QUEUE_VIDEO_INTERACTIVE,
                extra_payload={"aspect_reframe": True, "reservation_id": str(res_id)},
            )
            results.append(
                DerivedAspectResult(
                    project_id=child.id,
                    parent_project_id=source.id,
                    aspect_ratio=ratio,
                    mode=mode,
                    crop_anchor=anchor,
                    status=child.status.value,
                    credits_charged=0,
                    estimated_credits=per_ratio_credits[ratio],
                    outbox_ids=(ob.id,),
                    sell_price_card_version=effective_card_version,
                    width=width,
                    height=height,
                )
            )
        else:
            # Regenerate mode: clone shots with routed model, preserve B9 fields and appearance lock,
            # reuse TTS at 0 cr, enqueue shots.
            if (
                source.product_id is not None
                and source.fact_snapshot_id is not None
                and (
                    not child_brief.get("product_appearance_lock")
                    or not child_brief.get("product_images")
                )
            ):
                from app.adapters.db.repositories import ProductRepository
                from app.domain.video.subject_prompt import (
                    build_product_subject_spec,
                    resolve_locked_appearance_text,
                )

                prod_repo = ProductRepository(session, tenant_id=tenant_id)
                snap = await prod_repo.get_snapshot(source.fact_snapshot_id)
                if snap is not None:
                    all_snap_facts = {
                        f.id: f for f in await prod_repo.list_facts(snap.id)
                    }
                    sel_facts = [
                        all_snap_facts[fid]
                        for fid in source.selected_fact_ids
                        if fid in all_snap_facts
                    ]
                    excl_facts = {
                        fid: all_snap_facts[fid]
                        for fid in source.excluded_fact_ids
                        if fid in all_snap_facts
                    }
                    spec = build_product_subject_spec(
                        snapshot=snap,
                        selected_facts=sel_facts,
                        excluded_facts=excl_facts,
                        brief=child_brief,
                        is_bound=True,
                    )
                    if spec is not None:
                        child_brief.setdefault("product_name", spec.product_name)
                        if snap.images and not child_brief.get("product_images"):
                            child_brief["product_images"] = list(snap.images)
                        if not child_brief.get("product_appearance_lock"):
                            child_brief["product_appearance_lock"] = (
                                resolve_locked_appearance_text(spec, brief=child_brief)
                            )
            child_brief["multishot_assemble"] = True
            if not has_b9:
                child_brief.setdefault(
                    "voice_id",
                    source.brief.get("voice_id")
                    or settings.tencent_mps_voice_id
                    or "voice-warm-zh-1",
                )
            child = VideoProject.create(
                scene=source.scene,
                title=f"{source.title} ({ratio})",
                brief=child_brief,
                now=now,
                product_id=source.product_id,
                fact_snapshot_id=source.fact_snapshot_id,
                fact_binding_mode=source.fact_binding_mode,
                selected_fact_ids=source.selected_fact_ids,
                excluded_fact_ids=source.excluded_fact_ids,
                created_by_user_id=actor_user_id or source.created_by_user_id,
                source_storyboard_version_id=source.source_storyboard_version_id,
                source_script_version_id=source.source_script_version_id,
                target_duration_seconds=source.target_duration_seconds,
                context_pointers=dict(source.context_pointers or {}),
                sell_price_card_version=effective_card_version,
                parent_project_id=source.id,
                derivation_kind="aspect_ratio",
                derivation_mode=mode,
                crop_anchor=anchor,
            )
            child = _prepare_child_steps(child, now=now, assemble_running=False)
            await p_repo.add(child)

            model_id = video_route(source.scene).primary
            provider_res = _provider_resolution_for_tier(model_id, quality_tier)
            enqueued_ids: list[UUID] = []
            for s in sorted(shots, key=lambda item: item.position):
                src_ver = (
                    source_versions.get(s.current_version_id)
                    if s.current_version_id is not None
                    else None
                )
                reused_tts_path = (
                    src_ver.tts_storage_path
                    if src_ver is not None and src_ver.tts_storage_path
                    else s.tts_storage_path
                )
                reused_tts_sha = src_ver.tts_sha256 if src_ver is not None else None
                reused_tts_dur = src_ver.tts_duration_seconds if src_ver is not None else None

                new_shot_id = uuid4()
                new_ver_id = uuid4()
                digest_payload: dict[str, Any] = {
                    "prompt": s.visual_prompt,
                    "voiceover_text": s.voiceover_text,
                    "caption_text": s.caption_text,
                    "duration_seconds": s.duration_seconds,
                    "transition_type": s.transition_type.value,
                    "transition_duration_seconds": s.transition_duration_seconds,
                    "model": model_id,
                    "resolution": provider_res,
                    "aspect_ratio": ratio,
                }
                if (
                    s.shot_kind is not ShotKind.STANDARD_GEN
                    or s.avatar_asset_id is not None
                    or s.voice_asset_id is not None
                    or s.locale != "zh-CN"
                    or s.target_region is not None
                    or s.lip_sync_enabled
                ):
                    digest_payload.update(
                        {
                            "shot_kind": s.shot_kind.value,
                            "avatar_asset_id": str(s.avatar_asset_id) if s.avatar_asset_id else None,
                            "avatar_owner_scope": s.avatar_owner_scope,
                            "voice_asset_id": str(s.voice_asset_id) if s.voice_asset_id else None,
                            "voice_owner_scope": s.voice_owner_scope,
                            "locale": s.locale,
                            "target_region": s.target_region,
                            "lip_sync_enabled": bool(s.lip_sync_enabled),
                        }
                    )
                digest = canonical_digest(digest_payload)
                new_shot = VideoShot(
                    id=new_shot_id,
                    project_id=child.id,
                    position=s.position,
                    visual_prompt=s.visual_prompt,
                    voiceover_text=s.voiceover_text,
                    caption_text=s.caption_text,
                    duration_seconds=s.duration_seconds,
                    transition_type=s.transition_type or TransitionType.NONE,
                    transition_duration_seconds=s.transition_duration_seconds,
                    bound_fact_ids=s.bound_fact_ids,
                    status=ShotStatus.PENDING,
                    current_version_id=None,
                    current_version_number=1,
                    invalidated_downstream=False,
                    created_at=now,
                    updated_at=now,
                    clip_storage_path=None,
                    tts_storage_path=reused_tts_path,  # Reused at 0 credits
                    shot_kind=s.shot_kind,
                    avatar_asset_id=s.avatar_asset_id,
                    avatar_owner_scope=s.avatar_owner_scope,
                    voice_asset_id=s.voice_asset_id,
                    voice_owner_scope=s.voice_owner_scope,
                    locale=s.locale,
                    target_region=s.target_region,
                    lip_sync_enabled=bool(s.lip_sync_enabled),
                )
                await s_repo.add_shot(new_shot)
                new_ver = VideoShotVersion(
                    id=new_ver_id,
                    shot_id=new_shot_id,
                    project_id=child.id,
                    version_number=1,
                    status=ShotStatus.PENDING,
                    prompt_snapshot=s.visual_prompt,
                    voiceover_snapshot=s.voiceover_text,
                    caption_snapshot=s.caption_text,
                    duration_seconds=s.duration_seconds,
                    requested_provider_duration_seconds=None,
                    bound_fact_ids_snapshot=s.bound_fact_ids,
                    model=model_id,
                    resolution=provider_res,
                    aspect_ratio=ratio,
                    seed=None,
                    consistency_mode="text_only",
                    degraded_fields=(),
                    input_digest=digest,
                    idempotency_key=f"regen:{child.id}:{s.position}:v1",
                    keyframe_storage_path=None,
                    keyframe_sha256=None,
                    clip_storage_path=None,
                    clip_sha256=None,
                    clip_duration_seconds=None,
                    tts_storage_path=reused_tts_path,  # Reused TTS at 0 credits
                    tts_sha256=reused_tts_sha,
                    tts_duration_seconds=reused_tts_dur,
                    credits_reserved=0,
                    credits_settled=0,
                    credits_released=0,
                    error_code=None,
                    error_detail=None,
                    regenerate_reason="aspect_ratio_derivation",
                    created_at=now,
                    updated_at=now,
                    crop_anchor=anchor,
                    shot_kind=s.shot_kind,
                    avatar_asset_id=s.avatar_asset_id,
                    avatar_owner_scope=s.avatar_owner_scope,
                    voice_asset_id=s.voice_asset_id,
                    voice_owner_scope=s.voice_owner_scope,
                    locale=s.locale,
                    target_region=s.target_region,
                    lip_sync_enabled=bool(s.lip_sync_enabled),
                )
                await s_repo.create_shot_version(new_ver)
                await s_repo.update_shot(
                    child.id, new_shot_id, values={"current_version_id": new_ver_id}
                )
                ob = await outbox_repo.enqueue_shot(
                    child.id,
                    shot_id=new_shot_id,
                    shot_version_id=new_ver_id,
                    step_key=StepKey.SEEDANCE_CLIPS.value,
                    project_revision=child.revision,
                    task_name=VIDEO_PROJECT_TASK_NAME,
                    queue_name=QUEUE_VIDEO_INTERACTIVE,
                    extra_payload={"derivation_mode": "regenerate"},
                )
                enqueued_ids.append(ob.id)

            results.append(
                DerivedAspectResult(
                    project_id=child.id,
                    parent_project_id=source.id,
                    aspect_ratio=ratio,
                    mode=mode,
                    crop_anchor=anchor,
                    status=child.status.value,
                    credits_charged=0,
                    estimated_credits=per_ratio_credits[ratio],
                    outbox_ids=tuple(enqueued_ids),
                    sell_price_card_version=effective_card_version,
                    width=width,
                    height=height,
                )
            )
    return results


async def execute_aspect_reframe_project(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    tenant_id: UUID,
    child_project_id: UUID,
    output_root: Path | None = None,
    assembler: MediaAssembler | None = None,
    quality_probe: MediaQualityProbe | None = None,
    object_store: ObjectStore | None = None,
    lease_ttl_seconds: int = 900,
) -> VideoProject | None:
    """Execute async `crop_reframe` derivation outside any tenant ledger row lock (Items #10, #11)."""
    lease_token = uuid4()
    root = (output_root or Path(settings.video_project_output_dir)).resolve()

    async with session_factory() as session, session.begin():
        p_repo = VideoProjectRepository(session, tenant_id=tenant_id)
        child, acquired = await p_repo.acquire_execution_lease(
            child_project_id,
            lease_token=lease_token,
            ttl_seconds=max(30, int(lease_ttl_seconds)),
        )
        if child is None or not acquired:
            return child
        if child.status is not VideoProjectStatus.RUNNING or child.parent_project_id is None:
            await p_repo.release_execution_lease(child_project_id, lease_token=lease_token)
            return child
        source = await p_repo.get(child.parent_project_id)
        if source is None:
            await p_repo.release_execution_lease(child_project_id, lease_token=lease_token)
            return child
        shots = await VideoShotRepository(session, tenant_id=tenant_id).list_shots(source.id)

    raw_res_id = child.brief.get("aspect_reframe_reservation_id")
    res_id = UUID(str(raw_res_id)) if raw_res_id else None
    source_ratio = _extract_source_aspect_ratio(source)
    src_w, src_h = resolve_output_dimensions(source.brief, aspect_ratio=source_ratio)
    ratio = str(child.brief.get("aspect_ratio") or "9:16")
    anchor = str(child.crop_anchor or child.brief.get("crop_anchor") or "center")
    width = int(child.brief.get("width") or 720)
    height = int(child.brief.get("height") or 1280)
    fps = int(child.brief.get("fps") or 30)
    reframe_fit_mode = resolve_reframe_fit_mode(
        source_width=src_w,
        source_height=src_h,
        target_width=width,
        target_height=height,
    )

    settled = False
    child_card_version = child.sell_price_card_version or DEFAULT_B8_SELL_PRICE_CARD_VERSION
    try:
        try:
            disclosure_policy = _resolve_reframe_ai_disclosure_policy(child, shots)
            if disclosure_policy is not None:
                validate_enabled_target_region(disclosure_policy.target_region, required=True)
            ai_meta: dict[str, str] | None = (
                disclosure_policy.to_mp4_metadata() if disclosure_policy is not None else None
            )
            ai_badge: str | None = (
                disclosure_policy.badge_text
                if disclosure_policy is not None and disclosure_policy.visible_badge_applied
                else None
            )
            ai_disclosure_payload: dict[str, Any] | None = (
                disclosure_policy.to_dict() if disclosure_policy is not None else None
            )
            raw_clips, clip_durs, transitions, timed_vo, legacy_vo, cues = (
                _resolve_raw_clips_and_captions(source, shots, root)
            )
            # Item #10: canonical tenant-prefixed storage path accepted by validate_project_storage_path.
            child_dir = (root / tenant_project_relative_prefix(tenant_id, child.id)).resolve()
            child_dir.mkdir(parents=True, exist_ok=True)
            subtitle_path: Path | None = None
            if cues:
                subtitle_path = child_dir / "captions.srt"
                srt_lines = [
                    f"{idx}\n{_srt_timestamp(start)} --> {_srt_timestamp(end)}\n{text}\n"
                    for idx, (start, end, text) in enumerate(cues, start=1)
                ]
                subtitle_path.write_text("\n".join(srt_lines), encoding="utf-8")
            output_path = child_dir / "final.mp4"
            media_assembler = assembler or FfmpegMediaAssembler()
            assembled = await media_assembler.compose(
                MediaAssemblyRequest(
                    clips=raw_clips,
                    output_path=output_path,
                    width=width,
                    height=height,
                    fps=fps,
                    clip_durations=clip_durs,
                    transitions=transitions,
                    shot_audio_tracks=timed_vo,
                    voiceover_path=legacy_vo,
                    subtitles_path=subtitle_path,
                    fit_mode=reframe_fit_mode,
                    crop_anchor=anchor,  # type: ignore[arg-type]
                    ai_disclosure_metadata=ai_meta,
                    ai_disclosure_badge_text=ai_badge,
                )
            )
        except (
            AspectDerivationError,
            MediaAssemblyError,
            TargetRegionRequiredError,
            TargetRegionInvalidError,
            TargetRegionNotEnabledError,
            AiDisclosureError,
        ) as exc:
            err_code = getattr(exc, "code", "MEDIA_ASSEMBLY_ERROR")
            logging.getLogger(__name__).warning(
                "aspect reframe derivation failed",
                extra={
                    "event": "aspect_reframe_failed",
                    "project_id": str(child.id),
                    "error_code": str(err_code)[:64],
                    "raw_error": redact_text(str(exc))[:1000],
                },
            )
            async with session_factory() as rw, rw.begin():
                if res_id is not None:
                    await PointsLedgerService(
                        rw,
                        tenant_id=tenant_id,
                        sell_price_card_version=child_card_version,
                    ).release(
                        reservation_id=res_id,
                        outcome="failed",
                        reason_code=str(err_code)[:64],
                    )
                p_repo = VideoProjectRepository(rw, tenant_id=tenant_id)
                cur = await p_repo.get_for_update(child.id)
                if cur is not None and cur.status is VideoProjectStatus.RUNNING:
                    failed = cur.fail_current_step(
                        error_code=str(err_code)[:64],
                        error_message=seller_user_message(str(err_code)),
                    )
                    await p_repo.save(failed)
                    return failed
                return cur

        quality: dict[str, Any] = {"available": False}
        if quality_probe is not None:
            try:
                measured = await quality_probe.measure(assembled.path)
            except MediaQualityError as exc:
                quality = {"available": False, "error_code": exc.code}
            else:
                quality = {
                    "available": True,
                    "mean_volume_db": measured.mean_volume_db,
                    "max_volume_db": measured.max_volume_db,
                    "silence_seconds": measured.silence_seconds,
                    "black_seconds": measured.black_seconds,
                    "black_intervals": [list(pair) for pair in measured.black_intervals],
                    "has_audio": measured.has_audio,
                }

        final_rel = str(assembled.path.resolve().relative_to(root))
        sub_rel = (
            str(subtitle_path.resolve().relative_to(root))
            if subtitle_path is not None
            else None
        )
        if object_store is not None:
            await object_store.put_file(final_rel, assembled.path, content_type="video/mp4")

        step_data: dict[str, Any] = {
            "storage_path": final_rel,
            "sha256": assembled.sha256,
            "size_bytes": assembled.path.stat().st_size,
            "duration_seconds": assembled.duration_seconds,
            "width": assembled.width or width,
            "height": assembled.height or height,
            "aspect_ratio": ratio,
            "fit_mode": reframe_fit_mode,
            "crop_anchor": anchor,
            "has_audio": bool(assembled.has_audio),
            "has_subtitles": subtitle_path is not None,
            "subtitle_path": sub_rel,
            "subtitles_path": sub_rel,
            "subtitle_cue_count": len(cues),
            "quality": quality,
            "parent_project_id": str(source.id),
        }
        if ai_disclosure_payload is not None:
            step_data["ai_disclosure"] = ai_disclosure_payload
        assemble_step_output = {
            "step": StepKey.ASSEMBLE_FINAL.value,
            "data": step_data,
        }
        async with session_factory() as rw, rw.begin():
            if res_id is not None:
                await PointsLedgerService(
                    rw,
                    tenant_id=tenant_id,
                    sell_price_card_version=child_card_version,
                ).settle(
                    reservation_id=res_id,
                    actual_units={"exports": 1},
                    outcome="succeeded",
                )
            settled = True
            p_repo = VideoProjectRepository(rw, tenant_id=tenant_id)
            cur = await p_repo.get_for_update(child.id)
            if cur is None or cur.status is not VideoProjectStatus.RUNNING:
                return cur
            if ai_disclosure_payload is not None:
                await p_repo.update_brief_fields(
                    child.id, {"ai_disclosure": ai_disclosure_payload}
                )
                cur = await p_repo.get_for_update(child.id)
                if cur is None or cur.status is not VideoProjectStatus.RUNNING:
                    return cur
            completed_child = cur.complete_current_step(assemble_step_output)
            await p_repo.save(completed_child)
            while (
                completed_child.status is VideoProjectStatus.RUNNING
                and completed_child.current_step is not None
            ):
                completed_child = completed_child.skip_current_step("completed_by_assembly")
                await p_repo.save(completed_child)
            from app.adapters.media.ffmpeg_contact_sheet import FfmpegContactSheet
            from app.application.delivery_envelopes import (
                DeliveryEnvelopeNotReady,
                DeliveryEnvelopeService,
            )
            from app.application.video_project_reviews import (
                VideoProjectReviewNotFound,
                VideoProjectReviewService,
            )
            from app.domain.video.review import ReviewThresholds

            rev_svc = VideoProjectReviewService(
                rw,
                output_root=root,
                thresholds=ReviewThresholds(
                    max_duration_deviation_seconds=settings.review_max_duration_deviation_seconds,
                    warn_silence_ratio=settings.review_warn_silence_ratio,
                    max_silence_ratio=settings.review_max_silence_ratio,
                    max_peak_db=settings.review_max_peak_db,
                    max_black_seconds=settings.review_max_black_seconds,
                    min_subtitle_cues=settings.review_min_subtitle_cues,
                ),
                contact_sheet=FfmpegContactSheet(
                    timeout_seconds=settings.media_contact_sheet_timeout_seconds
                ),
                object_store=object_store,
            )
            try:
                await DeliveryEnvelopeService(
                    rw,
                    output_root=root,
                    review_service=rev_svc,
                    object_store=object_store,
                    tenant_id=tenant_id,
                ).mint_if_review_passed(child.id)
            except (DeliveryEnvelopeNotReady, VideoProjectReviewNotFound):
                pass
            return completed_child
    except Exception as exc:
        # Round 2 I-4: derivation makes zero external paid provider calls, so ANY unexpected
        # error (e.g. OSError / disk full in put_file) releases the hold, fails the child with
        # ASPECT_DERIVATION_FAILED, and re-raises for dead-letter visibility.
        if not settled:
            logging.getLogger(__name__).warning(
                "unexpected aspect derivation failure",
                extra={
                    "event": "aspect_derivation_unexpected_error",
                    "project_id": str(child.id),
                    "error_code": "ASPECT_DERIVATION_FAILED",
                    "raw_error": redact_text(str(exc))[:1000],
                },
            )
            async with session_factory() as rw, rw.begin():
                if res_id is not None:
                    await PointsLedgerService(
                        rw,
                        tenant_id=tenant_id,
                        sell_price_card_version=child_card_version,
                    ).release(
                        reservation_id=res_id,
                        outcome="failed",
                        reason_code="ASPECT_DERIVATION_FAILED",
                    )
                p_repo = VideoProjectRepository(rw, tenant_id=tenant_id)
                cur = await p_repo.get_for_update(child.id)
                if cur is not None and cur.status is VideoProjectStatus.RUNNING:
                    failed = cur.fail_current_step(
                        error_code="ASPECT_DERIVATION_FAILED",
                        error_message=seller_user_message("ASPECT_DERIVATION_FAILED"),
                    )
                    await p_repo.save(failed)
        raise
    finally:
        async with session_factory() as rw, rw.begin():
            await VideoProjectRepository(
                rw, tenant_id=tenant_id
            ).release_execution_lease(child_project_id, lease_token=lease_token)


def _project_has_b9_shots(source: VideoProject, shots: Sequence[VideoShot]) -> bool:
    """Return True when source project uses avatar, lip-sync, licensed voice, or multilingual dubbing."""
    brief = source.brief if isinstance(source.brief, dict) else {}
    if source.derivation_kind == "multilingual_dub" or brief.get("derivation_kind") == "multilingual_dub":
        return True
    for s in shots:
        if (
            s.shot_kind is not ShotKind.STANDARD_GEN
            or bool(s.lip_sync_enabled)
            or s.avatar_asset_id is not None
            or s.voice_asset_id is not None
            or (bool(s.locale) and s.locale != "zh-CN")
        ):
            return True
    return False


def _resolve_reframe_ai_disclosure_policy(
    child: VideoProject,
    source_shots: Sequence[VideoShot],
) -> AiDisclosurePolicy | None:
    """Resolve strictest AI disclosure policy for crop_reframe from source shots and child brief."""
    shot_policy = resolve_project_ai_disclosure_policy(project=child, shots=source_shots)
    brief = child.brief if isinstance(child.brief, dict) else {}
    existing = (
        brief.get("ai_disclosure")
        if isinstance(brief.get("ai_disclosure"), dict)
        else None
    )
    if shot_policy is not None:
        if (
            existing is not None
            and str(existing.get("target_region") or "").strip().upper() == "CN"
            and shot_policy.target_region != "CN"
        ):
            return resolve_ai_disclosure_policy(
                target_region="CN",
                locale=shot_policy.locale,
                visible_badge=None,
                acknowledge_disclosure_responsibility=False,
            )
        return shot_policy
    if existing is not None:
        raw_region = str(existing.get("target_region") or brief.get("target_region") or "").strip()
        eff_region = validate_target_region(raw_region or None, required=True)
        assert eff_region is not None
        eff_locale = str(existing.get("locale") or brief.get("language") or "zh-CN")
        opted_out = (
            existing.get("user_opted_out_visible_badge") is True
            and existing.get("visible_badge_applied") is False
            and eff_region != "CN"
        )
        return resolve_ai_disclosure_policy(
            target_region=eff_region,
            locale=eff_locale,
            visible_badge=(False if opted_out else None),
            acknowledge_disclosure_responsibility=opted_out,
        )
    return None


async def list_derived_projects(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    source_project_id: UUID,
) -> list[dict[str, Any]]:
    rows = (
        await session.scalars(
            select(VideoProjectRecord)
            .where(
                VideoProjectRecord.tenant_id == tenant_id,
                VideoProjectRecord.parent_project_id == source_project_id,
                VideoProjectRecord.archived_at.is_(None),
            )
            .order_by(VideoProjectRecord.created_at.asc())
        )
    ).all()
    out: list[dict[str, Any]] = []
    for row in rows:
        brief = row.brief if isinstance(row.brief, dict) else {}
        storage_path: str | None = None
        for step in reversed(row.steps or []):
            if (
                isinstance(step, dict)
                and step.get("key") == StepKey.ASSEMBLE_FINAL.value
                and isinstance(step.get("output"), dict)
                and isinstance(step["output"].get("data"), dict)
                and isinstance(step["output"]["data"].get("storage_path"), str)
            ):
                storage_path = step["output"]["data"]["storage_path"]
                break
        out.append(
            {
                "project_id": str(row.id),
                "parent_project_id": str(row.parent_project_id),
                "title": row.title,
                "status": row.status,
                "aspect_ratio": brief.get("aspect_ratio"),
                "width": brief.get("width"),
                "height": brief.get("height"),
                "derivation_kind": row.derivation_kind,
                "derivation_mode": row.derivation_mode,
                "crop_anchor": row.crop_anchor,
                "sell_price_card_version": row.sell_price_card_version,
                "storage_path": storage_path,
                "created_at": row.created_at.isoformat(),
            }
        )
    return out
