"""Per-shot media execution (keyframe → video → TTS) and multi-shot FFmpeg assembly (B2)."""

from __future__ import annotations

import hashlib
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
from app.application.outbox import VIDEO_PROJECT_TASK_NAME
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
from app.domain.video.budget import BudgetLimits
from app.domain.video.consistency import resolve_provider_duration, resolve_shot_video_request
from app.domain.video.contracts import video_model, video_route
from app.domain.video.fact_gate import (
    FactSnapshotBundle,
    validate_subtitle_cues,
    validate_voiceover_for_tts,
)
from app.domain.video.projects import FactBindingMode, VideoProject
from app.domain.video.scenes import StepKey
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
        tts_model: str = "tts-l1-v3",
        default_voice_id: str = "",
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
    ) -> None:
        self.session_factory = session_factory
        self.video_provider = video_provider
        self.image_task_provider = image_task_provider
        self.image_model = image_model
        self.tts_provider = tts_provider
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

        try:
            try:
                # Transition pending → generating only if not cancelled before first paid submit.
                if version.status is ShotStatus.PENDING:
                    if await self.cancellation_check.is_cancelled(project_id, shot_id=version.shot_id):
                        return await self._mark_version_cancelled(
                            project_id,
                            version,
                            tenant_id=tenant_id,
                        )
                    async with self.session_factory() as session, session.begin():
                        s_repo = VideoShotRepository(session, tenant_id=tenant_id or self.tenant_id)
                        updated = await s_repo.update_shot_version(
                            version.id, values={"status": ShotStatus.GENERATING.value}
                        )
                        if updated is not None:
                            version = updated
                        await s_repo.update_shot(
                            project_id,
                            version.shot_id,
                            values={"status": ShotStatus.GENERATING.value},
                        )

                # Stage 1: Video generation (check cancel ONLY if no prior accepted/active task).
                clip_storage_path = version.clip_storage_path
                clip_sha256 = version.clip_sha256
                clip_duration = version.clip_duration_seconds
                provider_duration = version.requested_provider_duration_seconds
                model_id = version.model or video_route(project.scene).primary
                _default_dur, default_res, default_ar = _video_defaults(project, model_id)
                resolution = version.resolution or default_res
                aspect_ratio = version.aspect_ratio or default_ar

                if clip_storage_path is None:
                    # B8 Q2: single-owner shared artifact reuse / handoff before provider submit.
                    shared_decision = None
                    if version.shared_artifact_id is not None:
                        from app.application.video_batches import acquire_or_reuse_shared_artifact

                        resolved_sa_tid = tenant_id or self.tenant_id
                        assert resolved_sa_tid is not None
                        async with self.session_factory() as s_sa, s_sa.begin():
                            shared_decision = await acquire_or_reuse_shared_artifact(
                                s_sa,
                                tenant_id=resolved_sa_tid,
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
                            # Zero-credit reuse: do not call video provider or reserve ledger.
                        elif shared_decision.wait_for_owner:
                            return version

                if clip_storage_path is None:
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
                    if version.shared_artifact_id is not None:
                        from app.application.video_batches import complete_shared_artifact

                        resolved_sa_tid = tenant_id or self.tenant_id
                        assert resolved_sa_tid is not None
                        async with self.session_factory() as s_sa, s_sa.begin():
                            await complete_shared_artifact(
                                s_sa,
                                tenant_id=resolved_sa_tid,
                                shared_artifact_id=version.shared_artifact_id,
                                storage_path=clip_storage_path,
                                sha256=clip_sha256,
                                duration_seconds=clip_duration,
                                credits_charged=settled_clip_credits,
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

                # Stage 2: Per-shot TTS (uniform project voice_id and tts_speed).
                tts_storage_path = version.tts_storage_path
                tts_sha256 = version.tts_sha256
                tts_duration = version.tts_duration_seconds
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
                    tts_res = await self._execute_shot_tts(
                        project=project,
                        version=version,
                        limits=limits,
                        shot_dir=shot_dir,
                        tenant_id=tenant_id,
                    )
                    tts_storage_path = str(tts_res["storage_path"])
                    tts_sha256 = str(tts_res["sha256"])
                    tts_duration = float(tts_res["duration_seconds"])
                    total_settled += int(tts_res.get("credits_settled") or 0)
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

                _active_cr, settled_cr, released_cr = await self._ledger_credit_totals(
                    project_id, version.id, tenant_id=tenant_id
                )
                effective_settled = settled_cr if settled_cr > 0 else total_settled
                effective_released = released_cr if released_cr > 0 else total_released
                now = datetime.now(UTC)
                async with self.session_factory() as session, session.begin():
                    s_repo = VideoShotRepository(session, tenant_id=tenant_id or self.tenant_id)
                    updated_ver = await s_repo.update_shot_version(
                        version.id,
                        values={
                            "status": ShotStatus.SUCCEEDED.value,
                            "model": model_id,
                            "resolution": resolution,
                            "aspect_ratio": aspect_ratio,
                            "requested_provider_duration_seconds": provider_duration,
                            "clip_storage_path": clip_storage_path,
                            "clip_sha256": clip_sha256,
                            "clip_duration_seconds": clip_duration,
                            "tts_storage_path": tts_storage_path,
                            "tts_sha256": tts_sha256,
                            "tts_duration_seconds": tts_duration,
                            "credits_settled": effective_settled,
                            "credits_released": effective_released,
                            "finished_at": now,
                        },
                        updated_at=now,
                    )
                    cur_shot = await s_repo.get_shot(project_id, version.shot_id, include_archived=True)
                    if cur_shot is not None and cur_shot.current_version_id == version.id:
                        await s_repo.update_shot(
                            project_id,
                            version.shot_id,
                            values={"status": ShotStatus.SUCCEEDED.value},
                            updated_at=now,
                        )
                await self.stream_event_writer.append(
                    project_id,
                    EVENT_SHOT_SUCCEEDED,
                    build_shot_succeeded_payload(
                        shot_id=version.shot_id,
                        version=version.version_number,
                        duration_seconds=version.duration_seconds,
                        thumbnail_url=None,
                        credits_settled=effective_settled,
                    ),
                )
                await self._maybe_finalize_project_cancel(project_id, tenant_id=tenant_id)
                return updated_ver or version
            except (StepBlocked, StepExecutionFailed) as exc:
                if exc.code == "INSUFFICIENT_CREDITS" and project.batch_id is not None:
                    from app.application.video_batches import pause_batch_insufficient_credits

                    resolved_pause_tid = tenant_id or self.tenant_id
                    assert resolved_pause_tid is not None
                    async with self.session_factory() as s_pause, s_pause.begin():
                        await pause_batch_insufficient_credits(
                            s_pause,
                            tenant_id=resolved_pause_tid,
                            batch_id=project.batch_id,
                        )
                is_reconcile = (
                    exc.code.endswith("_SUBMIT_UNRECONCILED") or exc.code == "VIDEO_POLL_TIMEOUT"
                )
                target_status = ShotStatus.RECONCILING if is_reconcile else ShotStatus.FAILED
                active_cr, settled_cr, released_cr = await self._ledger_credit_totals(
                    project_id, version.id, tenant_id=tenant_id
                )
                now = datetime.now(UTC)
                async with self.session_factory() as session, session.begin():
                    s_repo = VideoShotRepository(session, tenant_id=tenant_id or self.tenant_id)
                    updated_ver = await s_repo.update_shot_version(
                        version.id,
                        values={
                            "status": target_status.value,
                            "error_code": exc.code[:64],
                            "error_detail": str(exc)[:2000],
                            "credits_settled": settled_cr,
                            "credits_released": released_cr,
                            "finished_at": None if is_reconcile else now,
                        },
                        updated_at=now,
                    )
                    cur_shot = await s_repo.get_shot(project_id, version.shot_id, include_archived=True)
                    if cur_shot is not None and cur_shot.current_version_id == version.id:
                        await s_repo.update_shot(
                            project_id,
                            version.shot_id,
                            values={"status": target_status.value},
                            updated_at=now,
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
                            user_message=str(exc),
                            credits_released=released_cr if released_cr > 0 else None,
                            retryable=exc.code not in {"BUDGET_EXCEEDED", "FACT_GATE_BLOCKED"},
                        ),
                    )
                    await self._maybe_finalize_project_cancel(project_id, tenant_id=tenant_id)
                return updated_ver or version
        finally:
            async with self.session_factory() as session, session.begin():
                await VideoShotRepository(
                    session, tenant_id=tenant_id or self.tenant_id
                ).release_shot_version_lease(version.id, lease_token=lease_token)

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
        spec = video_model(model_id)
        provider_duration = resolve_provider_duration(spec.model_id, float(version.duration_seconds))
        decision = resolve_shot_video_request(
            model=spec.model_id,
            duration_seconds=provider_duration,
            resolution=resolution,
            aspect_ratio=aspect_ratio,
            seed=version.seed,
            audio=False,  # Coordinator approval B2 item (7): native audio defaults OFF.
        )
        digest_payload = {
            "shot_id": str(version.shot_id),
            "version": version.version_number,
            "model": spec.model_id,
            "prompt": version.prompt_snapshot,
            "duration_seconds": provider_duration,
            "resolution": resolution,
            "aspect_ratio": aspect_ratio,
            "consistency_mode": decision.mode,
            "audio": decision.audio,
        }
        input_digest = canonical_digest(digest_payload)
        idem_key = version.idempotency_key
        request = VideoGenerationRequest(
            model=spec.model_id,
            prompt=version.prompt_snapshot,
            duration_seconds=provider_duration,
            resolution=resolution,
            aspect_ratio=aspect_ratio,
            audio=decision.audio,
            seed=decision.seed,
            first_frame_url=decision.first_frame_url,
            last_frame_url=decision.last_frame_url,
            reference_image_urls=list(decision.reference_image_urls),
            idempotency_key=idem_key,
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
                        error_detail=str(exc),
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
                            error_detail=str(exc),
                        )
                    raise StepExecutionFailed(exc.code, str(exc)) from exc
                if attempt_id is not None:
                    await self.journal.mark_submit_unreconciled(
                        attempt_id, error_code=exc.code, error_detail=str(exc)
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
                        await outbox.enqueue_shot(
                            project.id,
                            shot_id=version.shot_id,
                            shot_version_id=version.id,
                            step_key=StepKey.SEEDANCE_CLIPS.value,
                            project_revision=project.revision,
                            task_name=VIDEO_PROJECT_TASK_NAME,
                            delay_seconds=self.poll_interval_seconds,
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
                        await outbox.enqueue_shot(
                            project.id,
                            shot_id=version.shot_id,
                            shot_version_id=version.id,
                            step_key=StepKey.SEEDANCE_CLIPS.value,
                            project_revision=project.revision,
                            task_name=VIDEO_PROJECT_TASK_NAME,
                            delay_seconds=self.poll_interval_seconds,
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
                    error_detail=str(exc),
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
                    error_detail=str(exc),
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
        }

    async def _execute_shot_tts(
        self,
        *,
        project: VideoProject,
        version: VideoShotVersion,
        limits: BudgetLimits,
        shot_dir: Path,
        tenant_id: UUID | None = None,
    ) -> dict[str, Any]:
        assert self.tts_provider is not None
        voice_id = str(project.brief.get("voice_id") or self.default_voice_id).strip()
        if not voice_id:
            raise StepBlocked("TTS_VOICE_REQUIRED", "Set brief.voice_id or REM_TENCENT_MPS_VOICE_ID.")
        fmt_raw = str(project.brief.get("tts_format") or "mp3").lower()
        response_format = cast(Literal["mp3", "wav", "opus"], fmt_raw if fmt_raw in {"mp3", "wav", "opus"} else "mp3")
        speed = float(project.brief.get("tts_speed") or 1.0)
        request = TtsRequest(
            model=self.tts_model,
            text=version.voiceover_snapshot,
            voice=voice_id,
            response_format=response_format,
            speed=speed,
        )
        if project.fact_binding_mode is FactBindingMode.BOUND and self.fact_loader is not None:
            bundle = await self.fact_loader(project)
            if bundle is not None:
                tts_gate = validate_voiceover_for_tts(
                    voiceover_text=version.voiceover_snapshot,
                    upstream_claims=[],
                    bundle=bundle,
                )
                if not tts_gate.passed:
                    raise StepBlocked(
                        "FACT_GATE_BLOCKED",
                        "Fact gate blocked shot voiceover before TTS.",
                        output={"fact_gate": tts_gate.to_dict()},
                    )
        input_digest = canonical_digest(request.model_dump(mode="json"))
        idem_key = _short_idempotency_key(project.id, f"tts:{version.shot_id}:v{version.version_number}", input_digest)
        provider_label = getattr(self.tts_provider, "provider_label", "tencent_mps")
        try:
            reservation = await self.journal.reserve_tts_submit(
                project.id,
                StepKey.TTS_AUDIO.value,
                input_digest=input_digest,
                idempotency_key=idem_key,
                provider=provider_label,
                model=self.tts_model,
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
            }
        attempt_id = reservation.attempt_id
        if reservation.credits_reserved is not None:
            async with self.session_factory() as session, session.begin():
                await VideoShotRepository(
                    session, tenant_id=tenant_id or self.tenant_id
                ).update_shot_version(
                    version.id,
                    values={"credits_reserved": int(reservation.credits_reserved)},
                )
        try:
            await ensure_paid_calls_enabled("tts")
        except StepBlocked as exc:
            if attempt_id is not None:
                await self.journal.mark_submit_rejected(
                    attempt_id,
                    project_id=project.id,
                    step_key=StepKey.TTS_AUDIO.value,
                    operation="tts",
                    error_code=exc.code,
                    error_detail=str(exc),
                )
            raise
        try:
            tts_result = await self.tts_provider.synthesize(request)
        except TtsProviderError as exc:
            if getattr(exc, "submit_outcome", "unknown") == "not_accepted":
                if attempt_id is not None:
                    await self.journal.mark_submit_rejected(
                        attempt_id,
                        project_id=project.id,
                        step_key=StepKey.TTS_AUDIO.value,
                        operation="tts",
                        error_code=exc.code,
                        error_detail=str(exc),
                    )
                raise StepExecutionFailed(exc.code, str(exc)) from exc
            if attempt_id is not None:
                await self.journal.mark_submit_unreconciled(
                    attempt_id, error_code=exc.code, error_detail=str(exc)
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
        media = await self.probe.probe(
            DownloadedMedia(
                path=audio_path,
                sha256=sha,
                size_bytes=len(audio_bytes),
                mime_type=tts_result.mime_type,
            )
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
                "storage_path": rel_path,
                "sha256": sha,
                "duration_seconds": media.duration_seconds,
                **cost_receipt,
            },
        )
        return {
            "storage_path": rel_path,
            "sha256": sha,
            "duration_seconds": media.duration_seconds,
            "credits_settled": int(cost_receipt.get("credits") or 0),
        }

    async def assemble_multishot(
        self,
        project_id: UUID,
        *,
        music_path: Path | None = None,
        enable_music_ducking: bool = True,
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
        subtitle_path: Path | None = None
        if cues:
            subtitle_path = project_dir / "captions.srt"
            srt_lines = [
                f"{idx}\n{_srt_timestamp(start)} --> {_srt_timestamp(end)}\n{text}\n"
                for idx, (start, end, text) in enumerate(cues, start=1)
            ]
            subtitle_path.write_text("\n".join(srt_lines), encoding="utf-8")

        from app.domain.video.aspect_ratio import resolve_output_dimensions

        width, height = resolve_output_dimensions(project.brief)
        fps = int(project.brief.get("fps") or 30)
        raw_fit_mode = str(project.brief.get("fit_mode") or "pad")
        fit_mode = "crop" if raw_fit_mode == "crop" else "pad"
        raw_anchor = str(project.crop_anchor or project.brief.get("crop_anchor") or "center")
        crop_anchor = raw_anchor if raw_anchor in {"center", "top", "bottom"} else "center"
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
                    music_path=music_path,
                    enable_music_ducking=enable_music_ducking,
                    subtitles_path=subtitle_path,
                    fit_mode=fit_mode,  # type: ignore[arg-type]
                    crop_anchor=crop_anchor,  # type: ignore[arg-type]
                )
            )
        except MediaAssemblyError as exc:
            await self.stream_event_writer.append(
                project_id,
                EVENT_ASSEMBLY_FAILED,
                build_assembly_failed_payload(
                    error_code=exc.code,
                    user_message=str(exc),
                    credits_released=0,
                ),
            )
            raise StepExecutionFailed(exc.code, str(exc)) from exc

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
                has_music=music_path is not None,
            ),
        )
        return {
            "step": StepKey.ASSEMBLE_FINAL.value,
            "data": {
                "storage_path": final_rel,
                "sha256": assembled.sha256,
                "size_bytes": assembled.path.stat().st_size,
                "duration_seconds": assembled.duration_seconds,
                "width": assembled.width,
                "height": assembled.height,
                "has_audio": assembled.has_audio,
                "voiceover_duration_seconds": voiceover_duration_total,
                "has_music": music_path is not None,
                "has_subtitles": subtitle_path is not None,
                "subtitle_path": sub_rel,
                "subtitle_cue_count": len(cues),
                "fade_transition_windows": [list(pair) for pair in fade_windows],
                "shot_version_ids": [str(sv_id) for sv_id in used_shot_version_ids],
                "quality": quality,
            },
        }

    async def _mark_version_cancelled(
        self,
        project_id: UUID,
        version: VideoShotVersion,
        *,
        tenant_id: UUID | None = None,
        clip_updates: dict[str, Any] | None = None,
    ) -> VideoShotVersion:
        _active_cr, settled_cr, released_cr = await self._ledger_credit_totals(
            project_id, version.id, tenant_id=tenant_id
        )
        now = datetime.now(UTC)
        values: dict[str, Any] = {
            "status": ShotStatus.CANCELLED.value,
            "credits_settled": settled_cr,
            "credits_released": released_cr,
            "finished_at": now,
        }
        if clip_updates:
            values.update(clip_updates)
            values["credits_settled"] = max(settled_cr, int(clip_updates.get("credits_settled") or 0))
        async with self.session_factory() as session, session.begin():
            s_repo = VideoShotRepository(session, tenant_id=tenant_id or self.tenant_id)
            updated = await s_repo.update_shot_version(version.id, values=values, updated_at=now)
            cur_shot = await s_repo.get_shot(project_id, version.shot_id, include_archived=True)
            if cur_shot is not None and cur_shot.current_version_id == version.id:
                await s_repo.update_shot(
                    project_id,
                    version.shot_id,
                    values={"status": ShotStatus.CANCELLED.value},
                    updated_at=now,
                )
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
        return updated or version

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
