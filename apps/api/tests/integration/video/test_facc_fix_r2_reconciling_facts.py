"""F-ACC-R2-001 regression tests: shot reconciling state is derived strictly from closure/ledger facts."""

from __future__ import annotations

import hashlib
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.adapters.db.points_ledger_repository import PointsLedgerRepository
from app.adapters.db.tenant_guard import bind_session_tenant, tenant_scope
from app.adapters.db.video_project_submit_repository import VideoProjectSubmitRepository
from app.adapters.db.video_shot_repository import VideoShotRepository
from app.adapters.storage.tenant_paths import tenant_project_relative_prefix
from app.application.points_ledger import PointsLedgerService
from app.application.video_project_journal import (
    DbVideoProjectStepJournal,
    find_unreconciled_items,
)
from app.application.video_project_reconciliation import (
    ReconciliationCommand,
    VideoProjectReconciliationService,
)
from app.application.video_shot_executor import VideoShotExecutor
from app.application.video_shots import StoryboardProjectCreateCommand, VideoShotService
from app.application.video_stream_events import VideoStreamEventService
from app.domain.common.canonical import canonical_digest
from app.domain.video.budget import BudgetLimits
from app.domain.video.contracts import VideoTaskState, video_route
from app.domain.video.scenes import SceneKey, StepKey
from app.domain.video.shots import ShotStatus
from app.domain.video.stream_events import EVENT_SHOT_FAILED, EVENT_SHOT_RECONCILE_REQUIRED
from app.ports.tts_provider import TtsRequest
from app.ports.video_provider import VideoGenerationRequest, VideoSubmission
from tests.integration.video.test_multishot_pipeline_integration import (
    _db_url,
    _FakeAssembler,
    _FakeIntake,
    _FakeProbe,
    _FakeTtsProvider,
    _FakeVideoProvider,
    _seed_storyboard,
    _seed_tenant_with_credits,
)


