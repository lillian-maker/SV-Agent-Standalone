"""Per-shot media execution (keyframe → video → TTS) and multi-shot FFmpeg assembly (B2)."""

from __future__ import annotations

import hashlib
import logging
import shutil
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, cast
from uuid import UUID, uuid4

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.adapters.db.points_ledger_repository import PointsLedgerRepository
from app.adapters.db.video_project_outbox_repository import VideoProjectOutboxRepository
from app.adapters.db.video_project_repository import VideoProjectRepository
from app.adapters.db.video_shot_repository import VideoShotRepository
from app.adapters.storage.tenant_paths import tenant_project_relative_prefix
from app.application.outbox import VIDEO_PROJECT_TASK_NAME, close_open_shot_version_attempts
from app.application.paid_calls_guard import ensure_paid_calls_enabled
from app.application.video_poll_service import (
    VideoPollFailed,
    VideoPollService,
    VideoPollTimeout,
)
from app.application.video_project_executor import (
    StepBlocked,
    StepExecutionFailed,
    _short_idempotency_key,
    _srt_timestamp,
    _video_defaults,
)
from app.application.video_stream_events import DbCancellationCheck, DbStreamEventWriter
from app.domain.common.canonical import canonical_digest
from app.domain.sage_contracts.error_codes import (
    GENERIC_ASSEMBLY_USER_MESSAGE,
    GENERIC_SHOT_USER_MESSAGE,
    seller_user_message,
)
from app.domain.video.budget import BudgetLimits
from app.domain.video.consistency import (
    ShotExecutionClass,
    parse_shot_execution_class,
    resolve_provider_duration,
    resolve_shot_video_request,
)
from app.domain.video.contracts import VideoTaskState, video_model, video_route
from app.domain.video.fact_gate import (
    FactSnapshotBundle,
    build_shot_upstream_claims_from_snapshot_shot,
    validate_subtitle_cues,
    validate_voiceover_for_tts,
)
from app.domain.video.projects import FactBindingMode, VideoProject
from app.domain.video.prompt_compiler import PromptCompileInput, compile_video_prompt
from app.domain.video.scenes import DEFAULT_TTS_MODEL, DEFAULT_TTS_PROVIDER, StepKey
from app.domain.video.shots import (
    ShotsIncompleteError,
    ShotStatus,
    TransitionType,
    VideoShot,
    VideoShotVersion,
    compute_multishot_timeline,
)
from app.domain.video.stream_events import (
    EVENT_ASSEMBLY_FAILED,
    EVENT_ASSEMBLY_STARTED,
    EVENT_ASSEMBLY_SUCCEEDED,
    EVENT_PROJECT_CANCELLED,
    EVENT_SHOT_CANCELLED,
    EVENT_SHOT_FAILED,
    EVENT_SHOT_PROGRESS,
    EVENT_SHOT_RECONCILE_REQUIRED,
    EVENT_SHOT_SUCCEEDED,
    build_assembly_failed_payload,
    build_assembly_started_payload,
    build_assembly_succeeded_payload,
    build_project_cancelled_payload,
    build_shot_cancelled_payload,
    build_shot_failed_payload,
    build_shot_progress_payload,
    build_shot_reconcile_required_payload,
    build_shot_succeeded_payload,
)
from app.domain.video.subject_prompt import (
    ProductSubjectSpec,
    build_product_subject_spec,
    compose_bound_video_prompt,
    resolve_locked_appearance_text,
)
from app.observability.logging import redact_text
from app.ports.avatar_provider import (
    AvatarGenerationRequest,
    AvatarProvider,
    AvatarProviderError,
    LipSyncRequest,
)
from app.ports.image_provider import ImageTaskProvider
from app.ports.media_assembly import (
    MediaAssembler,
    MediaAssemblyError,
    MediaAssemblyRequest,
    TimedAudioTrack,
    TransitionSpec,
)
from app.ports.media_intake import (
    DownloadedMedia,
    MediaIntake,
    MediaIntakeError,
    MediaProbe,
    MediaProbeError,
)
from app.ports.media_quality import MediaQualityError, MediaQualityProbe
from app.ports.object_store import ObjectStore
from app.ports.pricing_and_credentials import CredentialResolverPort, PricingQuotePort
from app.ports.tts_provider import TtsProvider, TtsProviderError, TtsRequest
from app.ports.video_execution_hooks import CancellationCheck, StreamEventWriter
from app.ports.video_project_journal import JournalSubmitBlocked, VideoProjectStepJournal
from app.ports.video_provider import (
    VideoGenerationRequest,
    VideoProvider,
    VideoProviderError,
)


def _resolve_shot_effective_locale(
    version_locale: str | None,
    brief: dict[str, Any] | None,
) -> str:
    """Fall back to project source_locale/language when a shot version has no locale set."""
    from app.domain.video.locales import normalize_locale_bcp47

    if isinstance(version_locale, str) and version_locale.strip():
        return normalize_locale_bcp47(version_locale)
    if isinstance(brief, dict):
        raw_proj = brief.get("source_locale") or brief.get("language")
        if isinstance(raw_proj, str) and raw_proj.strip():
            return normalize_locale_bcp47(raw_proj)
    return "zh-CN"


