"""F-ACC-003 TDD tests: audio-only TTS probe and shot dead-letter reservation release."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.adapters.db.points_ledger_models import PointsLedgerEntryRecord
from app.adapters.db.points_ledger_repository import PointsLedgerRepository
from app.adapters.db.tenant_guard import bind_session_tenant, tenant_scope
from app.adapters.db.video_project_models import VideoProjectOutboxEventRecord
from app.adapters.db.video_project_repository import VideoProjectRepository
from app.adapters.db.video_shot_repository import VideoShotRepository
from app.application.outbox import publish_pending_video_project_outbox
from app.application.video_project_journal import DbVideoProjectStepJournal
from app.application.video_shot_executor import VideoShotExecutor
from app.application.video_shots import ShotCreateInput, VideoShotService
from app.domain.video.budget import BudgetLimits
from app.domain.video.contracts import VideoTaskState
from app.domain.video.projects import FactBindingMode, VideoProject
from app.domain.video.scenes import SceneKey
from app.domain.video.shots import ShotStatus
from app.ports.media_assembly import MediaAssemblyRequest, MediaAssemblyResult
from app.ports.media_intake import DownloadedMedia, MediaProbeError, MediaProbeResult
from app.ports.tts_provider import TtsRequest, TtsResult
from app.ports.video_provider import VideoGenerationRequest, VideoSubmission, VideoTaskStatus
from app.worker.tasks import _dead_letter_and_fail


def _db_url() -> str:
    url = (
        os.environ.get("SV_CONCURRENCY_TEST_DATABASE_URL")
        or os.environ.get("TEST_DATABASE_URL")
        or os.environ.get("REM_DATABASE_URL")
    )
    assert url, "SV_CONCURRENCY_TEST_DATABASE_URL or TEST_DATABASE_URL is required"
    return url


class _FakeVideoProvider:
    provider_label = "fake_video"

    def __init__(self) -> None:
        self._n = 0

    async def submit(self, request: VideoGenerationRequest) -> VideoSubmission:
        self._n += 1
        return VideoSubmission(
            provider="tokenhub",
            model=request.model,
            task_id=f"vid-{self._n}-{uuid4().hex[:6]}",
            state=VideoTaskState.RUNNING,
        )

    async def get_status(self, submission: VideoSubmission) -> VideoTaskStatus:
        return VideoTaskStatus(
            task_id=submission.task_id,
            state=VideoTaskState.SUCCEEDED,
            output_url=f"https://example.invalid/{submission.task_id}.mp4",
        )


class _FakeTtsProvider:
    provider_label = "tencent_mps"

    async def synthesize(self, request: TtsRequest) -> TtsResult:
        return TtsResult(
            provider="tencent_mps",
            model=request.model,
            audio=b"ID3" + request.text.encode("utf-8") + b"\x00" * 32,
            mime_type="audio/mpeg",
            duration_seconds=2.2,
        )


class _FakeIntake:
    async def download(self, url: str, destination_dir: Path) -> DownloadedMedia:
        destination_dir.mkdir(parents=True, exist_ok=True)
        path = destination_dir / "dl.mp4"
        data = f"fake-mp4:{url}".encode()
        path.write_bytes(data)
        return DownloadedMedia(
            path=path,
            sha256=hashlib.sha256(data).hexdigest(),
            size_bytes=len(data),
            mime_type="video/mp4",
        )


class _StrictStreamProbe:
    """Enforces video-only probe on video files and audio-only probe on audio files."""

    def __init__(self) -> None:
        self.video_calls: list[str] = []
        self.audio_calls: list[str] = []

    async def probe(self, media: DownloadedMedia) -> MediaProbeResult:
        self.video_calls.append(media.path.name)
        if media.mime_type.startswith("audio/") or media.path.suffix in {".mp3", ".wav", ".opus"}:
            raise MediaProbeError("The downloaded file has no video stream.")
        return MediaProbeResult(
            duration_seconds=5.0, width=720, height=1280, video_codec="h264", has_audio=False
        )

    async def probe_audio(self, media: DownloadedMedia) -> MediaProbeResult:
        self.audio_calls.append(media.path.name)
        if not (media.mime_type.startswith("audio/") or media.path.suffix in {".mp3", ".wav", ".opus"}):
            raise MediaProbeError("The downloaded file has no audio stream.")
        return MediaProbeResult(
            duration_seconds=2.2, width=None, height=None, video_codec=None, has_audio=True
        )


class _FakeAssembler:
    async def compose(self, request: MediaAssemblyRequest) -> MediaAssemblyResult:
        data = b"fake-final-mp4"
        request.output_path.parent.mkdir(parents=True, exist_ok=True)
        request.output_path.write_bytes(data)
        return MediaAssemblyResult(
            path=request.output_path,
            sha256=hashlib.sha256(data).hexdigest(),
            duration_seconds=15.0,
            width=720,
            height=1280,
            has_audio=True,
        )


async def _seed_tenant_and_project_with_voiceover_shots(
    factory: async_sessionmaker[AsyncSession],
    *,
    credits: int = 5000,
    shot_count: int = 3,
) -> tuple[UUID, UUID, list[UUID]]:
    tid = uuid4()
    async with factory() as session, session.begin():
        await session.execute(
            text(
                "INSERT INTO tenants (id, kind, name, status) "
                "VALUES (:id, 'organization', :name, 'active')"
            ),
            {"id": tid, "name": f"FFIXB-003-{tid.hex[:6]}"},
        )
        bind_session_tenant(session, tid)
        await PointsLedgerRepository(session, tenant_id=tid).set_tenant_synthetic_credit_limit(
            credits
        )
        target_dur = 15 if shot_count <= 3 else 30
        project = VideoProject.create(
            scene=SceneKey.FAST_MODE,
            title="Voiceover 3-shot test",
            brief={"prompt": "test", "aspect_ratio": "9:16", "duration_seconds": target_dur},
            fact_binding_mode=FactBindingMode.EXEMPT,
            target_duration_seconds=target_dur,
            sell_price_card_version="sell-provisional-v1",
        )
        await VideoProjectRepository(session, tenant_id=tid).add(project)
        svc = VideoShotService(session, tenant_id=tid)
        shot_ids: list[UUID] = []
        for idx in range(1, shot_count + 1):
            shot = await svc.create_shot(
                project.id,
                ShotCreateInput(
                    visual_prompt=f"Shot {idx} product showcase",
                    voiceover_text=f"这是第{idx}镜口播文案",
                    caption_text=f"第{idx}镜",
                    duration_seconds=5,
                ),
            )
            shot_ids.append(shot.id)
    return tid, project.id, shot_ids


async def _active_holds(
    factory: async_sessionmaker[AsyncSession], tid: UUID, project_id: UUID
) -> int:
    async with factory() as session:
        bind_session_tenant(session, tid)
        summary = await PointsLedgerRepository(session, tenant_id=tid).get_project_summary(
            project_id
        )
        return int(summary.credits_reserved_active)


async def _tenant_available(factory: async_sessionmaker[AsyncSession], tid: UUID) -> int:
    async with factory() as session:
        bind_session_tenant(session, tid)
        bal = await PointsLedgerRepository(session, tenant_id=tid).get_tenant_balance_breakdown()
        return int(bal.available_credits)


async def test_three_voiceover_shots_succeed_using_probe_audio(tmp_path: Path) -> None:
    engine = create_async_engine(_db_url(), poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        tid, project_id, _shot_ids = await _seed_tenant_and_project_with_voiceover_shots(factory)
        with tenant_scope(tid):
            async with factory() as session, session.begin():
                dispatched = (
                    await VideoShotService(
                        session, tenant_id=tid
                    ).dispatch_generate_all_shots_with_queue(
                        project_id, enqueue_overflow=False
                    )
                ).dispatched
            assert len(dispatched) == 3

            probe = _StrictStreamProbe()
            executor = VideoShotExecutor(
                session_factory=factory,
                video_provider=_FakeVideoProvider(),
                tts_provider=_FakeTtsProvider(),
                default_voice_id="voice-demo-01",
                intake=_FakeIntake(),
                probe=probe,  # type: ignore[arg-type]
                assembler=_FakeAssembler(),
                journal=DbVideoProjectStepJournal(factory),
                output_root=tmp_path,
                budget_limits=BudgetLimits(
                    max_video_seconds=100,
                    max_paid_submits=20,
                    max_tts_characters=5000,
                ),
                requeue_on_poll_pending=False,
                tenant_id=tid,
            )
            for item in dispatched:
                ver = await executor.execute_shot_version(
                    project_id, item.version.id, tenant_id=tid
                )
                assert ver.status is ShotStatus.SUCCEEDED, f"error={ver.error_code}:{ver.error_detail}"
                assert ver.tts_storage_path is not None
                assert ver.tts_duration_seconds == pytest.approx(2.2, abs=0.05)

            assert len(probe.audio_calls) == 3
            assert all(name.startswith("voiceover.") for name in probe.audio_calls)
            assert await _active_holds(factory, tid, project_id) == 0
    finally:
        await engine.dispose()


async def test_worker_dead_letter_marks_shot_failed_and_releases_all_reservations(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.worker import tasks as worker_tasks

    db_url = _db_url()
    monkeypatch.setattr(worker_tasks.settings, "database_url", db_url)
    engine = create_async_engine(db_url, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        tid, project_id, shot_ids = await _seed_tenant_and_project_with_voiceover_shots(
            factory, credits=1000, shot_count=1
        )
        initial_available = await _tenant_available(factory, tid)
        with tenant_scope(tid):
            async with factory() as session, session.begin():
                res = await VideoShotService(
                    session, tenant_id=tid
                ).dispatch_shot_generation(project_id, shot_ids[0])
                ver_id = res.version.id

            # Reserve a TTS credit hold tied to this shot version to simulate mid-flight crash.
            journal = DbVideoProjectStepJournal(factory)
            reservation = await journal.reserve_tts_submit(
                project_id=project_id,
                step_key="tts_audio",
                input_digest="a" * 64,
                idempotency_key=f"ffixb-dl-{uuid4().hex[:12]}",
                provider="tencent_mps",
                model="tts-l1-v3",
                tts_characters=10,
                limits=BudgetLimits(max_tts_characters=5000, max_paid_submits=20),
                shot_id=shot_ids[0],
                shot_version_id=ver_id,
            )
            assert reservation.kind == "proceed"
            assert await _active_holds(factory, tid, project_id) > 0
            assert await _tenant_available(factory, tid) < initial_available

            await _dead_letter_and_fail(
                task_name="app.worker.tasks.run_video_project_step",
                entity_type="video_project",
                entity_id=project_id,
                shot_version_id=ver_id,  # type: ignore[call-arg]
                celery_task_id="celery-test-dl-1",
                retries=3,
                error_code="STEP_EXECUTION_FAILED",
                error_detail="MediaProbeError: simulated post-submit crash",
            )

            async with factory() as session:
                bind_session_tenant(session, tid)
                s_repo = VideoShotRepository(session, tenant_id=tid)
                ver = await s_repo.get_shot_version(ver_id)
                shot = await s_repo.get_shot(project_id, shot_ids[0])
                assert ver is not None and ver.status is ShotStatus.FAILED
                assert shot is not None and shot.status is ShotStatus.FAILED
                assert ver.credits_released > 0

            assert await _active_holds(factory, tid, project_id) == 0
            assert await _tenant_available(factory, tid) == initial_available
    finally:
        await engine.dispose()


async def test_outbox_dead_letter_marks_shot_failed_and_releases_open_reservation() -> None:
    engine = create_async_engine(_db_url(), poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        tid, project_id, shot_ids = await _seed_tenant_and_project_with_voiceover_shots(
            factory, credits=1000, shot_count=1
        )
        initial_available = await _tenant_available(factory, tid)
        with tenant_scope(tid):
            async with factory() as session, session.begin():
                res = await VideoShotService(
                    session, tenant_id=tid
                ).dispatch_shot_generation(project_id, shot_ids[0])
                ver_id = res.version.id
                outbox_id = res.outbox_id

            journal = DbVideoProjectStepJournal(factory)
            reservation = await journal.reserve_tts_submit(
                project_id=project_id,
                step_key="tts_audio",
                input_digest="b" * 64,
                idempotency_key=f"ffixb-ob-{uuid4().hex[:12]}",
                provider="tencent_mps",
                model="tts-l1-v3",
                tts_characters=10,
                limits=BudgetLimits(max_tts_characters=5000, max_paid_submits=20),
                shot_id=shot_ids[0],
                shot_version_id=ver_id,
            )
            assert reservation.kind == "proceed"
            assert await _active_holds(factory, tid, project_id) > 0

            # Force outbox entry past max_delivery_attempts (keep immutable delivery_cycle_started_at).
            async with factory() as session, session.begin():
                bind_session_tenant(session, tid)
                row = await session.get(VideoProjectOutboxEventRecord, outbox_id)
                assert row is not None
                row.delivery_attempt_count = 10
                await session.flush()

            async with factory() as session:
                bind_session_tenant(session, tid)
                pub = await publish_pending_video_project_outbox(
                    session,
                    lambda *_a, **_kw: None,
                    outbox_id=outbox_id,
                    max_delivery_attempts=3,
                )
            assert pub.dead_lettered == 1

            async with factory() as session:
                bind_session_tenant(session, tid)
                s_repo = VideoShotRepository(session, tenant_id=tid)
                ver = await s_repo.get_shot_version(ver_id)
                shot = await s_repo.get_shot(project_id, shot_ids[0])
                assert ver is not None and ver.status is ShotStatus.FAILED
                assert shot is not None and shot.status is ShotStatus.FAILED
                entries = list(
                    (
                        await session.scalars(
                            select(PointsLedgerEntryRecord).where(
                                PointsLedgerEntryRecord.tenant_id == tid,
                                PointsLedgerEntryRecord.project_id == project_id,
                            )
                        )
                    ).all()
                )
                assert any(e.entry_type == "release" for e in entries)

            assert await _active_holds(factory, tid, project_id) == 0
            assert await _tenant_available(factory, tid) == initial_available
    finally:
        await engine.dispose()


async def test_dead_letter_after_video_settled_preserves_video_charge_and_releases_tts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.worker import tasks as worker_tasks

    db_url = _db_url()
    monkeypatch.setattr(worker_tasks.settings, "database_url", db_url)
    engine = create_async_engine(db_url, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        tid, project_id, shot_ids = await _seed_tenant_and_project_with_voiceover_shots(
            factory, credits=1000, shot_count=1
        )
        initial_available = await _tenant_available(factory, tid)
        with tenant_scope(tid):
            async with factory() as session, session.begin():
                res = await VideoShotService(
                    session, tenant_id=tid
                ).dispatch_shot_generation(project_id, shot_ids[0])
                ver_id = res.version.id

            journal = DbVideoProjectStepJournal(factory)
            # 1. Video reserves & settles 125 cr (attempt row stays status='accepted').
            vid_resv = await journal.reserve_video_submit(
                project_id,
                "seedance_clips",
                input_digest="c" * 64,
                idempotency_key=f"ffixb-vid-{uuid4().hex[:12]}",
                provider="tokenhub",
                model="pixverse-video-c1",
                duration_seconds=5.0,
                resolution="720p",
                limits=BudgetLimits(max_video_seconds=100, max_paid_submits=20),
                shot_id=shot_ids[0],
                shot_version_id=ver_id,
            )
            assert vid_resv.attempt_id is not None
            await journal.mark_submit_accepted(vid_resv.attempt_id, external_task_id="vid-settled-1")
            vid_receipt = await journal.mark_submit_succeeded(
                vid_resv.attempt_id,
                actual_units={"seconds": 5.0},
                resolution="720p",
            )
            vid_settled = int((vid_receipt or {}).get("credits") or 0)
            assert vid_settled > 0

            # 2. TTS reserves 4 cr and crashes/dead-letters before settling.
            tts_resv = await journal.reserve_tts_submit(
                project_id=project_id,
                step_key="tts_audio",
                input_digest="d" * 64,
                idempotency_key=f"ffixb-tts-{uuid4().hex[:12]}",
                provider="tencent_mps",
                model="tts-l1-v3",
                tts_characters=10,
                limits=BudgetLimits(max_tts_characters=5000, max_paid_submits=20),
                shot_id=shot_ids[0],
                shot_version_id=ver_id,
            )
            assert tts_resv.attempt_id is not None
            assert await _active_holds(factory, tid, project_id) > 0

            await _dead_letter_and_fail(
                task_name="app.worker.tasks.run_video_project_step",
                entity_type="video_project",
                entity_id=project_id,
                shot_version_id=ver_id,
                celery_task_id="celery-test-dl-after-vid",
                retries=3,
                error_code="STEP_EXECUTION_FAILED",
                error_detail="MediaProbeError: simulated TTS probe crash after video settled",
            )

            async with factory() as session:
                bind_session_tenant(session, tid)
                s_repo = VideoShotRepository(session, tenant_id=tid)
                ver = await s_repo.get_shot_version(ver_id)
                shot = await s_repo.get_shot(project_id, shot_ids[0])
                assert ver is not None and ver.status is ShotStatus.FAILED
                assert shot is not None and shot.status is ShotStatus.FAILED
                assert ver.credits_settled == vid_settled
                assert ver.credits_released > 0

            assert await _active_holds(factory, tid, project_id) == 0
            assert await _tenant_available(factory, tid) == initial_available - vid_settled
    finally:
        await engine.dispose()