async def test_facc_r2_001_attempting_tts_retry_closes_to_failed_and_is_retryable(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Reproduce F-ACC-R2-001: paid video clip already settled, TTS attempt stuck in 'attempting'.

    When Celery retries, reserve_tts_submit raises JournalSubmitBlocked('TTS_SUBMIT_UNRECONCILED').
    Because close_open_shot_version_attempts closes 'attempting' as rejected_not_charged and
    releases the 4 cr reserve (closure.requires_reconcile=False), the shot MUST transition to
    FAILED (retryable), NOT RECONCILING, with 0 open reconciliations and balanced ledger.
    """

    async def _allow_paid(_op: str) -> None:
        return None

    monkeypatch.setattr(
        "app.application.video_shot_executor.ensure_paid_calls_enabled",
        _allow_paid,
    )
    engine = create_async_engine(_db_url(), poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as s, s.begin():
            tid = await _seed_tenant_with_credits(s, credits=5000)
            sb_id, _src, _snap, _fact, _pf = await _seed_storyboard(
                s, tid, shot_count=3, shot_duration=5
            )
            svc = VideoShotService(s, tenant_id=tid)
            proj, shots = await svc.create_project_from_storyboard(
                StoryboardProjectCreateCommand(
                    storyboard_id=sb_id,
                    title="F-ACC-R2-001 TTS retry repro",
                    brief={
                        "voice_id": "voice-uniform-1",
                        "tts_speed": 1.0,
                        "aspect_ratio": "9:16",
                        "selling_points": ["12 hours insulation"],
                        "usage_scene": "commute",
                        "tone": "warm",
                    },
                    target_duration_seconds=15,
                    skip_script_gate=True,
                )
            )
            disp = await svc.dispatch_shot_generation(proj.id, shots[0].id)
            shot_id = shots[0].id
            ver_id = disp.version.id
            model_id = video_route(SceneKey.S1_PRODUCT_DIRECT).primary

            # Persist an already-paid video clip on disk and mark its attempt reconciled_charged (100 cr).
            clip_rel = f"{tenant_project_relative_prefix(tid, proj.id)}/shots/{shot_id}/v1/clip.mp4"
            clip_path = tmp_path / clip_rel
            clip_path.parent.mkdir(parents=True, exist_ok=True)
            clip_bytes = b"already-paid-clip-bytes"
            clip_path.write_bytes(clip_bytes)
            clip_sha = hashlib.sha256(clip_bytes).hexdigest()

            vid_attempt_id = uuid4()
            submit_repo = VideoProjectSubmitRepository(s, tenant_id=tid)
            ledger = PointsLedgerService(s, tenant_id=tid)
            await submit_repo.add_attempt(
                attempt_id=vid_attempt_id,
                project_id=proj.id,
                step_key=StepKey.SEEDANCE_CLIPS.value,
                operation="video",
                provider="fake_tokenhub",
                model=model_id,
                input_digest="a" * 64,
                idempotency_key=f"vid-{vid_attempt_id.hex}",
                shot_id=shot_id,
                shot_version_id=ver_id,
            )
            await ledger.reserve(
                reservation_id=vid_attempt_id,
                idempotency_key=f"res-vid-{vid_attempt_id.hex}",
                scope_type="video_project",
                operation="video",
                provider="fake_tokenhub",
                model=model_id,
                units={"seconds": 5},
                project_id=proj.id,
                step_key=StepKey.SEEDANCE_CLIPS.value,
                attempt_id=vid_attempt_id,
                resolution="768P",
            )
            await submit_repo.update_attempt(
                vid_attempt_id,
                status="reconciled_charged",
                external_task_id="vid-task-settled-1",
            )
            await ledger.settle(
                reservation_id=vid_attempt_id,
                actual_units={"seconds": 5},
                outcome="reconciled_charged",
            )

            # Seed an open 'attempting' TTS attempt (not accepted externally) holding a reserve
            # with the exact digest that the retrying worker will compute.
            tts_digest = canonical_digest(
                TtsRequest(
                    model="tts-l1-v3",
                    text=disp.version.voiceover_snapshot,
                    voice="voice-uniform-1",
                    response_format="mp3",
                    speed=1.0,
                    language="zh-CN",
                ).digest_payload()
            )
            tts_attempt_id = uuid4()
            await submit_repo.add_attempt(
                attempt_id=tts_attempt_id,
                project_id=proj.id,
                step_key=StepKey.TTS_AUDIO.value,
                operation="tts",
                provider="fake_tts",
                model="tts-l1-v3",
                input_digest=tts_digest,
                idempotency_key=f"tts-{tts_attempt_id.hex}",
                shot_id=shot_id,
                shot_version_id=ver_id,
            )
            await ledger.reserve(
                reservation_id=tts_attempt_id,
                idempotency_key=f"res-tts-{tts_attempt_id.hex}",
                scope_type="video_project",
                operation="tts",
                provider="fake_tts",
                model="tts-l1-v3",
                units={"characters": 100},
                project_id=proj.id,
                step_key=StepKey.TTS_AUDIO.value,
                attempt_id=tts_attempt_id,
            )
            await VideoShotRepository(s, tenant_id=tid).update_shot_version(
                ver_id,
                values={
                    "status": ShotStatus.GENERATING.value,
                    "model": model_id,
                    "resolution": "768P",
                    "aspect_ratio": "9:16",
                    "clip_storage_path": clip_rel,
                    "clip_sha256": clip_sha,
                    "clip_duration_seconds": 5.0,
                    "requested_provider_duration_seconds": 5,
                },
            )
            await VideoShotRepository(s, tenant_id=tid).update_shot(
                proj.id, shot_id, values={"status": ShotStatus.GENERATING.value}
            )

        video_provider = _FakeVideoProvider()
        tts_provider = _FakeTtsProvider()
        with tenant_scope(tid):
            executor = VideoShotExecutor(
                session_factory=factory,
                video_provider=video_provider,
                tts_provider=tts_provider,
                intake=_FakeIntake(),
                probe=_FakeProbe(),
                assembler=_FakeAssembler(),
                journal=DbVideoProjectStepJournal(factory, tenant_id=tid),
                output_root=tmp_path,
                budget_limits=BudgetLimits.for_multi_shot(target_duration_seconds=15),
                tenant_id=tid,
                requeue_on_poll_pending=False,
            )
            after = await executor.execute_shot_version(proj.id, ver_id, tenant_id=tid)

        assert after.status is ShotStatus.FAILED, (
            f"Expected FAILED when closure.requires_reconcile is False, got {after.status}"
        )
        assert after.finished_at is not None
        assert after.error_code == "TTS_SUBMIT_UNRECONCILED"
        assert len(video_provider.submits) == 0
        assert len(tts_provider.requests) == 0

        async with factory() as s:
            bind_session_tenant(s, tid)
            shot_row_status = await s.scalar(
                text("SELECT status FROM video_project_shots WHERE id = :id"),
                {"id": shot_id},
            )
            assert shot_row_status == ShotStatus.FAILED.value

            tts_att_status = await s.scalar(
                text("SELECT status FROM video_project_submit_attempts WHERE id = :id"),
                {"id": tts_attempt_id},
            )
            assert tts_att_status == "rejected_not_charged"

            unreconciled = await find_unreconciled_items(s, proj.id)
            assert unreconciled == []

            summary = await PointsLedgerRepository(s, tenant_id=tid).get_shot_version_credit_totals(
                proj.id, ver_id
            )
            active_cr, settled_cr, released_cr = summary
            assert active_cr == 0
            assert settled_cr > 0
            assert released_cr > 0
            assert after.credits_settled == settled_cr
            assert after.credits_released == released_cr

            events = await VideoStreamEventService(s, tenant_id=tid).list_after(proj.id)
            assert all(e.event_type != EVENT_SHOT_RECONCILE_REQUIRED for e in events)
            failed_events = [e for e in events if e.event_type == EVENT_SHOT_FAILED]
            assert len(failed_events) == 1
            assert failed_events[0].payload["retryable"] is True

        # Retry shot via normal dispatch -> reuses paid video clip (0 video submits) and succeeds.
        async with factory() as s, s.begin():
            bind_session_tenant(s, tid)
            retry_disp = await VideoShotService(s, tenant_id=tid).dispatch_shot_generation(
                proj.id, shot_id
            )
            assert retry_disp.version.clip_storage_path == clip_rel

        with tenant_scope(tid):
            retried = await executor.execute_shot_version(
                proj.id, retry_disp.version.id, tenant_id=tid
            )
        assert retried.status is ShotStatus.SUCCEEDED
        assert len(video_provider.submits) == 0
        assert len(tts_provider.requests) == 1
    finally:
        await engine.dispose()


async def test_facc_r2_001_external_accepted_unreconciled_stays_reconciling_and_advances(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When provider accepted an attempt (external task_id persisted) and poll times out,
    shot MUST stay RECONCILING with an open reconciliation item, and manual reconciliation
    MUST advance it to FAILED and release the frozen credits.
    """

    async def _allow_paid(_op: str) -> None:
        return None

    monkeypatch.setattr(
        "app.application.video_shot_executor.ensure_paid_calls_enabled",
        _allow_paid,
    )

    class _AcceptedTimeoutVideo(_FakeVideoProvider):
        async def submit(self, request: VideoGenerationRequest) -> VideoSubmission:
            self.submits.append(request)
            return VideoSubmission(
                provider=self.provider_label,
                model=request.model,
                task_id="ext-accepted-timeout-1",
                state=VideoTaskState.QUEUED,
            )

    engine = create_async_engine(_db_url(), poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as s, s.begin():
            tid = await _seed_tenant_with_credits(s, credits=5000)
            sb_id, _src, _snap, _fact, _pf = await _seed_storyboard(
                s, tid, shot_count=3, shot_duration=5
            )
            svc = VideoShotService(s, tenant_id=tid)
            proj, shots = await svc.create_project_from_storyboard(
                StoryboardProjectCreateCommand(
                    storyboard_id=sb_id,
                    title="F-ACC-R2-001 true reconcile",
                    brief={
                        "voice_id": "voice-uniform-1",
                        "tts_speed": 1.0,
                        "aspect_ratio": "9:16",
                        "selling_points": ["12 hours insulation"],
                        "usage_scene": "commute",
                        "tone": "warm",
                    },
                    target_duration_seconds=15,
                    skip_script_gate=True,
                )
            )
            disp = await svc.dispatch_shot_generation(proj.id, shots[0].id)

        always_running = _AcceptedTimeoutVideo(stay_running_polls=10)
        with tenant_scope(tid):
            executor = VideoShotExecutor(
                session_factory=factory,
                video_provider=always_running,
                intake=_FakeIntake(),
                probe=_FakeProbe(),
                assembler=_FakeAssembler(),
                journal=DbVideoProjectStepJournal(factory, tenant_id=tid),
                output_root=tmp_path,
                poll_interval_seconds=0.01,
                max_polls=1,
                requeue_on_poll_pending=True,
                tenant_id=tid,
            )
            after = await executor.execute_shot_version(
                proj.id, disp.version.id, tenant_id=tid
            )

        assert after.status is ShotStatus.RECONCILING
        assert after.error_code == "VIDEO_POLL_TIMEOUT"
        assert after.finished_at is None

        async with factory() as s, s.begin():
            bind_session_tenant(s, tid)
            pending = await find_unreconciled_items(s, proj.id)
            assert len(pending) == 1
            att_id = UUID(str(pending[0].attempt_id))

            await VideoProjectReconciliationService(s).reconcile(
                proj.id,
                ReconciliationCommand(
                    attempt_id=att_id,
                    resolution="confirm_not_charged",
                    operator="ops-r2-test",
                    evidence="Verified externally not charged.",
                ),
            )

        async with factory() as s:
            bind_session_tenant(s, tid)
            assert await find_unreconciled_items(s, proj.id) == []
            reconciled_ver = await VideoShotRepository(s, tenant_id=tid).get_shot_version(
                disp.version.id
            )
            assert reconciled_ver is not None
            assert reconciled_ver.status is ShotStatus.FAILED
            active_cr, settled_cr, released_cr = await PointsLedgerRepository(
                s, tenant_id=tid
            ).get_shot_version_credit_totals(proj.id, disp.version.id)
            assert active_cr == 0
            assert settled_cr == 0
            assert released_cr > 0
    finally:
        await engine.dispose()