class VideoShotExecutor:
    """Executes individual shot versions and assembles verified multi-shot outputs."""

    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        video_provider: VideoProvider,
        image_task_provider: ImageTaskProvider | None = None,
        image_model: str = "OG:image2_high",
        tts_provider: TtsProvider | None = None,
        tts_model: str = DEFAULT_TTS_MODEL,
        default_voice_id: str = "",
        english_tts_provider: TtsProvider | None = None,
        default_english_voice_id: str = "501009",
        intake: MediaIntake,
        probe: MediaProbe,
        assembler: MediaAssembler,
        journal: VideoProjectStepJournal,
        output_root: Path,
        quality_probe: MediaQualityProbe | None = None,
        budget_limits: BudgetLimits | None = None,
        object_store: ObjectStore | None = None,
        poll_interval_seconds: float = 5.0,
        max_polls: int = 120,
        max_polls_per_invocation: int = 1,
        requeue_on_poll_pending: bool = True,
        lease_ttl_seconds: int = 900,
        tenant_id: UUID | None = None,
        cancellation_check: CancellationCheck | None = None,
        stream_event_writer: StreamEventWriter | None = None,
        pricing_quote_port: PricingQuotePort | None = None,
        credential_resolver_port: CredentialResolverPort | None = None,
        fact_loader: Callable[[VideoProject], Awaitable[FactSnapshotBundle | None]] | None = None,
        avatar_provider: AvatarProvider | None = None,
        dubbing_tts_provider: TtsProvider | None = None,
        outbox_dispatcher: Callable[..., None] | None = None,
        endcard_renderer: Any | None = None,
    ) -> None:
        self.session_factory = session_factory
        self.video_provider = video_provider
        self.image_task_provider = image_task_provider
        self.image_model = image_model
        self.tts_provider = tts_provider
        self.english_tts_provider = english_tts_provider
        self.default_english_voice_id = default_english_voice_id
        self.avatar_provider = avatar_provider
        self.dubbing_tts_provider = dubbing_tts_provider
        self.outbox_dispatcher = outbox_dispatcher
        self.endcard_renderer = endcard_renderer
        self.tts_model = tts_model
        self.default_voice_id = default_voice_id
        self.intake = intake
        self.probe = probe
        self.assembler = assembler
        self.journal = journal
        self.output_root = output_root.resolve()
        self.quality_probe = quality_probe
        self.budget_limits = budget_limits or BudgetLimits()
        self.object_store = object_store
        self.poll_interval_seconds = poll_interval_seconds
        self.max_polls = max_polls
        self.max_polls_per_invocation = max(1, max_polls_per_invocation)
        self.requeue_on_poll_pending = requeue_on_poll_pending
        self.lease_ttl_seconds = max(30, int(lease_ttl_seconds))
        self.tenant_id = tenant_id
        self.cancellation_check = cancellation_check or DbCancellationCheck(
            session_factory, tenant_id=tenant_id
        )
        self.stream_event_writer = stream_event_writer or DbStreamEventWriter(
            session_factory, tenant_id=tenant_id
        )
        self.pricing_quote_port = pricing_quote_port
        self.credential_resolver_port = credential_resolver_port
        self.fact_loader = fact_loader

    def _project_root(self, project_id: UUID, tenant_id: UUID | None = None) -> Path:
        eff_tenant = tenant_id or self.tenant_id
        if eff_tenant is not None:
            return self.output_root / tenant_project_relative_prefix(eff_tenant, project_id)
        return self.output_root / str(project_id)

    async def _ledger_credit_totals(
        self,
        project_id: UUID,
        shot_version_id: UUID,
        *,
        tenant_id: UUID | None = None,
    ) -> tuple[int, int, int]:
        async with self.session_factory() as session:
            return await PointsLedgerRepository(
                session, tenant_id=tenant_id or self.tenant_id
            ).get_shot_version_credit_totals(project_id, shot_version_id)

    async def execute_shot_version(
        self,
        project_id: UUID,
        shot_version_id: UUID,
        *,
        tenant_id: UUID | None = None,
    ) -> VideoShotVersion:
        lease_token = uuid4()
        async with self.session_factory() as session, session.begin():
            project = await VideoProjectRepository(
                session, tenant_id=tenant_id or self.tenant_id
            ).get(project_id)
            shots_repo = VideoShotRepository(session, tenant_id=tenant_id or self.tenant_id)
            version = await shots_repo.get_shot_version(shot_version_id)
            if project is None or version is None or version.project_id != project_id:
                raise LookupError(f"Shot version {shot_version_id} not found.")
            shot = await shots_repo.get_shot(project_id, version.shot_id, include_archived=True)
            if shot is None:
                raise LookupError(f"Shot {version.shot_id} not found.")
            if version.status in (ShotStatus.SUCCEEDED, ShotStatus.FAILED, ShotStatus.CANCELLED):
                return version
            leased, acquired = await shots_repo.acquire_shot_version_lease(
                project_id,
                shot_version_id,
                lease_token=lease_token,
                ttl_seconds=self.lease_ttl_seconds,
            )
            if not acquired or leased is None:
                return leased or version
            version = leased

        target_duration = int(project.target_duration_seconds or project.brief.get("duration_seconds") or 15)
        limits = (
            BudgetLimits.for_multi_shot(
                target_duration_seconds=target_duration,
                base=self.budget_limits,
            )
            if target_duration in (15, 30)
            else self.budget_limits
        )
        shot_dir = (
            self._project_root(project_id, tenant_id)
            / "shots"
            / str(version.shot_id)
            / f"v{version.version_number}"
        )
        shot_dir.mkdir(parents=True, exist_ok=True)
        total_settled = version.credits_settled
        total_released = version.credits_released

        clip_storage_path = version.clip_storage_path
        clip_sha256 = version.clip_sha256
        clip_duration = version.clip_duration_seconds
        provider_duration = version.requested_provider_duration_seconds
        tts_storage_path = version.tts_storage_path
        tts_sha256 = version.tts_sha256
        tts_duration = version.tts_duration_seconds
        active_tts_shared_id: UUID | None = None
        eff_tid = tenant_id or self.tenant_id

        try:
            try:
                # Item #8: check batch pause/cancel status BEFORE acquiring shot slot or reserving.
                if project.batch_id is not None and eff_tid is not None:
                    batch_status = await self._get_batch_status(project.batch_id, tenant_id=eff_tid)
                    if batch_status == "paused_insufficient_credits":
                        return await self._revert_version_to_pending(
                            project_id,
                            version,
                            tenant_id=eff_tid,
                        )
                    if batch_status in ("cancelling", "cancelled"):
                        return await self._mark_version_cancelled(
                            project_id,
                            version,
                            tenant_id=eff_tid,
                        )

                # Transition pending → generating only if not cancelled before first paid submit.
                if (
                    version.status is ShotStatus.PENDING
                    and await self.cancellation_check.is_cancelled(
                        project_id, shot_id=version.shot_id
                    )
                ):
                    return await self._mark_version_cancelled(
                        project_id,
                        version,
                        tenant_id=tenant_id,
                    )

                model_id = version.model or video_route(project.scene).primary
                _default_dur, default_res, default_ar = _video_defaults(project, model_id)
                resolution = version.resolution or default_res
                aspect_ratio = version.aspect_ratio or default_ar

                # If a reused paid clip path was inherited on retry but its file is missing,
                # drop it so Stage 1 regenerates cleanly instead of failing assembly.
                if clip_storage_path is not None:
                    clip_candidate = (self.output_root / clip_storage_path).resolve()
                    if not clip_candidate.is_file():
                        if self.object_store is not None:
                            materialized = await self.object_store.materialize(clip_storage_path)
                            if materialized is None or not Path(materialized).is_file():
                                clip_storage_path = None
                                clip_sha256 = None
                                clip_duration = None
                                provider_duration = None
                        else:
                            clip_storage_path = None
                            clip_sha256 = None
                            clip_duration = None
                            provider_duration = None

                # F-ACC-R1-003: Run all zero-cost preflight checks (fact gate, TTS provider/voice,
                # avatar/voice licensing) BEFORE acquiring slots or reserving any paid credits.
                await self._run_zero_cost_preflight(
                    project=project,
                    shot=shot,
                    version=version,
                    needs_video=clip_storage_path is None,
                    needs_tts=(
                        bool(version.voiceover_snapshot.strip()) and tts_storage_path is None
                    ),
                    tenant_id=eff_tid,
                )

                # Item #4: resolve shared video_clip BEFORE transitioning pending -> generating
                # so waiting consumer shots stay PENDING and consume 0 concurrent shot slots.
                if clip_storage_path is None and version.shared_artifact_id is not None:
                    from app.application.video_batches import acquire_or_reuse_shared_artifact

                    assert eff_tid is not None
                    async with self.session_factory() as s_sa, s_sa.begin():
                        shared_decision = await acquire_or_reuse_shared_artifact(
                            s_sa,
                            tenant_id=eff_tid,
                            shared_artifact_id=version.shared_artifact_id,
                            project_id=project_id,
                            shot_id=version.shot_id,
                            shot_version_id=version.id,
                        )
                    if shared_decision.reused and shared_decision.storage_path:
                        clip_storage_path = shared_decision.storage_path
                        clip_sha256 = shared_decision.sha256
                        clip_duration = shared_decision.duration_seconds
                        provider_duration = int(version.duration_seconds)
                    elif shared_decision.owner_timed_out:
                        raise StepExecutionFailed(
                            "SHARED_ARTIFACT_OWNER_TIMEOUT",
                            "Shared video artifact owner timed out awaiting reconciliation.",
                        )
                    elif shared_decision.wait_for_owner:
                        return await self._revert_version_to_pending(
                            project_id,
                            version,
                            tenant_id=eff_tid,
                        )

                needs_media_slot = clip_storage_path is None or (
                    bool(version.voiceover_snapshot.strip())
                    and self.tts_provider is not None
                    and tts_storage_path is None
                )
                # Item #2: atomically enforce tenant max_concurrent_shots under lock before
                # entering GENERATING; defer in PENDING on limit instead of failing.
                if version.status is ShotStatus.PENDING and needs_media_slot:
                    from app.application.fair_scheduler import queue_for_project
                    from app.application.tenant_quotas import TenantQuotaService
                    from app.ports.tenant_quota import QuotaExceededError

                    deferred_by_shot_cap = False
                    already_terminal: VideoShotVersion | None = None
                    async with self.session_factory() as session, session.begin():
                        if eff_tid is not None:
                            await PointsLedgerRepository(
                                session, tenant_id=eff_tid
                            ).lock_tenant_account()
                            if project.batch_id is not None:
                                b_status = await self._get_batch_status_in_session(
                                    session, project.batch_id, tenant_id=eff_tid
                                )
                                if b_status == "paused_insufficient_credits":
                                    return await self._revert_version_to_pending_in_session(
                                        session, project_id, version, tenant_id=eff_tid
                                    )
                            try:
                                await TenantQuotaService(
                                    session, tenant_id=eff_tid
                                ).enforce_concurrent_shots(
                                    exclude_shot_version_id=version.id,
                                    channel="studio",
                                )
                            except QuotaExceededError:
                                deferred_by_shot_cap = True
                                q_name = queue_for_project(is_batch=project.batch_id is not None)
                                extra = (
                                    {"batch_id": str(project.batch_id)}
                                    if project.batch_id is not None
                                    else None
                                )
                                await VideoProjectOutboxRepository(
                                    session, tenant_id=eff_tid
                                ).enqueue_shot(
                                    project_id,
                                    shot_id=version.shot_id,
                                    shot_version_id=version.id,
                                    step_key=StepKey.SEEDANCE_CLIPS.value,
                                    project_revision=project.revision,
                                    task_name=VIDEO_PROJECT_TASK_NAME,
                                    delay_seconds=max(1.0, self.poll_interval_seconds),
                                    queue_name=q_name,
                                    extra_payload=extra,
                                )
                        if not deferred_by_shot_cap:
                            # Fixed lock order: video_project_shots -> video_project_shot_versions
                            # (do not lock video_projects here to avoid W5-FIX3 FK FOR KEY SHARE conflicts).
                            s_repo = VideoShotRepository(session, tenant_id=eff_tid)
                            cur_shot = await s_repo.get_shot(
                                project_id,
                                version.shot_id,
                                for_update=True,
                                include_archived=True,
                            )
                            cur_ver = await s_repo.get_shot_version(version.id, for_update=True)
                            if cur_ver is None or cur_ver.status in (
                                ShotStatus.SUCCEEDED,
                                ShotStatus.FAILED,
                                ShotStatus.CANCELLED,
                            ):
                                already_terminal = cur_ver or version
                            else:
                                updated = await s_repo.update_shot_version(
                                    version.id, values={"status": ShotStatus.GENERATING.value}
                                )
                                if updated is not None:
                                    version = updated
                                if cur_shot is not None and (
                                    cur_shot.current_version_id is None
                                    or cur_shot.current_version_id == version.id
                                ):
                                    await s_repo.update_shot(
                                        project_id,
                                        version.shot_id,
                                        values={"status": ShotStatus.GENERATING.value},
                                    )
                    if already_terminal is not None:
                        return already_terminal
                    if deferred_by_shot_cap:
                        return version

                # Stage 1: Video generation (check cancel ONLY if no prior accepted/active task).
                if clip_storage_path is None:
                    # Item #8: re-check batch pause right before paid video reserve/submit.
                    if (
                        project.batch_id is not None
                        and eff_tid is not None
                        and await self._get_batch_status(project.batch_id, tenant_id=eff_tid)
                        == "paused_insufficient_credits"
                    ):
                        return await self._revert_version_to_pending(
                            project_id, version, tenant_id=eff_tid
                        )
                    reusable_clips = (
                        project.brief.get("reusable_source_clips")
                        if isinstance(project.brief, dict)
                        and project.brief.get("derivation_kind") == "multilingual_dub"
                        and project.brief.get("derivation_mode") == "dub_only"
                        else None
                    )
                    reused_entry = (
                        reusable_clips.get(str(shot.position))
                        if isinstance(reusable_clips, dict)
                        and version.shot_kind.value == "standard_gen"
                        else None
                    )
                    res: dict[str, Any] | None
                    if isinstance(reused_entry, dict) and reused_entry.get("clip_storage_path"):
                        reused_rel = str(reused_entry["clip_storage_path"])
                        reused_file = (self.output_root / reused_rel).resolve()
                        reused_sha = (
                            hashlib.sha256(reused_file.read_bytes()).hexdigest()
                            if reused_file.is_file()
                            else str(reused_entry.get("clip_sha256") or "")
                        )
                        res = {
                            "cancelled": False,
                            "storage_path": reused_rel,
                            "sha256": reused_sha,
                            "duration_seconds": float(
                                reused_entry.get("duration_seconds") or version.duration_seconds
                            ),
                            "provider_duration_seconds": int(version.duration_seconds),
                            "credits_settled": 0,
                            "reservation_id": None,
                        }
                    elif version.shot_kind.value in {"avatar_talking_head", "product_holding_live"}:
                        res = await self._execute_avatar_shot(
                            project=project,
                            shot=shot,
                            version=version,
                            resolution=resolution,
                            aspect_ratio=aspect_ratio,
                            limits=limits,
                            shot_dir=shot_dir,
                            tenant_id=tenant_id,
                        )
                    else:
                        # Reconcile/resume path is allowed even after cancel; reserve checks cancel first.
                        res = await self._execute_shot_video(
                            project=project,
                            shot=shot,
                            version=version,
                            model_id=model_id,
                            resolution=resolution,
                            aspect_ratio=aspect_ratio,
                            limits=limits,
                            shot_dir=shot_dir,
                            tenant_id=tenant_id,
                        )
                    if res is None:
                        # Deferred poll re-enqueued on outbox.
                        async with self.session_factory() as session:
                            refreshed = await VideoShotRepository(
                                session, tenant_id=tenant_id or self.tenant_id
                            ).get_shot_version(version.id)
                        return refreshed or version
                    if res["cancelled"]:
                        return await self._mark_version_cancelled(
                            project_id,
                            version,
                            tenant_id=tenant_id,
                        )
                    clip_storage_path = str(res["storage_path"])
                    clip_sha256 = str(res["sha256"])
                    clip_duration = float(res["duration_seconds"])
                    provider_duration = int(res["provider_duration_seconds"])
                    settled_clip_credits = int(res.get("credits_settled") or 0)
                    total_settled += settled_clip_credits
                    clip_consistency_updates: dict[str, Any] = {}
                    if res.get("consistency_mode"):
                        clip_consistency_updates["consistency_mode"] = str(
                            res["consistency_mode"]
                        )
                    if res.get("degraded_fields") is not None:
                        clip_consistency_updates["degraded_fields"] = list(
                            res["degraded_fields"]
                        )
                    # F-ACC-R1-003: persist paid video clip immediately so subsequent TTS/lip-sync
                    # failure or crash never loses the already-paid clip and retry can reuse it.
                    async with self.session_factory() as s_clip, s_clip.begin():
                        await VideoShotRepository(
                            s_clip, tenant_id=eff_tid
                        ).update_shot_version(
                            version.id,
                            values={
                                "model": model_id,
                                "resolution": resolution,
                                "aspect_ratio": aspect_ratio,
                                "requested_provider_duration_seconds": provider_duration,
                                "clip_storage_path": clip_storage_path,
                                "clip_sha256": clip_sha256,
                                "clip_duration_seconds": clip_duration,
                                "credits_settled": max(total_settled, version.credits_settled),
                                **clip_consistency_updates,
                            },
                        )
                    if version.shared_artifact_id is not None:
                        from app.application.video_batches import complete_shared_artifact

                        assert eff_tid is not None
                        async with self.session_factory() as s_sa, s_sa.begin():
                            await complete_shared_artifact(
                                s_sa,
                                tenant_id=eff_tid,
                                shared_artifact_id=version.shared_artifact_id,
                                storage_path=clip_storage_path,
                                sha256=clip_sha256,
                                duration_seconds=clip_duration,
                                credits_charged=settled_clip_credits,
                                reservation_id=res.get("reservation_id"),
                            )
                    await self.stream_event_writer.append(
                        project_id,
                        EVENT_SHOT_PROGRESS,
                        build_shot_progress_payload(
                            shot_id=version.shot_id,
                            version=version.version_number,
                            stage="video",
                            progress_percent=75,
                        ),
                    )

                # Stage 2: Per-shot TTS (uniform project voice_id and tts_speed; shared in batches).
                if (
                    version.voiceover_snapshot.strip()
                    and self.tts_provider is not None
                    and tts_storage_path is None
                ):
                    if await self.cancellation_check.is_cancelled(project_id, shot_id=version.shot_id):
                        # Clip already succeeded & settled; stop BEFORE paying for TTS.
                        return await self._mark_version_cancelled(
                            project_id,
                            version,
                            tenant_id=tenant_id,
                            clip_updates={
                                "clip_storage_path": clip_storage_path,
                                "clip_sha256": clip_sha256,
                                "clip_duration_seconds": clip_duration,
                                "requested_provider_duration_seconds": provider_duration,
                                "credits_settled": total_settled,
                            },
                        )
                    if project.batch_id is not None and eff_tid is not None:
                        if (
                            await self._get_batch_status(project.batch_id, tenant_id=eff_tid)
                            == "paused_insufficient_credits"
                        ):
                            return await self._revert_version_to_pending(
                                project_id,
                                version,
                                tenant_id=eff_tid,
                                extra_updates={
                                    "clip_storage_path": clip_storage_path,
                                    "clip_sha256": clip_sha256,
                                    "clip_duration_seconds": clip_duration,
                                    "requested_provider_duration_seconds": provider_duration,
                                    "credits_settled": total_settled,
                                },
                            )
                        from app.domain.video.avatar_rights import shot_requires_licensed_voice

                        requires_b9_voice = (
                            version.voice_asset_id is not None
                            or shot_requires_licensed_voice(
                                shot_kind=version.shot_kind.value,
                                lip_sync_enabled=version.lip_sync_enabled,
                                locale=_resolve_shot_effective_locale(
                                    version.locale, project.brief
                                ),
                                derivation_kind=project.derivation_kind,
                                brief=project.brief,
                            )
                        )
                        if not requires_b9_voice:
                            # Item #5: check shared TTS artifact before paying for TTS.
                            from app.application.video_batches import (
                                acquire_or_reuse_shared_artifact,
                                compute_shared_artifact_digest,
                                find_batch_shared_artifact,
                            )

                            tts_voice_id = str(
                                project.brief.get("voice_id") or self.default_voice_id
                            ).strip()
                            tts_speed = float(project.brief.get("tts_speed") or 1.0)
                            tts_lang = str(project.brief.get("language") or "zh-CN").strip()
                            tts_provider_label = getattr(
                                self.tts_provider, "provider_label", DEFAULT_TTS_PROVIDER
                            )
                            tts_digest = compute_shared_artifact_digest(
                                "tts",
                                {
                                    "voiceover_text": version.voiceover_snapshot,
                                    "voice_id": tts_voice_id,
                                    "tts_speed": f"{tts_speed:.2f}",
                                    "language": tts_lang,
                                    "tts_model": self.tts_model,
                                    "provider": tts_provider_label,
                                },
                            )
                            async with self.session_factory() as s_tts, s_tts.begin():
                                tts_shared = await find_batch_shared_artifact(
                                    s_tts,
                                    tenant_id=eff_tid,
                                    batch_id=project.batch_id,
                                    artifact_kind="tts",
                                    input_digest=tts_digest,
                                )
                                tts_decision = (
                                    await acquire_or_reuse_shared_artifact(
                                        s_tts,
                                        tenant_id=eff_tid,
                                        shared_artifact_id=tts_shared.id,
                                        project_id=project_id,
                                        shot_id=version.shot_id,
                                        shot_version_id=version.id,
                                    )
                                    if tts_shared is not None
                                    else None
                                )
                            if tts_decision is not None:
                                active_tts_shared_id = tts_decision.artifact_id
                                if tts_decision.reused and tts_decision.storage_path:
                                    tts_storage_path = tts_decision.storage_path
                                    tts_sha256 = tts_decision.sha256
                                    tts_duration = tts_decision.duration_seconds
                                elif tts_decision.owner_timed_out:
                                    raise StepExecutionFailed(
                                        "SHARED_ARTIFACT_OWNER_TIMEOUT",
                                        "Shared TTS artifact owner timed out awaiting reconciliation.",
                                    )
                                elif tts_decision.wait_for_owner:
                                    # Persist clip progress & revert to PENDING to free shot slot.
                                    return await self._revert_version_to_pending(
                                        project_id,
                                        version,
                                        tenant_id=eff_tid,
                                        extra_updates={
                                            "clip_storage_path": clip_storage_path,
                                            "clip_sha256": clip_sha256,
                                            "clip_duration_seconds": clip_duration,
                                            "requested_provider_duration_seconds": provider_duration,
                                            "credits_settled": total_settled,
                                        },
                                    )

                    if tts_storage_path is None:
                        tts_res = await self._execute_shot_tts(
                            project=project,
                            shot=shot,
                            version=version,
                            limits=limits,
                            shot_dir=shot_dir,
                            tenant_id=tenant_id,
                        )
                        tts_storage_path = str(tts_res["storage_path"])
                        tts_sha256 = str(tts_res["sha256"])
                        tts_duration = float(tts_res["duration_seconds"])
                        tts_credits_settled = int(tts_res.get("credits_settled") or 0)
                        total_settled += tts_credits_settled
                        if active_tts_shared_id is not None and eff_tid is not None:
                            from app.application.video_batches import complete_shared_artifact

                            async with self.session_factory() as s_tts, s_tts.begin():
                                await complete_shared_artifact(
                                    s_tts,
                                    tenant_id=eff_tid,
                                    shared_artifact_id=active_tts_shared_id,
                                    storage_path=tts_storage_path,
                                    sha256=tts_sha256,
                                    duration_seconds=tts_duration,
                                    credits_charged=tts_credits_settled,
                                    reservation_id=tts_res.get("reservation_id"),
                                )
                    await self.stream_event_writer.append(
                        project_id,
                        EVENT_SHOT_PROGRESS,
                        build_shot_progress_payload(
                            shot_id=version.shot_id,
                            version=version.version_number,
                            stage="tts",
                            progress_percent=95,
                        ),
                    )

                lip_sync_storage_path: str | None = version.lip_sync_storage_path
                lip_sync_sha256: str | None = version.lip_sync_sha256
                if (
                    version.lip_sync_enabled
                    and clip_storage_path is not None
                    and tts_storage_path is not None
                    and lip_sync_storage_path is None
                    and self.avatar_provider is not None
                ):
                    ls_res = await self._execute_shot_lip_sync(
                        project=project,
                        version=version,
                        clip_storage_path=clip_storage_path,
                        clip_sha256=clip_sha256 or "",
                        audio_storage_path=tts_storage_path,
                        audio_sha256=tts_sha256 or "",
                        limits=limits,
                        shot_dir=shot_dir,
                        tenant_id=tenant_id,
                    )
                    if ls_res.get("cancelled"):
                        return await self._mark_version_cancelled(
                            project_id,
                            version,
                            tenant_id=tenant_id,
                        )
                    lip_sync_storage_path = str(ls_res["storage_path"])
                    lip_sync_sha256 = str(ls_res["sha256"])
                    clip_storage_path = lip_sync_storage_path
                    clip_sha256 = lip_sync_sha256
                    total_settled += int(ls_res.get("credits_settled") or 0)

                _active_cr, settled_cr, released_cr = await self._ledger_credit_totals(
                    project_id, version.id, tenant_id=tenant_id
                )
                effective_settled = settled_cr if settled_cr > 0 else total_settled
                effective_released = released_cr if released_cr > 0 else total_released
                now = datetime.now(UTC)
                cancelled_before_finalize: VideoShotVersion | None = None
                updated_ver: VideoShotVersion | None = None
                finalize_values: dict[str, Any] = {
                    "model": model_id,
                    "resolution": resolution,
                    "aspect_ratio": aspect_ratio,
                    "requested_provider_duration_seconds": provider_duration,
                    "clip_storage_path": clip_storage_path,
                    "clip_duration_seconds": clip_duration,
                    "tts_storage_path": tts_storage_path,
                    "tts_sha256": tts_sha256,
                    "tts_duration_seconds": tts_duration,
                    "lip_sync_storage_path": lip_sync_storage_path,
                    "lip_sync_sha256": lip_sync_sha256,
                    "credits_settled": effective_settled,
                    "credits_released": effective_released,
                }
                async with self.session_factory() as session, session.begin():
                    # Fixed lock order: video_project_shots -> video_project_shot_versions.
                    s_repo = VideoShotRepository(session, tenant_id=tenant_id or self.tenant_id)
                    cur_shot = await s_repo.get_shot(
                        project_id,
                        version.shot_id,
                        for_update=True,
                        include_archived=True,
                    )
                    cur_ver = await s_repo.get_shot_version(version.id, for_update=True)
                    if cur_ver is not None and cur_ver.status is ShotStatus.CANCELLED:
                        # Keep status=CANCELLED, but backfill settled credits and already-produced
                        # artifacts so version records match the ledger. Respect trg_vpsv_append_only_guard
                        # (clip_sha256 cannot change once terminal) and only fill finished_at if unset.
                        backfill_values: dict[str, Any] = {**finalize_values}
                        if clip_sha256 == cur_ver.clip_sha256:
                            backfill_values["clip_sha256"] = clip_sha256
                        if cur_ver.finished_at is None:
                            backfill_values["finished_at"] = now
                        cancelled_before_finalize = (
                            await s_repo.update_shot_version(
                                version.id,
                                values=backfill_values,
                                updated_at=now,
                            )
                            or cur_ver
                        )
                    else:
                        updated_ver = await s_repo.update_shot_version(
                            version.id,
                            values={
                                **finalize_values,
                                "status": ShotStatus.SUCCEEDED.value,
                                "clip_sha256": clip_sha256,
                                "finished_at": now,
                            },
                            updated_at=now,
                        )
                        if cur_shot is not None and cur_shot.current_version_id == version.id:
                            await s_repo.update_shot(
                                project_id,
                                version.shot_id,
                                values={"status": ShotStatus.SUCCEEDED.value},
                                updated_at=now,
                            )
                if cancelled_before_finalize is not None:
                    return cancelled_before_finalize
                shot_thumb_url = (
                    f"/api/v1/video-projects/{project_id}/shots/{version.shot_id}"
                    f"/versions/{version.version_number}/media/keyframe"
                    if version.keyframe_storage_path
                    else None
                )
                await self.stream_event_writer.append(
                    project_id,
                    EVENT_SHOT_SUCCEEDED,
                    build_shot_succeeded_payload(
                        shot_id=version.shot_id,
                        version=version.version_number,
                        duration_seconds=version.duration_seconds,
                        thumbnail_url=shot_thumb_url,
                        credits_settled=effective_settled,
                    ),
                )
                await self._maybe_finalize_project_cancel(project_id, tenant_id=tenant_id)
                await self._advance_queued_shots_and_publish(project_id, tenant_id=eff_tid)
                if project.batch_id is not None or project.derivation_mode == "regenerate":
                    await self._maybe_auto_assemble_and_finalize(
                        project_id,
                        batch_id=project.batch_id,
                        tenant_id=eff_tid,
                    )
                return updated_ver or version
            except (StepBlocked, StepExecutionFailed) as exc:
                is_quota_or_balance = exc.code == "INSUFFICIENT_CREDITS" or exc.code.startswith(
                    "QUOTA_"
                )
                if is_quota_or_balance:
                    # Items #1 & #8 + F-ACC-R2-002: revert shot to PENDING cleanly (never FAILED);
                    # pause batch and generate-all queue so queued shots never fail or burn credits.
                    if eff_tid is not None:
                        from app.application.video_batches import pause_batch_insufficient_credits
                        from app.application.video_shots import VideoShotService

                        async with self.session_factory() as s_pause, s_pause.begin():
                            if project.batch_id is not None:
                                await pause_batch_insufficient_credits(
                                    s_pause,
                                    tenant_id=eff_tid,
                                    batch_id=project.batch_id,
                                    reason=exc.code,
                                )
                            await VideoShotService(
                                s_pause, tenant_id=eff_tid
                            ).pause_queued_shots(project_id, reason=exc.code)
                    extra_clip: dict[str, Any] = {
                        "error_code": exc.code[:64],
                        "error_detail": redact_text(str(exc))[:2000],
                        "finished_at": None,
                    }
                    if clip_storage_path is not None:
                        extra_clip["clip_storage_path"] = clip_storage_path
                        extra_clip["clip_sha256"] = clip_sha256
                        extra_clip["clip_duration_seconds"] = clip_duration
                        extra_clip["requested_provider_duration_seconds"] = provider_duration
                    if tts_storage_path is not None:
                        extra_clip["tts_storage_path"] = tts_storage_path
                        extra_clip["tts_sha256"] = tts_sha256
                        extra_clip["tts_duration_seconds"] = tts_duration
                    return await self._revert_version_to_pending(
                        project_id,
                        version,
                        tenant_id=eff_tid,
                        extra_updates=extra_clip,
                    )
                # F-ACC-R2-001: derive reconciling status strictly from attempt closure and
                # ledger facts rather than error-code string heuristics.
                now = datetime.now(UTC)
                preserved_clip_updates: dict[str, Any] = {}
                if clip_storage_path is not None:
                    preserved_clip_updates["clip_storage_path"] = clip_storage_path
                    preserved_clip_updates["clip_sha256"] = clip_sha256
                    preserved_clip_updates["clip_duration_seconds"] = clip_duration
                    preserved_clip_updates["requested_provider_duration_seconds"] = provider_duration
                if tts_storage_path is not None:
                    preserved_clip_updates["tts_storage_path"] = tts_storage_path
                    preserved_clip_updates["tts_sha256"] = tts_sha256
                    preserved_clip_updates["tts_duration_seconds"] = tts_duration

                from app.adapters.db.tenant_guard import get_active_tenant_id

                redacted_raw = redact_text(str(exc))
                safe_user_msg = seller_user_message(
                    exc.code, default=GENERIC_SHOT_USER_MESSAGE
                )
                is_reconcile = False
                async with self.session_factory() as session, session.begin():
                    eff_close_tid = eff_tid or self.tenant_id or get_active_tenant_id()
                    if eff_close_tid is not None:
                        closure = await close_open_shot_version_attempts(
                            session,
                            tenant_id=eff_close_tid,
                            project_id=project_id,
                            shot_version_id=version.id,
                            error_code=exc.code,
                            error_detail=redacted_raw,
                            release_source="shot_failure",
                            now=now,
                        )
                        active_cr = closure.active_credits
                        settled_cr = closure.settled_credits
                        released_cr = closure.released_credits
                        is_reconcile = closure.requires_reconcile
                    else:
                        active_cr, settled_cr, released_cr = await PointsLedgerRepository(
                            session, tenant_id=tenant_id or self.tenant_id
                        ).get_shot_version_credit_totals(project_id, version.id)
                        is_reconcile = active_cr > 0
                    target_status = ShotStatus.RECONCILING if is_reconcile else ShotStatus.FAILED
                    # Fixed lock order: video_project_shots -> video_project_shot_versions
                    # (never lock video_projects after close_open_shot_version_attempts).
                    s_repo = VideoShotRepository(session, tenant_id=tenant_id or self.tenant_id)
                    cur_shot = await s_repo.get_shot(
                        project_id,
                        version.shot_id,
                        for_update=True,
                        include_archived=True,
                    )
                    updated_ver = await s_repo.update_shot_version(
                        version.id,
                        values={
                            "status": target_status.value,
                            "error_code": exc.code[:64],
                            "error_detail": redacted_raw[:2000],
                            "credits_settled": settled_cr,
                            "credits_released": released_cr,
                            "finished_at": None if is_reconcile else now,
                            **preserved_clip_updates,
                        },
                        updated_at=now,
                    )
                    if cur_shot is not None and cur_shot.current_version_id == version.id:
                        await s_repo.update_shot(
                            project_id,
                            version.shot_id,
                            values={"status": target_status.value},
                            updated_at=now,
                        )
                logging.getLogger(__name__).warning(
                    "shot version execution failed",
                    extra={
                        "event": "shot_version_failed",
                        "project_id": str(project_id),
                        "shot_id": str(version.shot_id),
                        "shot_version_id": str(version.id),
                        "error_code": exc.code,
                        "reconciling": is_reconcile,
                        "raw_error": redacted_raw[:1000],
                    },
                )
                if not is_reconcile and eff_tid is not None:
                    # Item #4: hand off unaccepted shared artifacts on owner shot failure.
                    from app.application.video_batches import (
                        fail_and_handoff_shared_artifact,
                        promote_queued_batch_variants,
                        reconcile_batch_status,
                    )

                    if version.shared_artifact_id is not None and clip_storage_path is None:
                        async with self.session_factory() as s_ho, s_ho.begin():
                            await fail_and_handoff_shared_artifact(
                                s_ho,
                                tenant_id=eff_tid,
                                shared_artifact_id=version.shared_artifact_id,
                                failed_project_id=project_id,
                                failed_shot_version_id=version.id,
                            )
                    if active_tts_shared_id is not None and tts_storage_path is None:
                        async with self.session_factory() as s_ho, s_ho.begin():
                            await fail_and_handoff_shared_artifact(
                                s_ho,
                                tenant_id=eff_tid,
                                shared_artifact_id=active_tts_shared_id,
                                failed_project_id=project_id,
                                failed_shot_version_id=version.id,
                            )
                    if project.batch_id is not None:
                        async with self.session_factory() as s_b, s_b.begin():
                            p_repo = VideoProjectRepository(s_b, tenant_id=eff_tid)
                            cur_proj = await p_repo.get_for_update(project_id)
                            if cur_proj is not None and cur_proj.status.value == "running":
                                if (
                                    cur_proj.current_step is not None
                                    and cur_proj.current_step.status.value == "pending"
                                ):
                                    cur_proj = cur_proj.start_current_step()
                                    await p_repo.save(cur_proj)
                                failed_proj = cur_proj.fail_current_step(
                                    error_code=exc.code[:64],
                                    error_message=safe_user_msg,
                                )
                                await p_repo.save(failed_proj)
                            await reconcile_batch_status(
                                s_b, tenant_id=eff_tid, batch_id=project.batch_id
                            )
                            await promote_queued_batch_variants(
                                s_b, tenant_id=eff_tid, batch_id=project.batch_id
                            )
                    elif project.derivation_mode == "regenerate":
                        async with self.session_factory() as s_b, s_b.begin():
                            p_repo = VideoProjectRepository(s_b, tenant_id=eff_tid)
                            cur_proj = await p_repo.get_for_update(project_id)
                            if cur_proj is not None and cur_proj.status.value == "running":
                                if (
                                    cur_proj.current_step is not None
                                    and cur_proj.current_step.status.value == "pending"
                                ):
                                    cur_proj = cur_proj.start_current_step()
                                    await p_repo.save(cur_proj)
                                await p_repo.save(
                                    cur_proj.fail_current_step(
                                        error_code=exc.code[:64],
                                        error_message=safe_user_msg,
                                    )
                                )
                if is_reconcile:
                    await self.stream_event_writer.append(
                        project_id,
                        EVENT_SHOT_RECONCILE_REQUIRED,
                        build_shot_reconcile_required_payload(
                            shot_id=version.shot_id,
                            version=version.version_number,
                            credits_frozen=active_cr if active_cr > 0 else None,
                            reason_code=exc.code,
                        ),
                    )
                else:
                    await self.stream_event_writer.append(
                        project_id,
                        EVENT_SHOT_FAILED,
                        build_shot_failed_payload(
                            shot_id=version.shot_id,
                            version=version.version_number,
                            error_code=exc.code,
                            user_message=safe_user_msg,
                            credits_released=released_cr if released_cr > 0 else None,
                            retryable=exc.code not in {"BUDGET_EXCEEDED", "FACT_GATE_BLOCKED"},
                        ),
                    )
                    await self._maybe_finalize_project_cancel(project_id, tenant_id=tenant_id)
                    await self._advance_queued_shots_and_publish(project_id, tenant_id=eff_tid)
                return updated_ver or version
        finally:
            async with self.session_factory() as session, session.begin():
                await VideoShotRepository(
                    session, tenant_id=tenant_id or self.tenant_id
                ).release_shot_version_lease(version.id, lease_token=lease_token)

    async def _load_bound_product_subject(
        self,
        project: VideoProject,
        *,
        tenant_id: UUID | None = None,
    ) -> tuple[ProductSubjectSpec | None, str | None]:
        """Load bound product identity, confirmed specs, primary image, and locked appearance text."""
        raw_pending_pid = project.brief.get("pending_product_id")
        has_pending = isinstance(raw_pending_pid, str) and bool(raw_pending_pid.strip())
        is_bound = (
            project.fact_binding_mode is FactBindingMode.BOUND
            or (project.product_id is not None and project.fact_snapshot_id is not None)
            or has_pending
        )
        if not is_bound:
            return None, None

        snapshot = None
        selected_facts: list[Any] = []
        excluded_facts: dict[UUID, Any] = {}

        if self.fact_loader is not None and (
            project.fact_binding_mode is FactBindingMode.BOUND or has_pending
        ):
            try:
                bundle = await self.fact_loader(project)
            except (LookupError, ValueError, RuntimeError):
                bundle = None
            if bundle is not None:
                snapshot = bundle.snapshot
                selected_facts = list(bundle.selected_facts.values())
                excluded_facts = dict(bundle.excluded_facts)

        eff_tid = tenant_id or self.tenant_id
        if snapshot is None and eff_tid is not None:
            from app.adapters.db.repositories import ProductRepository

            async with self.session_factory() as s_prod:
                prod_repo = ProductRepository(s_prod, tenant_id=eff_tid)
                if project.fact_snapshot_id is not None:
                    snapshot = await prod_repo.get_snapshot(project.fact_snapshot_id)
                elif has_pending and isinstance(raw_pending_pid, str):
                    try:
                        pending_uuid = UUID(raw_pending_pid.strip())
                    except ValueError:
                        pending_uuid = None
                    if pending_uuid is not None:
                        snapshot = await prod_repo.get_latest_snapshot(pending_uuid)
                if snapshot is not None:
                    all_facts = {f.id: f for f in await prod_repo.list_facts(snapshot.id)}
                    if project.selected_fact_ids:
                        selected_facts = [
                            all_facts[fid]
                            for fid in project.selected_fact_ids
                            if fid in all_facts
                        ]
                    else:
                        from app.domain.products.entities import FactStatus

                        selected_facts = [
                            f
                            for f in all_facts.values()
                            if f.claim_type != "promotion"
                            and f.status in {FactStatus.CONFIRMED, FactStatus.LOCKED}
                        ]
                    excluded_facts = {
                        fid: all_facts[fid]
                        for fid in project.excluded_fact_ids
                        if fid in all_facts
                    }

        spec = build_product_subject_spec(
            snapshot=snapshot,
            selected_facts=selected_facts,
            excluded_facts=excluded_facts,
            brief=project.brief,
            is_bound=True,
        )
        if spec is None:
            return None, None
        appearance_lock = resolve_locked_appearance_text(spec, brief=project.brief)
        return spec, appearance_lock

    async def _execute_local_endcard_shot(
        self,
        *,
        project: VideoProject,
        shot: VideoShot,
        version: VideoShotVersion,
        resolution: str,
        aspect_ratio: str,
        shot_dir: Path,
        shot_meta: dict[str, Any],
        subject_spec: ProductSubjectSpec | None,
    ) -> dict[str, Any]:
        """Render a T6_STATIC_ENDCARD_PACKSHOT clip locally via FFmpeg with zero model calls."""
        from app.adapters.media.ffmpeg_endcard import (
            EndcardRenderError,
            EndcardRenderRequest,
            FfmpegEndcardRenderer,
        )
        from app.domain.video.aspect_ratio import resolve_output_dimensions
        from app.domain.video.asset_hygiene import (
            IMAGE_CLAIM_ATTESTATION_REQUIRED,
            IMAGE_CONTAINS_UNCONFIRMED_CLAIM,
            decode_image_data_uri,
        )

        # Hygiene gate: block unattested or rejected packshot images before rendering.
        endcard_source_url = (
            str(shot_meta.get("endcard_image_url")).strip()
            if isinstance(shot_meta.get("endcard_image_url"), str)
            and shot_meta.get("endcard_image_url", "").strip()
            else None
        )
        if endcard_source_url is None and subject_spec is not None:
            endcard_source_url = subject_spec.primary_image_url
            if endcard_source_url is None and subject_spec.image_unavailable_reason in {
                IMAGE_CONTAINS_UNCONFIRMED_CLAIM,
                IMAGE_CLAIM_ATTESTATION_REQUIRED,
            }:
                raise StepBlocked(
                    subject_spec.image_unavailable_reason,
                    "T6 endcard product image failed hygiene attestation gate.",
                )
        if endcard_source_url is None:
            from app.domain.video.subject_prompt import select_primary_product_image

            endcard_source_url, hy_reason = select_primary_product_image((), project.brief)
            if endcard_source_url is None:
                err_code = (
                    hy_reason
                    if hy_reason in {IMAGE_CONTAINS_UNCONFIRMED_CLAIM, IMAGE_CLAIM_ATTESTATION_REQUIRED}
                    else IMAGE_CLAIM_ATTESTATION_REQUIRED
                )
                raise StepBlocked(
                    err_code,
                    "T6 endcard requires a hygiene-cleaned and manually attested product image.",
                )

        source_path = shot_dir / "endcard_source.png"
        shot_dir.mkdir(parents=True, exist_ok=True)
        decoded = decode_image_data_uri(endcard_source_url)
        if decoded is not None:
            source_path.write_bytes(decoded)
        else:
            candidate_local = Path(endcard_source_url)
            if not candidate_local.is_absolute():
                candidate_local = (self.output_root / endcard_source_url).resolve()
            if candidate_local.is_file() and candidate_local.is_relative_to(self.output_root):
                shutil.copyfile(candidate_local, source_path)
            else:
                raise StepBlocked(
                    IMAGE_CLAIM_ATTESTATION_REQUIRED,
                    "T6 endcard source must be an attested data URI or local output-root file.",
                )

        tier = "high" if resolution in {"1080p", "2K", "4K"} else "standard"
        width, height = resolve_output_dimensions(None, aspect_ratio=aspect_ratio, quality_tier=tier)
        headline = (
            str(shot_meta.get("endcard_headline")).strip()
            if isinstance(shot_meta.get("endcard_headline"), str)
            else (subject_spec.product_name if subject_spec is not None else None)
        )
        cta = (
            str(shot_meta.get("endcard_cta")).strip()
            if isinstance(shot_meta.get("endcard_cta"), str)
            else None
        )
        stable_path = shot_dir / "clip.mp4"
        renderer = self.endcard_renderer or FfmpegEndcardRenderer()
        try:
            rendered = await renderer.render(
                EndcardRenderRequest(
                    image_path=source_path,
                    output_path=stable_path,
                    duration_seconds=float(version.duration_seconds),
                    width=width,
                    height=height,
                    headline_text=headline or None,
                    cta_text=cta or None,
                )
            )
        except EndcardRenderError as exc:
            raise StepExecutionFailed(exc.code, str(exc)) from exc

        rel_path = str(stable_path.relative_to(self.output_root))
        await self.journal.record_provider_completed(
            project.id,
            StepKey.SEEDANCE_CLIPS.value,
            {
                "operation": "endcard_local_ffmpeg",
                "provider": "local_ffmpeg",
                "model": "local_ffmpeg_endcard",
                "task_id": f"endcard-{version.id}",
                "shot_id": str(version.shot_id),
                "shot_version_id": str(version.id),
                "units": {"seconds": 0.0},
                "storage_path": rel_path,
                "sha256": rendered.sha256,
                "consistency_mode": "local_ffmpeg",
                "degraded_fields": [],
                "status": "succeeded",
                "credits": 0,
            },
        )
        return {
            "cancelled": False,
            "storage_path": rel_path,
            "sha256": rendered.sha256,
            "duration_seconds": rendered.duration_seconds,
            "provider_duration_seconds": 0,
            "credits_settled": 0,
            "reservation_id": None,
            "consistency_mode": "local_ffmpeg",
            "degraded_fields": [],
            "reference_image_fallback_reason": None,
        }

    async def _execute_shot_video(
        self,
        *,
        project: VideoProject,
        shot: VideoShot,
        version: VideoShotVersion,
        model_id: str,
        resolution: str,
        aspect_ratio: str,
        limits: BudgetLimits,
        shot_dir: Path,
        tenant_id: UUID | None = None,
    ) -> dict[str, Any] | None:
        raw_routing_map = project.brief.get("shot_routing_metadata") if isinstance(project.brief, dict) else None
        raw_shot_meta = (
            raw_routing_map.get(str(shot.position))
            if isinstance(raw_routing_map, dict)
            else None
        )
        shot_meta = dict(raw_shot_meta) if isinstance(raw_shot_meta, dict) else {}
        execution_class = parse_shot_execution_class(
            shot_meta.get("execution_class")
            or (project.brief.get("shot_execution_class") if isinstance(project.brief, dict) else None)
        )

        spec = video_model(model_id)
        subject_spec, appearance_lock = await self._load_bound_product_subject(
            project, tenant_id=tenant_id
        )
        if execution_class is ShotExecutionClass.T6_STATIC_ENDCARD_PACKSHOT:
            return await self._execute_local_endcard_shot(
                project=project,
                shot=shot,
                version=version,
                resolution=resolution,
                aspect_ratio=aspect_ratio,
                shot_dir=shot_dir,
                shot_meta=shot_meta,
                subject_spec=subject_spec,
            )

        provider_duration = resolve_provider_duration(spec.model_id, float(version.duration_seconds))
        required_product_name: str | None = (
            subject_spec.product_name if subject_spec is not None else None
        )
        product_primary_image_url: str | None = (
            subject_spec.primary_image_url if subject_spec is not None else None
        )
        decision = resolve_shot_video_request(
            model=spec.model_id,
            duration_seconds=provider_duration,
            resolution=resolution,
            aspect_ratio=aspect_ratio,
            product_primary_image_url=product_primary_image_url,
            seed=version.seed,
            audio=False,  # Coordinator approval B2 item (7): native audio defaults OFF.
            execution_class=execution_class,
        )
        sensitive_category = (
            str(project.brief.get("sensitive_category")).strip()
            if isinstance(project.brief, dict) and isinstance(project.brief.get("sensitive_category"), str)
            else None
        )
        scene_lighting = (
            str(project.brief.get("scene_lighting_bible")).strip()
            if isinstance(project.brief, dict) and isinstance(project.brief.get("scene_lighting_bible"), str)
            else ""
        )
        has_compiler_context = bool(
            execution_class is not None
            or shot_meta.get("camera")
            or shot_meta.get("action")
            or sensitive_category
            or scene_lighting
        )
        if has_compiler_context:
            compiled = compile_video_prompt(
                PromptCompileInput(
                    model_id=spec.model_id,
                    execution_class=execution_class,
                    input_mode=decision.mode,
                    visual_description=version.prompt_snapshot,
                    action=str(shot_meta.get("action") or ""),
                    camera=str(shot_meta.get("camera") or ""),
                    appearance_lock=appearance_lock,
                    product_name=required_product_name,
                    framing_boundary=str(shot_meta.get("framing_boundary") or ""),
                    human_and_wardrobe=str(shot_meta.get("human_and_wardrobe") or ""),
                    shared_scene_lighting=scene_lighting,
                    sensitive_category=sensitive_category,
                    aspect_ratio=aspect_ratio,
                    reference_image_count=len(decision.reference_image_urls),
                )
            )
            effective_prompt = compiled.prompt
        elif subject_spec is not None and appearance_lock is not None:
            effective_prompt = compose_bound_video_prompt(
                base_prompt=version.prompt_snapshot,
                appearance_lock=appearance_lock,
                product_name=subject_spec.product_name,
            )
        else:
            effective_prompt = version.prompt_snapshot
        fallback_reason = decision.fallback_reason or (
            subject_spec.image_unavailable_reason if subject_spec is not None else None
        )
        digest_payload = {
            "shot_id": str(version.shot_id),
            "version": version.version_number,
            "model": spec.model_id,
            "prompt": effective_prompt,
            "duration_seconds": provider_duration,
            "resolution": resolution,
            "aspect_ratio": aspect_ratio,
            "first_frame_url": decision.first_frame_url,
            "reference_image_urls": list(decision.reference_image_urls),
            "consistency_mode": decision.mode,
            "audio": decision.audio,
        }
        input_digest = canonical_digest(digest_payload)
        idem_key = version.idempotency_key
        request = VideoGenerationRequest(
            model=spec.model_id,
            prompt=effective_prompt,
            duration_seconds=provider_duration,
            resolution=resolution,
            aspect_ratio=aspect_ratio,
            audio=decision.audio,
            seed=decision.seed,
            first_frame_url=decision.first_frame_url,
            last_frame_url=decision.last_frame_url,
            reference_image_urls=list(decision.reference_image_urls),
            idempotency_key=idem_key,
            required_product_name=required_product_name,
        )
        service = VideoPollService(
            self.video_provider,
            self.intake,
            self.probe,
            poll_interval_seconds=self.poll_interval_seconds,
            max_polls=self.max_polls,
        )
        provider_label = getattr(self.video_provider, "provider_label", "tokenhub")
        try:
            reservation = await self.journal.reserve_video_submit(
                project.id,
                StepKey.SEEDANCE_CLIPS.value,
                input_digest=input_digest,
                idempotency_key=idem_key,
                provider=provider_label,
                model=spec.model_id,
                duration_seconds=float(provider_duration),
                limits=limits,
                resolution=resolution,
                shot_id=version.shot_id,
                shot_version_id=version.id,
            )
        except JournalSubmitBlocked as exc:
            raise StepBlocked(exc.code, str(exc)) from exc

        attempt_id = reservation.attempt_id
        if reservation.credits_reserved is not None:
            async with self.session_factory() as session, session.begin():
                await VideoShotRepository(
                    session, tenant_id=tenant_id or self.tenant_id
                ).update_shot_version(
                    version.id,
                    values={"credits_reserved": int(reservation.credits_reserved)},
                )
        if reservation.kind == "resume":
            assert reservation.submission is not None
            submission = reservation.submission
        else:
            # Check cancel hook right before paid provider submit!
            if await self.cancellation_check.is_cancelled(project.id, shot_id=version.shot_id):
                if attempt_id is not None:
                    await self.journal.mark_submit_rejected(
                        attempt_id,
                        project_id=project.id,
                        step_key=StepKey.SEEDANCE_CLIPS.value,
                        operation="video",
                        error_code="PROJECT_CANCELLED",
                        error_detail="Cancelled before paid video submit.",
                    )
                return {"cancelled": True}
            try:
                await ensure_paid_calls_enabled("video")
            except StepBlocked as exc:
                if attempt_id is not None:
                    await self.journal.mark_submit_rejected(
                        attempt_id,
                        project_id=project.id,
                        step_key=StepKey.SEEDANCE_CLIPS.value,
                        operation="video",
                        error_code=exc.code,
                        error_detail=redact_text(str(exc)),
                    )
                raise
            try:
                submission = await service.submit(request)
            except VideoProviderError as exc:
                if exc.submit_outcome == "not_accepted":
                    if attempt_id is not None:
                        await self.journal.mark_submit_rejected(
                            attempt_id,
                            project_id=project.id,
                            step_key=StepKey.SEEDANCE_CLIPS.value,
                            operation="video",
                            error_code=exc.code,
                            error_detail=redact_text(str(exc)),
                        )
                    raise StepExecutionFailed(exc.code, str(exc)) from exc
                if attempt_id is not None:
                    await self.journal.mark_submit_unreconciled(
                        attempt_id, error_code=exc.code, error_detail=redact_text(str(exc))
                    )
                raise StepBlocked(
                    "VIDEO_SUBMIT_UNRECONCILED",
                    "Video submit outcome is unknown. Reconcile before retrying.",
                ) from exc
            except Exception as exc:
                if attempt_id is not None:
                    await self.journal.mark_submit_unreconciled(
                        attempt_id,
                        error_code="VIDEO_SUBMIT_UNRECONCILED",
                        error_detail=f"{type(exc).__name__}: {exc}",
                    )
                raise StepBlocked(
                    "VIDEO_SUBMIT_UNRECONCILED",
                    "Video submit outcome is unknown due to an unexpected error. Reconcile before retrying.",
                ) from exc
            if attempt_id is not None:
                await self.journal.mark_submit_accepted(
                    attempt_id, external_task_id=submission.task_id
                )
            await self.journal.record_submitted(
                project.id,
                StepKey.SEEDANCE_CLIPS.value,
                submission,
                shot_id=version.shot_id,
                shot_version_id=version.id,
            )

        # Already submitted → poll even if project cancel was requested!
        # Enforce bounded poll count (per shot_version_id) and never fail an accepted attempt
        # on transient polling / intake / probe errors (re-enqueue to reuse the same task_id).
        try:
            if self.requeue_on_poll_pending:
                count_deferrals = getattr(self.journal, "count_poll_deferrals", None)
                prior_polls = (
                    await count_deferrals(
                        project.id,
                        StepKey.SEEDANCE_CLIPS.value,
                        "video",
                        submission.task_id,
                        shot_version_id=version.id,
                    )
                    if callable(count_deferrals)
                    else 0
                )
                try:
                    polled = await service.poll_once(submission, shot_dir)
                except (VideoProviderError, MediaIntakeError, MediaProbeError) as exc:
                    total_polls = prior_polls + 1
                    if total_polls >= self.max_polls:
                        raise VideoPollTimeout(
                            f"Video task {submission.task_id} did not finish "
                            f"within {self.max_polls} polls (last error: {exc})."
                        ) from exc
                    async with self.session_factory() as session, session.begin():
                        await VideoProjectRepository(
                            session, tenant_id=tenant_id or self.tenant_id
                        ).append_event(
                            project.id,
                            "video.project.poll_deferred",
                            {
                                "step": StepKey.SEEDANCE_CLIPS.value,
                                "operation": "video",
                                "task_id": submission.task_id,
                                "shot_id": str(version.shot_id),
                                "shot_version_id": str(version.id),
                                "poll_count": total_polls,
                                "error_code": getattr(exc, "code", "VIDEO_POLL_TRANSIENT"),
                            },
                        )
                        outbox = VideoProjectOutboxRepository(
                            session, tenant_id=tenant_id or self.tenant_id
                        )
                        from app.application.fair_scheduler import queue_for_project

                        await outbox.enqueue_shot(
                            project.id,
                            shot_id=version.shot_id,
                            shot_version_id=version.id,
                            step_key=StepKey.SEEDANCE_CLIPS.value,
                            project_revision=project.revision,
                            task_name=VIDEO_PROJECT_TASK_NAME,
                            delay_seconds=self.poll_interval_seconds,
                            queue_name=queue_for_project(is_batch=project.batch_id is not None),
                            extra_payload=(
                                {"batch_id": str(project.batch_id)}
                                if project.batch_id is not None
                                else None
                            ),
                        )
                    return None
                if polled is None:
                    total_polls = prior_polls + 1
                    if total_polls >= self.max_polls:
                        raise VideoPollTimeout(
                            f"Video task {submission.task_id} did not finish "
                            f"within {self.max_polls} polls."
                        )
                    async with self.session_factory() as session, session.begin():
                        await VideoProjectRepository(
                            session, tenant_id=tenant_id or self.tenant_id
                        ).append_event(
                            project.id,
                            "video.project.poll_deferred",
                            {
                                "step": StepKey.SEEDANCE_CLIPS.value,
                                "operation": "video",
                                "task_id": submission.task_id,
                                "shot_id": str(version.shot_id),
                                "shot_version_id": str(version.id),
                                "poll_count": total_polls,
                            },
                        )
                        outbox = VideoProjectOutboxRepository(
                            session, tenant_id=tenant_id or self.tenant_id
                        )
                        from app.application.fair_scheduler import queue_for_project

                        await outbox.enqueue_shot(
                            project.id,
                            shot_id=version.shot_id,
                            shot_version_id=version.id,
                            step_key=StepKey.SEEDANCE_CLIPS.value,
                            project_revision=project.revision,
                            task_name=VIDEO_PROJECT_TASK_NAME,
                            delay_seconds=self.poll_interval_seconds,
                            queue_name=queue_for_project(is_batch=project.batch_id is not None),
                            extra_payload=(
                                {"batch_id": str(project.batch_id)}
                                if project.batch_id is not None
                                else None
                            ),
                        )
                    return None
                result = polled
            else:
                result = await service.complete(submission, shot_dir)
        except VideoPollTimeout as exc:
            if attempt_id is not None:
                await self.journal.mark_submit_unreconciled(
                    attempt_id,
                    error_code="VIDEO_POLL_TIMEOUT",
                    error_detail=redact_text(str(exc)),
                )
            raise StepBlocked("VIDEO_POLL_TIMEOUT", str(exc)) from exc
        except (VideoProviderError, MediaIntakeError, MediaProbeError):
            # Non-requeue mode: propagate so caller can retry without marking an accepted attempt failed.
            raise
        except VideoPollFailed as exc:
            if attempt_id is not None:
                await self.journal.mark_submit_failed_after_accept(
                    attempt_id,
                    error_code=exc.code,
                    error_detail=redact_text(str(exc)),
                    settle_instead_of_release=False,
                )
            await self.journal.record_provider_completed(
                project.id,
                StepKey.SEEDANCE_CLIPS.value,
                {
                    "operation": "video",
                    "provider": submission.provider,
                    "model": submission.model,
                    "task_id": submission.task_id,
                    "shot_id": str(version.shot_id),
                    "shot_version_id": str(version.id),
                    "units": {},
                    "status": "failed",
                    "error_code": exc.code,
                },
            )
            raise StepExecutionFailed(exc.code, str(exc)) from exc

        stable_path = shot_dir / "clip.mp4"
        if result.artifact.path.resolve() != stable_path.resolve():
            shutil.copyfile(result.artifact.path, stable_path)
        rel_path = str(stable_path.relative_to(self.output_root))
        cost_receipt: dict[str, Any] = {}
        if attempt_id is not None:
            cost_receipt = (
                await self.journal.mark_submit_succeeded(
                    attempt_id,
                    actual_units={"seconds": float(provider_duration)},
                    resolution=resolution,
                )
                or {}
            )
        await self.journal.record_provider_completed(
            project.id,
            StepKey.SEEDANCE_CLIPS.value,
            {
                "operation": "video",
                "provider": result.submission.provider,
                "model": result.submission.model,
                "task_id": result.submission.task_id,
                "shot_id": str(version.shot_id),
                "shot_version_id": str(version.id),
                "units": {"seconds": float(provider_duration)},
                "storage_path": rel_path,
                "sha256": result.artifact.sha256,
                "consistency_mode": decision.mode,
                "degraded_fields": list(decision.degraded_fields),
                "reference_image_count": len(decision.reference_image_urls),
                "reference_image_fallback_reason": fallback_reason,
                "status": "succeeded",
                **cost_receipt,
            },
        )
        return {
            "cancelled": False,
            "storage_path": rel_path,
            "sha256": result.artifact.sha256,
            "duration_seconds": result.artifact.duration_seconds,
            "provider_duration_seconds": provider_duration,
            "credits_settled": int(cost_receipt.get("credits") or 0),
            "reservation_id": attempt_id,
            "consistency_mode": decision.mode,
            "degraded_fields": list(decision.degraded_fields),
            "reference_image_fallback_reason": fallback_reason,
        }

    async def _execute_avatar_shot(
        self,
        *,
        project: VideoProject,
        shot: VideoShot,
        version: VideoShotVersion,
        resolution: str,
        aspect_ratio: str,
        limits: BudgetLimits,
        shot_dir: Path,
        tenant_id: UUID | None = None,
    ) -> dict[str, Any]:
        """Execute avatar_talking_head or product_holding_live shot with worker rights re-check."""
        from app.application.talent_rights import TalentRightsService
        from app.domain.video.avatar_rights import TalentLicenseError

        eff_tid = tenant_id or self.tenant_id
        if self.avatar_provider is None:
            raise StepBlocked(
                "AVATAR_DUBBING_NOT_ENABLED",
                "No avatar provider is configured on this executor.",
            )
        if eff_tid is None:
            raise StepBlocked("TENANT_REQUIRED", "tenant_id is required for avatar shots.")
        async with self.session_factory() as s_rights, s_rights.begin():
            rights_svc = TalentRightsService(
                s_rights,
                tenant_id=eff_tid,
                audit_session_factory=self.session_factory,
            )
            try:
                asset = await rights_svc.assert_authorized(
                    asset_id=version.avatar_asset_id,
                    owner_scope=version.avatar_owner_scope or "platform",
                    expected_subject_type="avatar_likeness",
                    target_region=version.target_region
                    or (
                        str(project.brief.get("target_region"))
                        if isinstance(project.brief, dict) and project.brief.get("target_region")
                        else None
                    ),
                    locale=version.locale or "zh-CN",
                    shot_kind=version.shot_kind.value,
                    actor_id="worker",
                    actor_channel="worker",
                    action="worker_avatar_rights_recheck",
                )
            except TalentLicenseError as exc:
                raise StepBlocked(exc.code, str(exc)) from exc

        model_name = "fake-avatar-v1"
        avatar_resolution = (
            "1080p"
            if (resolution or "").strip().lower() in {"1080p", "2k", "4k", "high"}
            else "720p"
        )
        shot_mode: Literal["avatar_talking_head", "product_holding_live"] = (
            "product_holding_live"
            if version.shot_kind.value == "product_holding_live"
            else "avatar_talking_head"
        )
        idem_key = _short_idempotency_key(
            project.id,
            f"avatar:{version.shot_id}:v{version.version_number}",
            version.input_digest,
        )
        provider_label = getattr(self.avatar_provider, "provider_label", "fake-avatar")
        attempt_id: UUID | None = None
        try:
            resv = await self.journal.reserve_b9_submit(
                project.id,
                StepKey.SEEDANCE_CLIPS.value,
                operation="avatar_video",
                input_digest=version.input_digest,
                idempotency_key=idem_key,
                provider=provider_label,
                model=model_name,
                units={"seconds": max(1, version.duration_seconds)},
                resolution=avatar_resolution,
                limits=limits,
                shot_id=version.shot_id,
                shot_version_id=version.id,
            )
        except JournalSubmitBlocked as exc:
            raise StepBlocked(exc.code, str(exc)) from exc
        attempt_id = resv.attempt_id

        # R1-2: check cancellation right before paid avatar submit (mirrors video path).
        if resv.kind != "resume" and await self.cancellation_check.is_cancelled(
            project.id, shot_id=version.shot_id
        ):
            if attempt_id is not None:
                await self.journal.mark_submit_rejected(
                    attempt_id,
                    project_id=project.id,
                    step_key=StepKey.SEEDANCE_CLIPS.value,
                    operation="avatar_video",
                    error_code="PROJECT_CANCELLED",
                    error_detail="Cancelled before paid avatar submit.",
                )
            return {"cancelled": True}

        try:
            await ensure_paid_calls_enabled("avatar_video")
        except StepBlocked as exc:
            if attempt_id is not None:
                await self.journal.mark_submit_rejected(
                    attempt_id,
                    project_id=project.id,
                    step_key=StepKey.SEEDANCE_CLIPS.value,
                    operation="avatar_video",
                    error_code=exc.code,
                    error_detail=redact_text(str(exc)),
                )
            raise
        req = AvatarGenerationRequest(
            model=model_name,
            avatar_ref=asset.provider_catalog_ref,
            shot_kind=shot_mode,
            script_text=version.voiceover_snapshot or version.prompt_snapshot,
            locale=version.locale or "zh-CN",
            lip_sync_enabled=bool(version.lip_sync_enabled),
            resolution=avatar_resolution,
            aspect_ratio=aspect_ratio,
            duration_seconds=max(1, version.duration_seconds),
            idempotency_key=idem_key,
        )
        try:
            submission = await self.avatar_provider.submit(req)
        except AvatarProviderError as exc:
            if attempt_id is not None:
                if exc.submit_outcome == "not_accepted":
                    await self.journal.mark_submit_rejected(
                        attempt_id,
                        project_id=project.id,
                        step_key=StepKey.SEEDANCE_CLIPS.value,
                        operation="avatar_video",
                        error_code=exc.code,
                        error_detail=redact_text(str(exc)),
                    )
                else:
                    await self.journal.mark_submit_unreconciled(
                        attempt_id, error_code=exc.code, error_detail=redact_text(str(exc))
                    )
            raise StepExecutionFailed(exc.code, str(exc)) from exc

        if attempt_id is not None:
            await self.journal.mark_submit_accepted(
                attempt_id, external_task_id=submission.task_id
            )
        task_result = await self.avatar_provider.get_status(submission)
        if task_result.state is not VideoTaskState.SUCCEEDED or not task_result.video_bytes:
            if attempt_id is not None:
                await self.journal.mark_submit_failed_after_accept(
                    attempt_id,
                    error_code=task_result.error_code or "AVATAR_PROVIDER_ERROR",
                    error_detail=task_result.error_message or "Avatar clip generation failed.",
                )
            raise StepExecutionFailed(
                task_result.error_code or "AVATAR_PROVIDER_ERROR",
                task_result.error_message or "Avatar clip generation failed.",
            )

        shot_dir.mkdir(parents=True, exist_ok=True)
        clip_path = shot_dir / f"avatar-v{version.version_number}.mp4"
        clip_path.write_bytes(task_result.video_bytes)
        clip_sha = hashlib.sha256(task_result.video_bytes).hexdigest()
        rel_path = str(clip_path.relative_to(self.output_root))
        settled_receipt = (
            await self.journal.mark_submit_succeeded(
                attempt_id,
                actual_units={"seconds": max(1, version.duration_seconds)},
                resolution=avatar_resolution,
            )
            if attempt_id is not None
            else {}
        ) or {}
        return {
            "cancelled": False,
            "storage_path": rel_path,
            "sha256": clip_sha,
            "duration_seconds": float(task_result.duration_seconds or version.duration_seconds),
            "provider_duration_seconds": int(version.duration_seconds),
            "credits_settled": int(settled_receipt.get("credits") or 0),
            "reservation_id": attempt_id,
        }

    async def _execute_shot_lip_sync(
        self,
        *,
        project: VideoProject,
        version: VideoShotVersion,
        clip_storage_path: str,
        clip_sha256: str,
        audio_storage_path: str,
        audio_sha256: str,
        limits: BudgetLimits,
        shot_dir: Path,
        tenant_id: UUID | None = None,
    ) -> dict[str, Any]:
        """Run optional lip-sync after dubbing TTS with worker rights re-check and lip_sync billing."""
        from app.application.talent_rights import TalentRightsService
        from app.domain.video.avatar_rights import TalentLicenseError
        from app.domain.video.shots import ShotKind

        eff_tid = tenant_id or self.tenant_id
        if self.avatar_provider is None:
            raise StepBlocked(
                "AVATAR_DUBBING_NOT_ENABLED",
                "No avatar provider is configured for lip-sync.",
            )
        if eff_tid is None:
            raise StepBlocked("TENANT_REQUIRED", "tenant_id is required for lip-sync.")
        if version.avatar_asset_id is not None:
            async with self.session_factory() as s_rights, s_rights.begin():
                try:
                    await TalentRightsService(
                        s_rights,
                        tenant_id=eff_tid,
                        audit_session_factory=self.session_factory,
                    ).assert_authorized(
                        asset_id=version.avatar_asset_id,
                        owner_scope=version.avatar_owner_scope or "platform",
                        expected_subject_type="avatar_likeness",
                        target_region=version.target_region
                        or (
                            str(project.brief.get("target_region"))
                            if isinstance(project.brief, dict) and project.brief.get("target_region")
                            else None
                        ),
                        locale=version.locale or "zh-CN",
                        shot_kind=(
                            ShotKind.AVATAR_TALKING_HEAD.value
                            if version.shot_kind is ShotKind.STANDARD_GEN
                            else version.shot_kind.value
                        ),
                        actor_id="worker",
                        actor_channel="worker",
                        action="worker_lipsync_rights_recheck",
                    )
                except TalentLicenseError as exc:
                    raise StepBlocked(exc.code, str(exc)) from exc

        model_name = "fake-lipsync-v1"
        idem_key = _short_idempotency_key(
            project.id,
            f"lipsync:{version.shot_id}:v{version.version_number}",
            f"{clip_sha256}:{audio_sha256}:{version.locale}",
        )
        provider_label = getattr(self.avatar_provider, "provider_label", "fake-avatar")
        attempt_id: UUID | None = None
        try:
            resv = await self.journal.reserve_b9_submit(
                project.id,
                StepKey.SEEDANCE_CLIPS.value,
                operation="lip_sync",
                input_digest=hashlib.sha256(
                    f"{clip_sha256}:{audio_sha256}:{version.locale}".encode()
                ).hexdigest(),
                idempotency_key=idem_key,
                provider=provider_label,
                model=model_name,
                units={"seconds": max(1, version.duration_seconds)},
                limits=limits,
                shot_id=version.shot_id,
                shot_version_id=version.id,
            )
        except JournalSubmitBlocked as exc:
            raise StepBlocked(exc.code, str(exc)) from exc
        attempt_id = resv.attempt_id

        # R1-2: check cancellation right before paid lip-sync submit (mirrors video path).
        if resv.kind != "resume" and await self.cancellation_check.is_cancelled(
            project.id, shot_id=version.shot_id
        ):
            if attempt_id is not None:
                await self.journal.mark_submit_rejected(
                    attempt_id,
                    project_id=project.id,
                    step_key=StepKey.SEEDANCE_CLIPS.value,
                    operation="lip_sync",
                    error_code="PROJECT_CANCELLED",
                    error_detail="Cancelled before paid lip-sync submit.",
                )
            return {"cancelled": True}

        try:
            await ensure_paid_calls_enabled("lip_sync")
        except StepBlocked as exc:
            if attempt_id is not None:
                await self.journal.mark_submit_rejected(
                    attempt_id,
                    project_id=project.id,
                    step_key=StepKey.SEEDANCE_CLIPS.value,
                    operation="lip_sync",
                    error_code=exc.code,
                    error_detail=redact_text(str(exc)),
                )
            raise

        try:
            submission = await self.avatar_provider.submit_lip_sync(
                LipSyncRequest(
                    model=model_name,
                    source_video_path=clip_storage_path,
                    source_video_sha256=clip_sha256 or "0" * 64,
                    audio_path=audio_storage_path,
                    audio_sha256=audio_sha256 or "0" * 64,
                    locale=version.locale or "en-US",
                    duration_seconds=max(1, version.duration_seconds),
                    idempotency_key=idem_key,
                )
            )
        except AvatarProviderError as exc:
            if attempt_id is not None:
                if exc.submit_outcome == "not_accepted":
                    await self.journal.mark_submit_rejected(
                        attempt_id,
                        project_id=project.id,
                        step_key=StepKey.SEEDANCE_CLIPS.value,
                        operation="lip_sync",
                        error_code=exc.code,
                        error_detail=redact_text(str(exc)),
                    )
                else:
                    await self.journal.mark_submit_unreconciled(
                        attempt_id, error_code=exc.code, error_detail=redact_text(str(exc))
                    )
            raise StepExecutionFailed(exc.code, str(exc)) from exc

        if attempt_id is not None:
            await self.journal.mark_submit_accepted(
                attempt_id, external_task_id=submission.task_id
            )
        result = await self.avatar_provider.get_lip_sync_status(submission)
        if result.state is not VideoTaskState.SUCCEEDED or not result.video_bytes:
            if attempt_id is not None:
                await self.journal.mark_submit_failed_after_accept(
                    attempt_id,
                    error_code=result.error_code or "AVATAR_PROVIDER_ERROR",
                    error_detail=result.error_message or "Lip-sync generation failed.",
                )
            raise StepExecutionFailed(
                result.error_code or "AVATAR_PROVIDER_ERROR",
                result.error_message or "Lip-sync generation failed.",
            )

        shot_dir.mkdir(parents=True, exist_ok=True)
        out_path = shot_dir / f"lipsync-v{version.version_number}.mp4"
        out_path.write_bytes(result.video_bytes)
        out_sha = hashlib.sha256(result.video_bytes).hexdigest()
        rel_path = str(out_path.relative_to(self.output_root))
        settled_receipt = (
            await self.journal.mark_submit_succeeded(
                attempt_id,
                actual_units={"seconds": max(1, version.duration_seconds)},
            )
            if attempt_id is not None
            else {}
        ) or {}
        return {
            "cancelled": False,
            "storage_path": rel_path,
            "sha256": out_sha,
            "credits_settled": int(settled_receipt.get("credits") or 0),
            "reservation_id": attempt_id,
        }

    async def _load_shot_fact_context(
        self,
        *,
        project: VideoProject,
        shot: VideoShot,
        version: VideoShotVersion,
        tenant_id: UUID | None = None,
    ) -> tuple[FactSnapshotBundle | None, list[dict[str, str]]]:
        """Load the shot's FactSnapshotBundle (including confirmed translations) and approved upstream_claims.

        Sources upstream_claims strictly from the approved storyboard/script snapshot (or
        explicit shot bound_fact_ids_snapshot for legacy bound multi-shot projects); never
        infers claims from voiceover text.
        """
        if project.fact_binding_mode is not FactBindingMode.BOUND or self.fact_loader is None:
            return None, []
        bundle = await self.fact_loader(project)
        if bundle is None:
            return None, []

        eff_tid = tenant_id or self.tenant_id
        eff_locale = (version.locale or "").strip() or bundle.locale
        if eff_locale.lower() != bundle.source_locale.strip().lower() and eff_tid is not None:
            from app.application.multilingual_dubbing import MultilingualDubbingService

            async with self.session_factory() as s_tx:
                confirmed_map = await MultilingualDubbingService(
                    s_tx,
                    tenant_id=eff_tid,
                ).get_confirmed_translations_map(
                    snapshot_id=bundle.snapshot.id,
                    facts=list(bundle.selected_facts.values()),
                    locale=eff_locale,
                )
            bundle = FactSnapshotBundle(
                product_id=bundle.product_id,
                snapshot=bundle.snapshot,
                selected_facts=bundle.selected_facts,
                excluded_facts=bundle.excluded_facts,
                all_snapshot_facts=bundle.all_snapshot_facts,
                locale=eff_locale,
                source_locale=bundle.source_locale,
                confirmed_translations=confirmed_map,
                market_code=version.target_region or bundle.market_code,
            )

        upstream_claims: list[dict[str, str]] = []
        if eff_tid is not None and project.source_storyboard_version_id is not None:
            from app.adapters.db.repositories import ScriptRepository

            async with self.session_factory() as s_sb:
                scripts_repo = ScriptRepository(s_sb, tenant_id=eff_tid)
                storyboard = await scripts_repo.get_storyboard(
                    project.source_storyboard_version_id
                )
                if storyboard is not None and storyboard.snapshot_id == project.fact_snapshot_id:
                    latest_approval = await scripts_repo.get_latest_approval_event(storyboard.id)
                    if latest_approval is not None and latest_approval.decision == "approved":
                        raw_draft = storyboard.draft if isinstance(storyboard.draft, dict) else {}
                        raw_shots = raw_draft.get("shots")
                        if isinstance(raw_shots, list):
                            target_idx = shot.source_storyboard_shot_index
                            matched_shot: dict[str, Any] | None = None
                            if target_idx is not None:
                                for item in raw_shots:
                                    if isinstance(item, dict) and item.get("index") == target_idx:
                                        matched_shot = item
                                        break
                                if matched_shot is None and 1 <= target_idx <= len(raw_shots):
                                    cand = raw_shots[target_idx - 1]
                                    if isinstance(cand, dict):
                                        matched_shot = cand
                            if matched_shot is not None:
                                upstream_claims = build_shot_upstream_claims_from_snapshot_shot(
                                    matched_shot, bundle=bundle
                                )
        elif eff_tid is not None and project.source_script_version_id is not None:
            from app.adapters.db.repositories import ScriptRepository

            async with self.session_factory() as s_sv:
                script_ver = await ScriptRepository(s_sv, tenant_id=eff_tid).get_version(
                    project.source_script_version_id
                )
                if script_ver is not None and isinstance(script_ver.draft, dict):
                    raw_shots = script_ver.draft.get("shots")
                    target_idx = shot.source_storyboard_shot_index
                    if isinstance(raw_shots, list) and target_idx is not None and 1 <= target_idx <= len(raw_shots):
                        cand = raw_shots[target_idx - 1]
                        if isinstance(cand, dict):
                            upstream_claims = build_shot_upstream_claims_from_snapshot_shot(
                                cand, bundle=bundle
                            )

        # Fallback ONLY for explicit shot-level bound_fact_ids_snapshot (never parsed from text).
        if not upstream_claims and version.bound_fact_ids_snapshot:
            upstream_claims = build_shot_upstream_claims_from_snapshot_shot(
                {"supported_fact_ids": [str(fid) for fid in version.bound_fact_ids_snapshot]},
                bundle=bundle,
            )
        # For non-storyboard legacy bound projects with explicit upstream step claims.
        if not upstream_claims and project.source_storyboard_version_id is None:
            from app.application.video_project_executor import _prior_script_fact_claims

            upstream_claims = [
                {"fact_id": str(c["fact_id"]), "claim_text": str(c["claim_text"])}
                for c in _prior_script_fact_claims(project)
                if isinstance(c.get("fact_id"), str) and isinstance(c.get("claim_text"), str)
            ]

        return bundle, upstream_claims

    async def _run_zero_cost_preflight(
        self,
        *,
        project: VideoProject,
        shot: VideoShot,
        version: VideoShotVersion,
        needs_video: bool,
        needs_tts: bool,
        tenant_id: UUID | None = None,
    ) -> None:
        """Run every check that costs zero credits BEFORE any paid reservation/submission."""
        eff_tid = tenant_id or self.tenant_id
        # 0. Enabled target_region allowlist check for B9 shots (zero credits spent)
        if (
            version.shot_kind.value != "standard_gen"
            or version.avatar_asset_id is not None
            or version.voice_asset_id is not None
            or version.lip_sync_enabled
            or (bool(version.locale) and version.locale != "zh-CN")
        ):
            from app.domain.video.locales import (
                TargetRegionInvalidError,
                TargetRegionNotEnabledError,
                TargetRegionRequiredError,
                validate_enabled_target_region,
            )

            eff_reg = version.target_region or (
                str(project.brief.get("target_region"))
                if isinstance(project.brief, dict) and project.brief.get("target_region")
                else None
            )
            try:
                validate_enabled_target_region(
                    eff_reg,
                    required=(
                        version.shot_kind.value != "standard_gen"
                        or version.avatar_asset_id is not None
                        or version.voice_asset_id is not None
                    ),
                )
            except (
                TargetRegionRequiredError,
                TargetRegionInvalidError,
                TargetRegionNotEnabledError,
            ) as exc:
                raise StepBlocked(exc.code, str(exc)) from exc
        # 1. Avatar shot preflight
        if needs_video and version.shot_kind.value in {"avatar_talking_head", "product_holding_live"}:
            if self.avatar_provider is None:
                raise StepBlocked(
                    "AVATAR_DUBBING_NOT_ENABLED",
                    "No avatar provider is configured on this executor.",
                )
            if eff_tid is None:
                raise StepBlocked("TENANT_REQUIRED", "tenant_id is required for avatar shots.")
            from app.application.talent_rights import TalentRightsService
            from app.domain.video.avatar_rights import TalentLicenseError

            async with self.session_factory() as s_rights, s_rights.begin():
                try:
                    await TalentRightsService(
                        s_rights,
                        tenant_id=eff_tid,
                        audit_session_factory=self.session_factory,
                    ).assert_authorized(
                        asset_id=version.avatar_asset_id,
                        owner_scope=version.avatar_owner_scope or "platform",
                        expected_subject_type="avatar_likeness",
                        target_region=version.target_region
                        or (
                            str(project.brief.get("target_region"))
                            if isinstance(project.brief, dict) and project.brief.get("target_region")
                            else None
                        ),
                        locale=version.locale or "zh-CN",
                        shot_kind=version.shot_kind.value,
                        actor_id="worker",
                        actor_channel="worker",
                        action="worker_avatar_rights_recheck",
                    )
                except TalentLicenseError as exc:
                    raise StepBlocked(exc.code, str(exc)) from exc

        # 1b. Lip-sync avatar likeness preflight on standard_gen shots (zero credits spent)
        if (
            version.lip_sync_enabled
            and version.avatar_asset_id is not None
            and version.shot_kind.value == "standard_gen"
        ):
            if self.avatar_provider is None:
                raise StepBlocked(
                    "AVATAR_DUBBING_NOT_ENABLED",
                    "No avatar provider is configured for lip-sync.",
                )
            if eff_tid is None:
                raise StepBlocked("TENANT_REQUIRED", "tenant_id is required for lip-sync.")
            from app.application.talent_rights import TalentRightsService
            from app.domain.video.avatar_rights import TalentLicenseError

            async with self.session_factory() as s_ls_rights, s_ls_rights.begin():
                try:
                    await TalentRightsService(
                        s_ls_rights,
                        tenant_id=eff_tid,
                        audit_session_factory=self.session_factory,
                    ).assert_authorized(
                        asset_id=version.avatar_asset_id,
                        owner_scope=version.avatar_owner_scope or "platform",
                        expected_subject_type="avatar_likeness",
                        target_region=version.target_region
                        or (
                            str(project.brief.get("target_region"))
                            if isinstance(project.brief, dict) and project.brief.get("target_region")
                            else None
                        ),
                        locale=version.locale or "zh-CN",
                        shot_kind="avatar_talking_head",
                        actor_id="worker",
                        actor_channel="worker",
                        action="worker_lipsync_rights_recheck",
                    )
                except TalentLicenseError as exc:
                    raise StepBlocked(exc.code, str(exc)) from exc

        # 2. TTS preflight (provider, dubbing voice rights / voice_id, and bound fact gate)
        from app.domain.video.avatar_rights import shot_requires_licensed_voice

        eff_locale = _resolve_shot_effective_locale(version.locale, project.brief)
        requires_licensed_voice = shot_requires_licensed_voice(
            shot_kind=version.shot_kind.value,
            lip_sync_enabled=version.lip_sync_enabled,
            locale=eff_locale,
            voice_asset_id=version.voice_asset_id,
            derivation_kind=project.derivation_kind,
            brief=project.brief,
        )
        if requires_licensed_voice and version.voice_asset_id is None:
            raise StepBlocked(
                "TALENT_LICENSE_NOT_FOUND",
                "Licensed voice_asset_id is required for avatar, lip-sync, and multilingual shots (no default voice fallback).",
            )
        is_native_en_tts = (not requires_licensed_voice) and eff_locale.startswith("en")
        if needs_tts and (self.tts_provider is not None or is_native_en_tts):
            use_dubbing = requires_licensed_voice or version.voice_asset_id is not None
            if use_dubbing and self.dubbing_tts_provider is not None:
                active_tts: TtsProvider | None = self.dubbing_tts_provider
            elif is_native_en_tts:
                from app.adapters.providers.tencent_cloud_tts import FakeEnglishTtsProvider

                active_tts = self.english_tts_provider or FakeEnglishTtsProvider()
            else:
                active_tts = self.tts_provider
            if active_tts is None:
                raise StepBlocked("TTS_PROVIDER_REQUIRED", "No TTS provider configured.")
            if use_dubbing:
                if version.voice_asset_id is None:
                    raise StepBlocked(
                        "TALENT_LICENSE_NOT_FOUND",
                        "Licensed voice_asset_id is required for dubbing shots (no MPS voice fallback).",
                    )
                if eff_tid is None:
                    raise StepBlocked("TENANT_REQUIRED", "tenant_id is required for voice assets.")
                from app.application.talent_rights import TalentRightsService
                from app.domain.video.avatar_rights import TalentLicenseError

                async with self.session_factory() as s_vr, s_vr.begin():
                    try:
                        await TalentRightsService(
                            s_vr,
                            tenant_id=eff_tid,
                            audit_session_factory=self.session_factory,
                        ).assert_authorized(
                            asset_id=version.voice_asset_id,
                            owner_scope=version.voice_owner_scope or "platform",
                            expected_subject_type="voice",
                            target_region=version.target_region
                            or (
                                str(project.brief.get("target_region"))
                                if isinstance(project.brief, dict) and project.brief.get("target_region")
                                else None
                            ),
                            locale=eff_locale,
                            shot_kind=version.shot_kind.value,
                            actor_id="worker",
                            actor_channel="worker",
                            action="worker_voice_rights_recheck",
                        )
                    except TalentLicenseError as exc:
                        raise StepBlocked(exc.code, str(exc)) from exc
            else:
                fallback_voice = (
                    self.default_english_voice_id if is_native_en_tts else self.default_voice_id
                )
                voice_id = str(project.brief.get("voice_id") or fallback_voice).strip()
                if not voice_id:
                    raise StepBlocked(
                        "TTS_VOICE_REQUIRED", "Set brief.voice_id or REM_TENCENT_MPS_VOICE_ID."
                    )

            bundle, upstream_claims = await self._load_shot_fact_context(
                project=project, shot=shot, version=version, tenant_id=eff_tid
            )
            if bundle is not None:
                tts_gate = validate_voiceover_for_tts(
                    voiceover_text=version.voiceover_snapshot,
                    upstream_claims=upstream_claims,
                    bundle=bundle,
                )
                if not tts_gate.passed:
                    raise StepBlocked(
                        "FACT_GATE_BLOCKED",
                        "Fact gate blocked shot voiceover before TTS.",
                        output={"fact_gate": tts_gate.to_dict()},
                    )

    async def _execute_shot_tts(
        self,
        *,
        project: VideoProject,
        shot: VideoShot | None = None,
        version: VideoShotVersion,
        limits: BudgetLimits,
        shot_dir: Path,
        tenant_id: UUID | None = None,
    ) -> dict[str, Any]:
        from app.domain.video.avatar_rights import shot_requires_licensed_voice

        eff_locale = _resolve_shot_effective_locale(version.locale, project.brief)
        use_dubbing = (
            shot_requires_licensed_voice(
                shot_kind=version.shot_kind.value,
                lip_sync_enabled=version.lip_sync_enabled,
                locale=eff_locale,
                voice_asset_id=version.voice_asset_id,
                derivation_kind=project.derivation_kind,
                brief=project.brief,
            )
            or version.voice_asset_id is not None
        )
        is_native_en_tts = (not use_dubbing) and eff_locale.startswith("en")
        if use_dubbing and self.dubbing_tts_provider is not None:
            active_tts: TtsProvider | None = self.dubbing_tts_provider
        elif is_native_en_tts:
            from app.adapters.providers.tencent_cloud_tts import FakeEnglishTtsProvider

            active_tts = self.english_tts_provider or FakeEnglishTtsProvider()
        else:
            active_tts = self.tts_provider
        if active_tts is None:
            raise StepBlocked("TTS_PROVIDER_REQUIRED", "No TTS provider configured.")
        if use_dubbing:
            if version.voice_asset_id is None:
                raise StepBlocked(
                    "TALENT_LICENSE_NOT_FOUND",
                    "Licensed voice_asset_id is required for dubbing shots (no MPS voice fallback).",
                )
            from app.application.talent_rights import TalentRightsService
            from app.domain.video.avatar_rights import TalentLicenseError

            eff_tid = tenant_id or self.tenant_id
            if eff_tid is None:
                raise StepBlocked("TENANT_REQUIRED", "tenant_id is required for voice assets.")
            async with self.session_factory() as s_vr, s_vr.begin():
                try:
                    voice_asset = await TalentRightsService(
                        s_vr,
                        tenant_id=eff_tid,
                        audit_session_factory=self.session_factory,
                    ).assert_authorized(
                        asset_id=version.voice_asset_id,
                        owner_scope=version.voice_owner_scope or "platform",
                        expected_subject_type="voice",
                        target_region=version.target_region
                        or (
                            str(project.brief.get("target_region"))
                            if isinstance(project.brief, dict) and project.brief.get("target_region")
                            else None
                        ),
                        locale=eff_locale,
                        shot_kind=version.shot_kind.value,
                        actor_id="worker",
                        actor_channel="worker",
                        action="worker_voice_rights_recheck",
                    )
                except TalentLicenseError as exc:
                    raise StepBlocked(exc.code, str(exc)) from exc
            voice_id = voice_asset.provider_catalog_ref
        else:
            fallback_voice = (
                self.default_english_voice_id if is_native_en_tts else self.default_voice_id
            )
            voice_id = str(project.brief.get("voice_id") or fallback_voice).strip()
        if not voice_id:
            raise StepBlocked("TTS_VOICE_REQUIRED", "Set brief.voice_id or REM_TENCENT_MPS_VOICE_ID.")
        fmt_raw = str(project.brief.get("tts_format") or "mp3").lower()
        response_format = cast(Literal["mp3", "wav", "opus"], fmt_raw if fmt_raw in {"mp3", "wav", "opus"} else "mp3")
        speed = float(project.brief.get("tts_speed") or 1.0)
        model_for_voice_fn = getattr(active_tts, "model_for_voice", None)
        resolved_model = (
            "fake-dubbing-tts-v1"
            if use_dubbing and self.dubbing_tts_provider is not None
            else (
                model_for_voice_fn(voice_id)
                if (is_native_en_tts and callable(model_for_voice_fn))
                else (
                    getattr(active_tts, "default_model", "tencent-tts-llm-v1")
                    if is_native_en_tts
                    else self.tts_model
                )
            )
        )
        request = TtsRequest(
            model=resolved_model,
            text=version.voiceover_snapshot,
            voice=voice_id,
            response_format=response_format,
            speed=speed,
            language=eff_locale,
        )
        if project.fact_binding_mode is FactBindingMode.BOUND and self.fact_loader is not None:
            resolved_shot = shot
            if resolved_shot is None:
                async with self.session_factory() as s_sh:
                    resolved_shot = await VideoShotRepository(
                        s_sh, tenant_id=tenant_id or self.tenant_id
                    ).get_shot(project.id, version.shot_id, include_archived=True)
            if resolved_shot is not None:
                bundle, upstream_claims = await self._load_shot_fact_context(
                    project=project, shot=resolved_shot, version=version, tenant_id=tenant_id
                )
            else:
                bundle = await self.fact_loader(project)
                upstream_claims = []
            if bundle is not None:
                tts_gate = validate_voiceover_for_tts(
                    voiceover_text=version.voiceover_snapshot,
                    upstream_claims=upstream_claims,
                    bundle=bundle,
                )
                if not tts_gate.passed:
                    raise StepBlocked(
                        "FACT_GATE_BLOCKED",
                        "Fact gate blocked shot voiceover before TTS.",
                        output={"fact_gate": tts_gate.to_dict()},
                    )
        # Correction #2: per-shot digest uses request.digest_payload() so zh-CN default
        # omits "language" and matches c76600d golden bytes; kept separate from B8 shared digest.
        input_digest = canonical_digest(request.digest_payload())
        idem_key = _short_idempotency_key(project.id, f"tts:{version.shot_id}:v{version.version_number}", input_digest)
        provider_label = getattr(active_tts, "provider_label", DEFAULT_TTS_PROVIDER)
        tts_op: Literal["tts", "dubbing_tts"] = "dubbing_tts" if use_dubbing else "tts"
        attempt_id: UUID | None = None
        if use_dubbing:
            try:
                b9_resv = await self.journal.reserve_b9_submit(
                    project.id,
                    StepKey.TTS_AUDIO.value,
                    operation="dubbing_tts",
                    input_digest=input_digest,
                    idempotency_key=idem_key,
                    provider=provider_label,
                    model=request.model,
                    units={"characters": len(request.text)},
                    limits=limits,
                    shot_id=version.shot_id,
                    shot_version_id=version.id,
                )
            except JournalSubmitBlocked as exc:
                raise StepBlocked(exc.code, str(exc)) from exc
            attempt_id = b9_resv.attempt_id
            if b9_resv.credits_reserved is not None:
                async with self.session_factory() as session, session.begin():
                    cur_ver = await VideoShotRepository(
                        session, tenant_id=tenant_id or self.tenant_id
                    ).get_shot_version(version.id)
                    prior = int(cur_ver.credits_reserved) if cur_ver is not None else int(version.credits_reserved)
                    await VideoShotRepository(
                        session, tenant_id=tenant_id or self.tenant_id
                    ).update_shot_version(
                        version.id,
                        values={"credits_reserved": prior + int(b9_resv.credits_reserved)},
                    )
        else:
            try:
                reservation = await self.journal.reserve_tts_submit(
                    project.id,
                    StepKey.TTS_AUDIO.value,
                    input_digest=input_digest,
                    idempotency_key=idem_key,
                    provider=provider_label,
                    model=request.model,
                    tts_characters=len(request.text),
                    limits=limits,
                    shot_id=version.shot_id,
                    shot_version_id=version.id,
                )
            except JournalSubmitBlocked as exc:
                raise StepBlocked(exc.code, str(exc)) from exc
            if reservation.kind == "cached" and isinstance(reservation.receipt, dict):
                return {
                    "storage_path": reservation.receipt.get("storage_path", ""),
                    "sha256": reservation.receipt.get("sha256", ""),
                    "duration_seconds": reservation.receipt.get("duration_seconds", 0.0),
                    "credits_settled": 0,
                    "reservation_id": None,
                }
            attempt_id = reservation.attempt_id
            if reservation.credits_reserved is not None:
                async with self.session_factory() as session, session.begin():
                    cur_ver = await VideoShotRepository(
                        session, tenant_id=tenant_id or self.tenant_id
                    ).get_shot_version(version.id)
                    prior = int(cur_ver.credits_reserved) if cur_ver is not None else int(version.credits_reserved)
                    await VideoShotRepository(
                        session, tenant_id=tenant_id or self.tenant_id
                    ).update_shot_version(
                        version.id,
                        values={"credits_reserved": prior + int(reservation.credits_reserved)},
                    )
        try:
            await ensure_paid_calls_enabled(tts_op)
        except StepBlocked as exc:
            if attempt_id is not None:
                await self.journal.mark_submit_rejected(
                    attempt_id,
                    project_id=project.id,
                    step_key=StepKey.TTS_AUDIO.value,
                    operation=tts_op,
                    error_code=exc.code,
                    error_detail=redact_text(str(exc)),
                )
            raise
        try:
            tts_result = await active_tts.synthesize(request)
        except TtsProviderError as exc:
            if getattr(exc, "submit_outcome", "unknown") == "not_accepted":
                if attempt_id is not None:
                    await self.journal.mark_submit_rejected(
                        attempt_id,
                        project_id=project.id,
                        step_key=StepKey.TTS_AUDIO.value,
                        operation="tts",
                        error_code=exc.code,
                        error_detail=redact_text(str(exc)),
                    )
                raise StepExecutionFailed(exc.code, str(exc)) from exc
            if attempt_id is not None:
                await self.journal.mark_submit_unreconciled(
                    attempt_id, error_code=exc.code, error_detail=redact_text(str(exc))
                )
            raise StepBlocked(
                "TTS_SUBMIT_UNRECONCILED",
                "TTS submit outcome is unknown. Reconcile before retrying.",
            ) from exc
        except Exception as exc:
            if attempt_id is not None:
                await self.journal.mark_submit_unreconciled(
                    attempt_id,
                    error_code="TTS_SUBMIT_UNRECONCILED",
                    error_detail=f"{type(exc).__name__}: {exc}",
                )
            raise StepBlocked(
                "TTS_SUBMIT_UNRECONCILED",
                "TTS submit outcome is unknown due to an unexpected error. Reconcile before retrying.",
            ) from exc
        audio_path = shot_dir / f"voiceover.{response_format}"
        audio_bytes = tts_result.audio
        audio_path.write_bytes(audio_bytes)
        sha = hashlib.sha256(audio_bytes).hexdigest()
        downloaded_audio = DownloadedMedia(
            path=audio_path,
            sha256=sha,
            size_bytes=len(audio_bytes),
            mime_type=tts_result.mime_type,
        )
        try:
            probe_audio_fn = getattr(self.probe, "probe_audio", None)
            if callable(probe_audio_fn):
                media = await probe_audio_fn(downloaded_audio)
            else:
                media = await self.probe.probe(downloaded_audio)
        except MediaProbeError as exc:
            if attempt_id is not None:
                await self.journal.mark_submit_rejected(
                    attempt_id,
                    project_id=project.id,
                    step_key=StepKey.TTS_AUDIO.value,
                    operation="tts",
                    error_code=exc.code,
                    error_detail=redact_text(str(exc)),
                )
            raise StepExecutionFailed(exc.code, str(exc)) from exc
        measured_duration = (
            media.duration_seconds
            if media.duration_seconds is not None
            else float(tts_result.duration_seconds or 0.0)
        )
        rel_path = str(audio_path.relative_to(self.output_root))
        cost_receipt: dict[str, Any] = {}
        if attempt_id is not None:
            cost_receipt = (
                await self.journal.mark_submit_succeeded(
                    attempt_id,
                    actual_units={"characters": len(request.text)},
                )
                or {}
            )
        await self.journal.record_tts_completed(
            project.id,
            StepKey.TTS_AUDIO.value,
            input_digest,
            {
                "shot_id": str(version.shot_id),
                "shot_version_id": str(version.id),
                "model": request.model,
                "storage_path": rel_path,
                "sha256": sha,
                "duration_seconds": measured_duration,
                **cost_receipt,
            },
        )
        tts_provider_mode = "fake" if bool(getattr(active_tts, "is_fake", False)) else "live"
        return {
            "storage_path": rel_path,
            "sha256": sha,
            "duration_seconds": measured_duration,
            "provider": provider_label,
            "model": request.model,
            "tts_provider_mode": tts_provider_mode,
            "estimated_cost_cny": cost_receipt.get("estimated_cost_cny"),
            "credits_settled": int(cost_receipt.get("credits") or 0),
            "reservation_id": attempt_id,
        }

    async def assemble_multishot(
        self,
        project_id: UUID,
        *,
        music_path: Path | None = None,
        music_volume: float = 0.18,
        enable_music_ducking: bool = True,
        music_fade_in_seconds: float = 0.3,
        music_fade_out_seconds: float = 0.8,
        default_transition_override: TransitionType | None = None,
        tenant_id: UUID | None = None,
    ) -> dict[str, Any]:
        """Validate shot completeness + duration sum, compose final MP4, probe quality."""
        async with self.session_factory() as session:
            p_repo = VideoProjectRepository(session, tenant_id=tenant_id or self.tenant_id)
            s_repo = VideoShotRepository(session, tenant_id=tenant_id or self.tenant_id)
            project = await p_repo.get(project_id)
            if project is None:
                raise LookupError(f"Video project {project_id} not found.")
            shots = await s_repo.list_shots(project_id)
            versions = await s_repo.list_project_versions(project_id)
            versions_by_id = {v.id: v for v in versions}
        if not shots:
            raise ShotsIncompleteError("No shots exist for multi-shot assembly.")
        for shot in shots:
            if shot.status is not ShotStatus.SUCCEEDED or not shot.clip_storage_path:
                raise ShotsIncompleteError(
                    f"Shot {shot.position} ({shot.id}) is not completed (status={shot.status.value})."
                )
        windows = compute_multishot_timeline(
            shots,
            target_duration_seconds=project.target_duration_seconds,
            default_transition_override=default_transition_override,
        )
        ordered = sorted(shots, key=lambda s: s.position)
        used_shot_version_ids = [
            s.current_version_id for s in ordered if s.current_version_id is not None
        ]
        # B4 rework #3c: before assembling, reinstate charges for any waived/frozen shots
        # being reused alongside newly generated shots; block on insufficient balance.
        if used_shot_version_ids:
            from app.application.points_ledger import PointsLedgerService
            from app.ports.points_ledger import InsufficientCreditsError

            try:
                async with self.session_factory() as rw_session, rw_session.begin():
                    await PointsLedgerService(
                        rw_session, tenant_id=tenant_id or self.tenant_id
                    ).reinstate_waived_shots_for_assembly(
                        project_id,
                        used_shot_version_ids,
                        require_non_waived_change=True,
                    )
            except InsufficientCreditsError as exc:
                raise StepBlocked("INSUFFICIENT_CREDITS", str(exc)) from exc
        clip_paths = tuple((self.output_root / str(s.clip_storage_path)).resolve() for s in ordered)
        clip_durations = tuple(w.prepared_duration_seconds for w in windows)
        transitions = tuple(
            TransitionSpec(
                transition_type=w.transition_out.value,
                duration_seconds=w.transition_out_duration_seconds,
            )
            for w in windows[:-1]
        )
        timed_voiceover_tracks = tuple(
            TimedAudioTrack(
                path=(self.output_root / str(s.tts_storage_path)).resolve(),
                start_seconds=w.start_seconds,
                duration_seconds=w.logical_duration_seconds,
            )
            for s, w in zip(ordered, windows, strict=True)
            if s.tts_storage_path
        )
        voiceover_duration_total: float | None = None
        tts_durations = [
            float(v.tts_duration_seconds)
            for s in ordered
            if s.current_version_id is not None
            and (v := versions_by_id.get(s.current_version_id)) is not None
            and v.tts_duration_seconds is not None
        ]
        if tts_durations:
            voiceover_duration_total = round(sum(tts_durations), 3)
        fade_windows = tuple(
            (round(w.end_seconds - w.transition_out_duration_seconds / 2, 3),
             round(w.end_seconds + w.transition_out_duration_seconds / 2, 3))
            for w in windows[:-1]
            if w.transition_out in (TransitionType.FADE, TransitionType.DISSOLVE)
            and w.transition_out_duration_seconds > 0
        )

        # Write shot-aligned SRT subtitles.
        cues = [
            (
                w.start_seconds,
                w.end_seconds,
                (s.caption_text or s.voiceover_text).strip(),
            )
            for s, w in zip(ordered, windows, strict=True)
            if (s.caption_text or s.voiceover_text).strip()
        ]
        if project.fact_binding_mode is FactBindingMode.BOUND and self.fact_loader is not None and cues:
            bundle = await self.fact_loader(project)
            if bundle is not None:
                gate = validate_subtitle_cues(
                    cues=cues,
                    has_cta_cue=bool(project.brief.get("cta_text")),
                    bundle=bundle,
                )
                if not gate.passed:
                    raise StepBlocked(
                        "FACT_GATE_BLOCKED",
                        "Fact gate blocked multi-shot subtitles.",
                        output={"fact_gate": gate.to_dict()},
                    )

        project_dir = self._project_root(project_id, tenant_id)
        project_dir.mkdir(parents=True, exist_ok=True)
        brief = project.brief if isinstance(project.brief, dict) else {}
        subtitle_locale = str(brief.get("language") or "zh-CN")
        from app.domain.media.music_catalog import resolve_project_music_selection
        from app.domain.video.locales import normalize_locale_bcp47

        norm_sub_locale = normalize_locale_bcp47(subtitle_locale)
        raw_sub_fmt = str(brief.get("subtitle_format") or "").strip().lower()
        use_ass_subtitles = raw_sub_fmt == "ass" or (
            raw_sub_fmt != "srt"
            and (norm_sub_locale.startswith("en") or bool(brief.get("platform")))
        )
        subtitle_path: Path | None = None
        if cues:
            if use_ass_subtitles:
                from app.domain.video.ass_subtitles import (
                    SubtitleCue,
                    extract_plain_cues_from_ass,
                    render_ass_subtitles,
                )

                ass_cues = [
                    SubtitleCue(start_seconds=start, end_seconds=end, text=text, kind="claim")
                    for start, end, text in cues
                ]
                ass_content = render_ass_subtitles(
                    ass_cues,
                    locale=norm_sub_locale,
                    platform=str(brief.get("platform") or "") or None,
                )
                if project.fact_binding_mode is FactBindingMode.BOUND and self.fact_loader is not None:
                    plain_ass_cues = extract_plain_cues_from_ass(ass_content)
                    bundle = await self.fact_loader(project)
                    if bundle is not None:
                        ass_gate = validate_subtitle_cues(
                            cues=plain_ass_cues,
                            has_cta_cue=bool(brief.get("cta_text")),
                            bundle=bundle,
                        )
                        if not ass_gate.passed:
                            raise StepBlocked(
                                "FACT_GATE_BLOCKED",
                                "Fact gate blocked ASS subtitles after tag stripping.",
                                output={"fact_gate": ass_gate.to_dict()},
                            )
                subtitle_path = project_dir / "captions.ass"
                subtitle_path.write_text(ass_content, encoding="utf-8")
            else:
                subtitle_path = project_dir / "captions.srt"
                srt_lines = [
                    f"{idx}\n{_srt_timestamp(start)} --> {_srt_timestamp(end)}\n{text}\n"
                    for idx, (start, end, text) in enumerate(cues, start=1)
                ]
                subtitle_path.write_text("\n".join(srt_lines), encoding="utf-8")

        from app.domain.video.aspect_ratio import ALLOWED_FIT_MODES, resolve_output_dimensions

        width, height = resolve_output_dimensions(project.brief)
        fps = int(project.brief.get("fps") or 30)
        raw_fit_mode = str(project.brief.get("fit_mode") or "pad").strip().lower()
        fit_mode = raw_fit_mode if raw_fit_mode in ALLOWED_FIT_MODES else "pad"
        raw_anchor = str(project.crop_anchor or project.brief.get("crop_anchor") or "center")
        crop_anchor = raw_anchor if raw_anchor in {"center", "top", "bottom"} else "center"
        eff_music_path = music_path
        eff_music_vol = music_volume
        eff_ducking = enable_music_ducking
        eff_fade_in = music_fade_in_seconds
        eff_fade_out = music_fade_out_seconds
        if eff_music_path is None:
            resolved_music, mix = resolve_project_music_selection(
                brief=brief,
                work_dir=project_dir,
                duration_seconds=float(
                    project.target_duration_seconds or sum(s.duration_seconds for s in ordered)
                ),
            )
            if resolved_music is not None:
                eff_music_path = resolved_music
                eff_music_vol = mix.music_volume
                eff_ducking = mix.enable_music_ducking
                eff_fade_in = mix.music_fade_in_seconds
                eff_fade_out = mix.music_fade_out_seconds
        output_path = project_dir / "final.mp4"
        first_transition = transitions[0].transition_type if transitions else "none"
        await self.stream_event_writer.append(
            project_id,
            EVENT_ASSEMBLY_STARTED,
            build_assembly_started_payload(
                shot_count=len(ordered),
                target_duration_seconds=int(
                    project.target_duration_seconds or sum(s.duration_seconds for s in ordered)
                ),
                transition_type=first_transition,
            ),
        )
        from app.domain.video.avatar_rights import (
            AiDisclosureError,
            build_implicit_ai_disclosure_metadata,
            resolve_project_ai_disclosure_policy,
        )
        from app.domain.video.locales import (
            TargetRegionInvalidError,
            TargetRegionNotEnabledError,
            TargetRegionRequiredError,
            validate_enabled_target_region,
        )

        try:
            disclosure_policy = resolve_project_ai_disclosure_policy(
                project=project, shots=ordered
            )
            if disclosure_policy is not None:
                validate_enabled_target_region(disclosure_policy.target_region, required=True)
        except (
            TargetRegionRequiredError,
            TargetRegionInvalidError,
            TargetRegionNotEnabledError,
            AiDisclosureError,
        ) as exc:
            raise StepBlocked(exc.code, str(exc)) from exc

        ai_meta: dict[str, str] | None = None
        ai_badge: str | None = None
        ai_disclosure_payload: dict[str, Any] | None = None
        if disclosure_policy is not None:
            ai_disclosure_payload = disclosure_policy.to_dict()
            async with self.session_factory() as s_disc, s_disc.begin():
                await VideoProjectRepository(
                    s_disc, tenant_id=tenant_id or self.tenant_id
                ).update_brief_fields(project_id, {"ai_disclosure": ai_disclosure_payload})
            ai_meta = disclosure_policy.to_mp4_metadata()
            ai_badge = (
                disclosure_policy.badge_text
                if disclosure_policy.visible_badge_applied
                else None
            )
        elif norm_sub_locale != "zh-CN":
            # Native non-zh-CN standard_gen videos still carry mandatory implicit AI metadata
            # while keeping legacy zh-CN standard_gen baseline untouched.
            ai_meta = build_implicit_ai_disclosure_metadata(
                locale=norm_sub_locale,
                target_region=str(brief.get("target_region") or "") or None,
            )
        preserve_audio_idx = tuple(
            idx
            for idx, s in enumerate(ordered)
            if s.shot_kind.value in {"avatar_talking_head", "product_holding_live"}
            and not s.tts_storage_path
        )
        try:
            assembled = await self.assembler.compose(
                MediaAssemblyRequest(
                    clips=clip_paths,
                    output_path=output_path,
                    width=width,
                    height=height,
                    fps=fps,
                    clip_durations=clip_durations,
                    transitions=transitions,
                    shot_audio_tracks=timed_voiceover_tracks,
                    music_path=eff_music_path,
                    music_volume=eff_music_vol,
                    enable_music_ducking=eff_ducking,
                    music_fade_in_seconds=eff_fade_in,
                    music_fade_out_seconds=eff_fade_out,
                    subtitles_path=subtitle_path,
                    fit_mode=fit_mode,  # type: ignore[arg-type]
                    crop_anchor=crop_anchor,  # type: ignore[arg-type]
                    subtitle_locale=subtitle_locale,
                    ai_disclosure_metadata=ai_meta,
                    ai_disclosure_badge_text=ai_badge,
                    preserve_clip_audio_indices=preserve_audio_idx,
                )
            )
        except MediaAssemblyError as exc:
            redacted_asm = redact_text(str(exc))
            safe_asm_msg = seller_user_message(
                exc.code, default=GENERIC_ASSEMBLY_USER_MESSAGE
            )
            logging.getLogger(__name__).warning(
                "multishot assembly failed",
                extra={
                    "event": "assembly_failed",
                    "project_id": str(project_id),
                    "error_code": exc.code,
                    "raw_error": redacted_asm[:1000],
                },
            )
            await self.stream_event_writer.append(
                project_id,
                EVENT_ASSEMBLY_FAILED,
                build_assembly_failed_payload(
                    error_code=exc.code,
                    user_message=safe_asm_msg,
                    credits_released=0,
                ),
            )
            raise StepExecutionFailed(exc.code, safe_asm_msg) from exc

        quality: dict[str, Any] = {"available": False}
        if self.quality_probe is not None:
            try:
                measured = await self.quality_probe.measure(assembled.path)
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
                    "first_second_black_seconds": measured.first_second_black_seconds,
                    "first_second_black_verdict": measured.first_second_black_verdict,
                    "first_second_black_detail": measured.first_second_black_detail,
                    "has_audio": measured.has_audio,
                }

        final_rel = str(assembled.path.relative_to(self.output_root))
        sub_rel = str(subtitle_path.relative_to(self.output_root)) if subtitle_path is not None else None
        async with self.session_factory() as session, session.begin():
            await VideoProjectRepository(
                session, tenant_id=tenant_id or self.tenant_id
            ).update_stale_flags(project_id, assembly_stale=False, review_stale=True)

        await self.stream_event_writer.append(
            project_id,
            EVENT_ASSEMBLY_SUCCEEDED,
            build_assembly_succeeded_payload(
                duration_seconds=float(assembled.duration_seconds or 0.0),
                aspect_ratio=str(project.brief.get("aspect_ratio") or "9:16"),
                has_audio=bool(assembled.has_audio),
                has_subtitles=subtitle_path is not None,
                has_music=eff_music_path is not None,
            ),
        )
        step_data: dict[str, Any] = {
            "storage_path": final_rel,
            "sha256": assembled.sha256,
            "size_bytes": assembled.path.stat().st_size,
            "duration_seconds": assembled.duration_seconds,
            "width": assembled.width,
            "height": assembled.height,
            "has_audio": assembled.has_audio,
            "voiceover_duration_seconds": voiceover_duration_total,
            "has_music": eff_music_path is not None,
            "has_subtitles": subtitle_path is not None,
            "subtitle_path": sub_rel,
            "subtitle_cue_count": len(cues),
            "fade_transition_windows": [list(pair) for pair in fade_windows],
            "shot_version_ids": [str(sv_id) for sv_id in used_shot_version_ids],
            "quality": quality,
        }
        if ai_disclosure_payload is not None:
            step_data["ai_disclosure"] = ai_disclosure_payload
        return {
            "step": StepKey.ASSEMBLE_FINAL.value,
            "data": step_data,
        }

    async def _mark_version_cancelled(
        self,
        project_id: UUID,
        version: VideoShotVersion,
        *,
        tenant_id: UUID | None = None,
        clip_updates: dict[str, Any] | None = None,
    ) -> VideoShotVersion:
        now = datetime.now(UTC)
        eff_close_tid = tenant_id or self.tenant_id
        values: dict[str, Any] = {
            "finished_at": now,
        }
        if clip_updates:
            values.update(clip_updates)
        async with self.session_factory() as session, session.begin():
            requires_reconcile = False
            if eff_close_tid is not None:
                closure = await close_open_shot_version_attempts(
                    session,
                    tenant_id=eff_close_tid,
                    project_id=project_id,
                    shot_version_id=version.id,
                    error_code="PROJECT_CANCELLED",
                    error_detail="Cancelled during shot execution.",
                    release_source="shot_cancel",
                    now=now,
                )
                active_cr = closure.active_credits
                settled_cr = closure.settled_credits
                released_cr = closure.released_credits
                requires_reconcile = closure.requires_reconcile
            else:
                active_cr, settled_cr, released_cr = await PointsLedgerRepository(
                    session, tenant_id=tenant_id or self.tenant_id
                ).get_shot_version_credit_totals(project_id, version.id)
            target_status = ShotStatus.RECONCILING if requires_reconcile else ShotStatus.CANCELLED
            values["status"] = target_status.value
            values["credits_settled"] = (
                max(settled_cr, int(clip_updates.get("credits_settled") or 0))
                if clip_updates
                else settled_cr
            )
            values["credits_released"] = released_cr
            if requires_reconcile:
                values["finished_at"] = None
            # Fixed lock order: video_project_shots -> video_project_shot_versions
            # (never lock video_projects after close_open_shot_version_attempts).
            s_repo = VideoShotRepository(session, tenant_id=tenant_id or self.tenant_id)
            cur_shot = await s_repo.get_shot(
                project_id,
                version.shot_id,
                for_update=True,
                include_archived=True,
            )
            updated = await s_repo.update_shot_version(version.id, values=values, updated_at=now)
            if cur_shot is not None and cur_shot.current_version_id == version.id:
                await s_repo.update_shot(
                    project_id,
                    version.shot_id,
                    values={"status": target_status.value},
                    updated_at=now,
                )
        if requires_reconcile:
            await self.stream_event_writer.append(
                project_id,
                EVENT_SHOT_RECONCILE_REQUIRED,
                build_shot_reconcile_required_payload(
                    shot_id=version.shot_id,
                    version=version.version_number,
                    credits_frozen=active_cr if active_cr > 0 else None,
                    reason_code="PROJECT_CANCELLED",
                ),
            )
        else:
            await self.stream_event_writer.append(
                project_id,
                EVENT_SHOT_CANCELLED,
                build_shot_cancelled_payload(
                    shot_id=version.shot_id,
                    version=version.version_number,
                    credits_released=released_cr if released_cr > 0 else None,
                ),
            )
        await self._maybe_finalize_project_cancel(project_id, tenant_id=tenant_id)
        if not requires_reconcile:
            await self._advance_queued_shots_and_publish(project_id, tenant_id=eff_close_tid)
        return updated or version

    async def _advance_queued_shots_and_publish(
        self,
        project_id: UUID,
        *,
        tenant_id: UUID | None = None,
    ) -> None:
        """Advance generate-all queue idempotently and best-effort publish new outbox rows."""
        import logging

        from sqlalchemy.exc import SQLAlchemyError

        from app.adapters.db.tenant_guard import get_active_tenant_id
        from app.application.outbox import publish_video_project_outbox
        from app.application.video_shots import VideoShotService

        eff_tid = tenant_id or self.tenant_id or get_active_tenant_id()
        if eff_tid is None:
            return
        async with self.session_factory() as s_adv, s_adv.begin():
            dispatched = await VideoShotService(s_adv, tenant_id=eff_tid).advance_queued_shots(
                project_id
            )
        if not dispatched:
            return
        dispatcher = self.outbox_dispatcher
        if dispatcher is None:
            from app.worker.tasks import dispatch_video_project_step

            dispatcher = dispatch_video_project_step
        logger = logging.getLogger(__name__)
        async with self.session_factory() as s_pub:
            for item in dispatched:
                try:
                    await publish_video_project_outbox(
                        s_pub, dispatcher, outbox_id=item.outbox_id
                    )
                except (OSError, SQLAlchemyError):
                    logger.warning(
                        "queued shot outbox dispatch deferred",
                        extra={"project_id": str(project_id), "outbox_id": str(item.outbox_id)},
                        exc_info=True,
                    )

    async def _maybe_finalize_project_cancel(
        self,
        project_id: UUID,
        *,
        tenant_id: UUID | None = None,
    ) -> None:
        async with self.session_factory() as session, session.begin():
            p_repo = VideoProjectRepository(session, tenant_id=tenant_id or self.tenant_id)
            s_repo = VideoShotRepository(session, tenant_id=tenant_id or self.tenant_id)
            project = await p_repo.get_for_update(project_id)
            if project is None or project.cancel_requested_at is None or project.cancelled_at is not None:
                return
            shots = await s_repo.list_shots(project_id)
            active_remaining = 0
            completed = 0
            cancelled = 0
            reconciling = 0
            for shot in shots:
                active = await s_repo.get_active_version_for_shot(shot.id)
                if active is not None:
                    active_remaining += 1
                    if active.status is ShotStatus.RECONCILING:
                        reconciling += 1
                elif shot.status is ShotStatus.SUCCEEDED:
                    completed += 1
                elif shot.status is ShotStatus.CANCELLED:
                    cancelled += 1
                elif shot.status is ShotStatus.RECONCILING:
                    reconciling += 1
            if active_remaining == 0 and reconciling == 0:
                summary = await PointsLedgerRepository(
                    session, tenant_id=tenant_id or self.tenant_id
                ).get_project_summary(project_id)
                now = datetime.now(UTC)
                finalized = project.mark_cancelled(now=now)
                await p_repo.save(finalized)
                await s_repo.append_stream_event(
                    project_id,
                    EVENT_PROJECT_CANCELLED,
                    build_project_cancelled_payload(
                        completed_shot_count=completed,
                        cancelled_shot_count=cancelled,
                        reconciling_shot_count=reconciling,
                        credits_released_total=(
                            summary.credits_released if summary.entry_count > 0 else None
                        ),
                    ),
                    occurred_at=now,
                )

    async def _get_batch_status_in_session(
        self,
        session: AsyncSession,
        batch_id: UUID,
        *,
        tenant_id: UUID,
    ) -> str | None:
        from sqlalchemy import select

        from app.adapters.db.batch_quota_models import VideoBatchRecord

        return await session.scalar(
            select(VideoBatchRecord.status).where(
                VideoBatchRecord.id == batch_id,
                VideoBatchRecord.tenant_id == tenant_id,
            )
        )

    async def _get_batch_status(
        self,
        batch_id: UUID,
        *,
        tenant_id: UUID,
    ) -> str | None:
        async with self.session_factory() as session:
            return await self._get_batch_status_in_session(
                session, batch_id, tenant_id=tenant_id
            )

    async def _revert_version_to_pending_in_session(
        self,
        session: AsyncSession,
        project_id: UUID,
        version: VideoShotVersion,
        *,
        tenant_id: UUID | None = None,
        extra_updates: dict[str, Any] | None = None,
    ) -> VideoShotVersion:
        now = datetime.now(UTC)
        values: dict[str, Any] = {
            "status": ShotStatus.PENDING.value,
            "finished_at": None,
        }
        if extra_updates:
            values.update(extra_updates)
        # Fixed lock order: video_project_shots -> video_project_shot_versions.
        s_repo = VideoShotRepository(session, tenant_id=tenant_id or self.tenant_id)
        cur_shot = await s_repo.get_shot(
            project_id,
            version.shot_id,
            for_update=True,
            include_archived=True,
        )
        cur_ver = await s_repo.get_shot_version(version.id, for_update=True)
        if cur_ver is not None and cur_ver.status in (
            ShotStatus.SUCCEEDED,
            ShotStatus.FAILED,
            ShotStatus.CANCELLED,
        ):
            return cur_ver
        updated = await s_repo.update_shot_version(version.id, values=values, updated_at=now)
        if cur_shot is not None and cur_shot.current_version_id == version.id:
            await s_repo.update_shot(
                project_id,
                version.shot_id,
                values={"status": ShotStatus.PENDING.value},
                updated_at=now,
            )
        return updated or version

    async def _revert_version_to_pending(
        self,
        project_id: UUID,
        version: VideoShotVersion,
        *,
        tenant_id: UUID | None = None,
        extra_updates: dict[str, Any] | None = None,
    ) -> VideoShotVersion:
        async with self.session_factory() as session, session.begin():
            return await self._revert_version_to_pending_in_session(
                session,
                project_id,
                version,
                tenant_id=tenant_id,
                extra_updates=extra_updates,
            )

    async def _maybe_auto_assemble_and_finalize(
        self,
        project_id: UUID,
        *,
        batch_id: UUID | None,
        tenant_id: UUID | None,
    ) -> None:
        """Auto-assemble when all shots succeed for batch variants or regenerated aspect children."""
        from app.domain.video.projects import VideoProjectStatus, VideoStepStatus

        eff_tid = tenant_id or self.tenant_id
        should_assemble = False
        async with self.session_factory() as session, session.begin():
            p_repo = VideoProjectRepository(session, tenant_id=eff_tid)
            s_repo = VideoShotRepository(session, tenant_id=eff_tid)
            proj = await p_repo.get_for_update(project_id)
            if (
                proj is None
                or proj.cancelled_at is not None
                or proj.cancel_requested_at is not None
                or proj.status is not VideoProjectStatus.RUNNING
            ):
                return
            shots = await s_repo.list_shots(project_id)
            if not shots or any(
                s.status is not ShotStatus.SUCCEEDED or not s.clip_storage_path for s in shots
            ):
                return
            cur_step = proj.current_step
            if cur_step is None or cur_step.key is not StepKey.ASSEMBLE_FINAL:
                return
            if cur_step.status in (VideoStepStatus.RUNNING, VideoStepStatus.COMPLETED):
                return
            await p_repo.save(proj.start_current_step())
            should_assemble = True

        if not should_assemble:
            return

        try:
            assemble_output = await self.assemble_multishot(project_id, tenant_id=eff_tid)
        except (StepBlocked, StepExecutionFailed, MediaAssemblyError, ShotsIncompleteError) as exc:
            err_code = str(getattr(exc, "code", "MEDIA_ASSEMBLY_ERROR"))[:64]
            logging.getLogger(__name__).warning(
                "auto assembly failed",
                extra={
                    "event": "auto_assembly_failed",
                    "project_id": str(project_id),
                    "error_code": err_code,
                    "raw_error": redact_text(str(exc))[:1000],
                },
            )
            async with self.session_factory() as session, session.begin():
                p_repo = VideoProjectRepository(session, tenant_id=eff_tid)
                cur_proj = await p_repo.get_for_update(project_id)
                if cur_proj is not None and cur_proj.status is VideoProjectStatus.RUNNING:
                    await p_repo.save(
                        cur_proj.fail_current_step(
                            error_code=err_code,
                            error_message=seller_user_message(
                                err_code, default=GENERIC_ASSEMBLY_USER_MESSAGE
                            ),
                        )
                    )
                if batch_id is not None and eff_tid is not None:
                    from app.application.video_batches import (
                        promote_queued_batch_variants,
                        reconcile_batch_status,
                    )

                    await reconcile_batch_status(session, tenant_id=eff_tid, batch_id=batch_id)
                    await promote_queued_batch_variants(
                        session, tenant_id=eff_tid, batch_id=batch_id
                    )
            return

        async with self.session_factory() as asm_session, asm_session.begin():
            p_repo = VideoProjectRepository(asm_session, tenant_id=eff_tid)
            cur_proj = await p_repo.get_for_update(project_id)
            if cur_proj is not None and cur_proj.status is VideoProjectStatus.RUNNING:
                assemble_step = cur_proj.current_step
                completed_proj = cur_proj.complete_current_step(assemble_output)
                await p_repo.save(completed_proj)
                if assemble_step is not None:
                    from app.application.media_assets import MediaAssetService

                    await MediaAssetService(
                        asm_session,
                        output_root=self.output_root,
                        object_store=self.object_store,
                        tenant_id=eff_tid,
                    ).register_from_step_output(completed_proj, assemble_step, assemble_output)
                while (
                    completed_proj.status is VideoProjectStatus.RUNNING
                    and completed_proj.current_step is not None
                ):
                    completed_proj = completed_proj.skip_current_step("completed_by_assembly")
                    await p_repo.save(completed_proj)
                if eff_tid is not None:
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
                    from app.settings import settings

                    rev_svc = VideoProjectReviewService(
                        asm_session,
                        output_root=self.output_root,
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
                        object_store=self.object_store,
                    )
                    try:
                        await DeliveryEnvelopeService(
                            asm_session,
                            output_root=self.output_root,
                            review_service=rev_svc,
                            object_store=self.object_store,
                            tenant_id=eff_tid,
                        ).mint_if_review_passed(project_id)
                    except (DeliveryEnvelopeNotReady, VideoProjectReviewNotFound):
                        pass
            if batch_id is not None and eff_tid is not None:
                from app.application.video_batches import (
                    promote_queued_batch_variants,
                    reconcile_batch_status,
                )

                await reconcile_batch_status(asm_session, tenant_id=eff_tid, batch_id=batch_id)
                await promote_queued_batch_variants(
                    asm_session, tenant_id=eff_tid, batch_id=batch_id
                )
