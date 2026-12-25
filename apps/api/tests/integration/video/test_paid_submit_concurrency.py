import asyncio
import os
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

from app.adapters.db.session import get_db_session
from app.adapters.db.video_project_repository import VideoProjectRepository
from app.adapters.providers.fallback_video import FallbackVideoProvider
from app.application.video_project_executor import (
    VideoProjectStepExecutor,
    compute_tts_input_digest,
)
from app.application.video_project_journal import DbVideoProjectStepJournal
from app.application.video_project_reconciliation import (
    ReconciliationAlreadyResolved,
    ReconciliationCommand,
    VideoProjectReconciliationService,
)
from app.application.video_projects import VideoProjectWorker
from app.domain.video.budget import BudgetLimits, usage_from_events
from app.domain.video.contracts import VideoTaskState
from app.domain.video.projects import (
    VideoProject,
    VideoProjectStatus,
    VideoProjectStep,
    VideoStepStatus,
)
from app.domain.video.scenes import SceneKey, StepKey
from app.main import create_app
from app.ports.image_provider import (
    ImageGenerationItem,
    ImageGenerationRequest,
    ImageGenerationResult,
    ImageSubmission,
)
from app.ports.media_intake import DownloadedMedia, MediaProbeResult
from app.ports.tts_provider import TtsProviderUnavailable, TtsRequest, TtsResult
from app.ports.video_project_journal import JournalSubmitBlocked
from app.ports.video_provider import (
    VideoGenerationRequest,
    VideoProviderUnavailable,
    VideoSubmission,
    VideoTaskStatus,
)
from app.settings import settings


def _concurrency_db_url() -> str:
    url = os.getenv("SV_CONCURRENCY_TEST_DATABASE_URL") or os.getenv("TEST_DATABASE_URL")
    assert url is not None, (
        "SV_CONCURRENCY_TEST_DATABASE_URL or TEST_DATABASE_URL is required; "
        "concurrency tests must not be skipped."
    )
    return url


@pytest.fixture
async def conc_engine() -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(_concurrency_db_url(), poolclass=NullPool)
    try:
        yield engine
    finally:
        await engine.dispose()


@pytest.fixture
def conc_factory(conc_engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(bind=conc_engine, expire_on_commit=False)


class _SlowVideoProvider:
    provider_label = "tokenhub"

    def __init__(self, *, fail_unknown: bool = False) -> None:
        self.submit_calls = 0
        self.status_calls = 0
        self.fail_unknown = fail_unknown

    async def submit(self, request: VideoGenerationRequest) -> VideoSubmission:
        self.submit_calls += 1
        await asyncio.sleep(0.05)
        if self.fail_unknown:
            raise VideoProviderUnavailable("timeout", submit_outcome="unknown")
        return VideoSubmission(
            provider=self.provider_label,
            model=request.model,
            task_id=f"vid-task-{self.submit_calls}",
            state=VideoTaskState.QUEUED,
        )

    async def get_status(self, submission: VideoSubmission) -> VideoTaskStatus:
        self.status_calls += 1
        return VideoTaskStatus(
            task_id=submission.task_id,
            state=VideoTaskState.SUCCEEDED,
            output_url="https://example.test/clip.mp4",
            provider_status="succeeded",
        )


class _SlowImageTaskProvider:
    provider_label = "tencent_vod_aigc"

    def __init__(self) -> None:
        self.submit_calls = 0
        self.complete_calls = 0

    async def submit(self, request: ImageGenerationRequest) -> ImageSubmission:
        self.submit_calls += 1
        await asyncio.sleep(0.05)
        return ImageSubmission(
            provider=self.provider_label,
            model=request.model,
            task_id=f"img-task-{self.submit_calls}",
        )

    async def complete(
        self,
        submission: ImageSubmission,
        request: ImageGenerationRequest,
    ) -> ImageGenerationResult:
        self.complete_calls += 1
        return ImageGenerationResult(
            model=request.model,
            images=[ImageGenerationItem(b64_json="iVBORw0KGgo=")],
            provider_task_id=submission.task_id,
        )


class _SlowTtsProvider:
    provider_label = "tencent_mps"

    def __init__(self, *, fail_unknown: bool = False) -> None:
        self.calls = 0
        self.fail_unknown = fail_unknown

    async def synthesize(self, request: TtsRequest) -> TtsResult:
        self.calls += 1
        await asyncio.sleep(0.05)
        if self.fail_unknown:
            raise TtsProviderUnavailable("audio download failed", submit_outcome="unknown")
        return TtsResult(
            model=request.model,
            audio=b"fake-mp3-audio",
            mime_type="audio/mpeg",
            duration_seconds=1.2,
        )


class _FakeIntake:
    async def download(self, _url: str, destination_dir: Path) -> DownloadedMedia:
        destination_dir.mkdir(parents=True, exist_ok=True)
        path = destination_dir / "raw.mp4"
        path.write_bytes(b"mp4-bytes")
        return DownloadedMedia(
            path=path,
            sha256="a" * 64,
            size_bytes=9,
            mime_type="video/mp4",
        )


class _FakeProbe:
    async def probe(self, _media: DownloadedMedia) -> MediaProbeResult:
        return MediaProbeResult(
            duration_seconds=5.0,
            width=720,
            height=1280,
            video_codec="h264",
            has_audio=False,
        )


class _NoopTextProvider:
    async def generate(self, request: object) -> object:
        raise AssertionError("text provider should not be called")


class _NoopAssembler:
    async def compose(self, request: object) -> object:
        raise AssertionError("assembler should not be called")


def _make_project(
    step_key: StepKey,
    *,
    scene: SceneKey = SceneKey.FAST_MODE,
    brief: dict[str, object] | None = None,
    status: VideoProjectStatus = VideoProjectStatus.RUNNING,
    step_status: VideoStepStatus = VideoStepStatus.RUNNING,
    error_code: str | None = None,
) -> VideoProject:
    now = datetime.now(UTC)
    return VideoProject(
        id=uuid4(),
        scene=scene,
        title="Concurrency test",
        brief=brief
        or {
            "prompt": "A bottle on a counter",
            "duration_seconds": 5,
            "resolution": "720p",
            "aspect_ratio": "9:16",
            "voiceover": "Practical bottle warmer for nights.",
            "voice_id": "voice-1",
        },
        status=status,
        steps=(
            VideoProjectStep(
                key=step_key,
                label=step_key.value,
                gate_after=None,
                status=step_status,
                error_code=error_code,
            ),
        ),
        current_step_index=0,
        revision=1,
        created_at=now,
        updated_at=now,
    )


async def _insert_project(
    factory: async_sessionmaker[AsyncSession],
    project: VideoProject,
) -> None:
    async with factory() as session, session.begin():
        await VideoProjectRepository(session).add(project)


_TEST_ACCESS_TOKEN = "test-access-token"


@pytest.fixture(autouse=True)
def _access_guard_token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "environment", "test")
    monkeypatch.setattr(settings, "break_glass_access_enabled", True)
    monkeypatch.setattr(
        settings,
        "identity_hash_key",
        SecretStr("conc-test-identity-hash-key-32bytes!"),
    )
    monkeypatch.setattr(settings, "access_token", SecretStr(_TEST_ACCESS_TOKEN))
    monkeypatch.setattr(settings, "access_token_previous", None)


async def _api_client(
    factory: async_sessionmaker[AsyncSession],
) -> AsyncClient:
    app = create_app()

    async def override_session() -> AsyncIterator[AsyncSession]:
        async with factory() as session:
            yield session

    app.dependency_overrides[get_db_session] = override_session
    return AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
        headers={"X-Access-Token": _TEST_ACCESS_TOKEN},
    )


def _executor(
    tmp_path: Path,
    factory: async_sessionmaker[AsyncSession],
    *,
    video_provider: object | None = None,
    image_task_provider: object | None = None,
    tts_provider: object | None = None,
) -> VideoProjectStepExecutor:
    return VideoProjectStepExecutor(
        text_provider=_NoopTextProvider(),  # type: ignore[arg-type]
        video_provider=video_provider or _SlowVideoProvider(),  # type: ignore[arg-type]
        intake=_FakeIntake(),
        probe=_FakeProbe(),
        assembler=_NoopAssembler(),  # type: ignore[arg-type]
        image_task_provider=image_task_provider,  # type: ignore[arg-type]
        tts_provider=tts_provider,  # type: ignore[arg-type]
        default_voice_id="voice-1",
        output_root=tmp_path,
        journal=DbVideoProjectStepJournal(factory),
        budget_limits=BudgetLimits(
            max_images=4,
            max_video_seconds=30.0,
            max_tts_characters=2000,
            max_paid_submits=6,
        ),
        poll_interval_seconds=0.001,
        max_polls=2,
    )


async def test_10_concurrent_video_workers_submit_once(
    conc_factory: async_sessionmaker[AsyncSession],
    tmp_path: Path,
) -> None:
    project = _make_project(StepKey.SEEDANCE_CLIPS)
    await _insert_project(conc_factory, project)
    provider = _SlowVideoProvider()
    worker = VideoProjectWorker(
        conc_factory,
        _executor(tmp_path, conc_factory, video_provider=provider),
    )
    barrier = asyncio.Barrier(10)

    async def run() -> VideoProject:
        await barrier.wait()
        return await worker.execute_current(project.id)

    await asyncio.gather(*(run() for _ in range(10)))
    assert provider.submit_calls == 1


async def test_10_concurrent_direct_reserve_video_submit_allows_exactly_one(
    conc_factory: async_sessionmaker[AsyncSession],
) -> None:
    project = _make_project(StepKey.SEEDANCE_CLIPS)
    await _insert_project(conc_factory, project)
    journal = DbVideoProjectStepJournal(conc_factory)
    barrier = asyncio.Barrier(10)

    async def reserve(idx: int) -> str:
        await barrier.wait()
        try:
            await journal.reserve_video_submit(
                project.id,
                StepKey.SEEDANCE_CLIPS.value,
                input_digest="a" * 64,
                idempotency_key=f"direct-{idx}",
                provider="tokenhub",
                model="pixverse-video-c1",
                duration_seconds=5.0,
                limits=BudgetLimits(max_video_seconds=30.0, max_paid_submits=6),
            )
            return "ok"
        except JournalSubmitBlocked:
            return "blocked"

    results = await asyncio.gather(*(reserve(i) for i in range(10)))
    assert results.count("ok") == 1
    assert results.count("blocked") == 9


async def test_10_concurrent_image_workers_submit_once(
    conc_factory: async_sessionmaker[AsyncSession],
    tmp_path: Path,
) -> None:
    project = _make_project(StepKey.KEYFRAME_IMAGES, scene=SceneKey.S1_PRODUCT_DIRECT)
    await _insert_project(conc_factory, project)
    provider = _SlowImageTaskProvider()
    worker = VideoProjectWorker(
        conc_factory,
        _executor(tmp_path, conc_factory, image_task_provider=provider),
    )
    barrier = asyncio.Barrier(10)

    async def run() -> VideoProject:
        await barrier.wait()
        return await worker.execute_current(project.id)

    await asyncio.gather(*(run() for _ in range(10)))
    assert provider.submit_calls == 1


async def test_10_concurrent_tts_workers_synthesize_once(
    conc_factory: async_sessionmaker[AsyncSession],
    tmp_path: Path,
) -> None:
    project = _make_project(StepKey.TTS_AUDIO, scene=SceneKey.S1_PRODUCT_DIRECT)
    await _insert_project(conc_factory, project)
    provider = _SlowTtsProvider()
    worker = VideoProjectWorker(
        conc_factory,
        _executor(tmp_path, conc_factory, tts_provider=provider),
    )
    barrier = asyncio.Barrier(10)

    async def run() -> VideoProject:
        await barrier.wait()
        return await worker.execute_current(project.id)

    await asyncio.gather(*(run() for _ in range(10)))
    assert provider.calls == 1


async def test_10_concurrent_reconciliations_resolve_once(
    conc_factory: async_sessionmaker[AsyncSession],
    conc_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    project = _make_project(StepKey.SEEDANCE_CLIPS)
    await _insert_project(conc_factory, project)
    provider = _SlowVideoProvider(fail_unknown=True)
    worker = VideoProjectWorker(
        conc_factory,
        _executor(tmp_path, conc_factory, video_provider=provider),
    )
    failed = await worker.execute_current(project.id)
    assert failed.current_step is not None
    assert failed.current_step.error_code == "VIDEO_SUBMIT_UNRECONCILED"

    async with conc_factory() as session:
        state = await VideoProjectReconciliationService(session).list_state(project.id)
    assert len(state.pending) == 1
    attempt_id = state.pending[0].attempt_id
    assert attempt_id is not None

    barrier = asyncio.Barrier(10)

    async def reconcile(idx: int) -> str:
        await barrier.wait()
        try:
            async with conc_factory() as session, session.begin():
                await VideoProjectReconciliationService(session).reconcile(
                    project.id,
                    ReconciliationCommand(
                        attempt_id=attempt_id,
                        resolution="confirm_not_charged",
                        operator=f"ops-{idx}",
                        evidence="Checked provider console",
                        idempotency_key=f"conc-key-{idx}",
                    ),
                )
            return "ok"
        except ReconciliationAlreadyResolved:
            return "conflict"

    results = await asyncio.gather(*(reconcile(i) for i in range(10)))
    assert results.count("ok") == 1
    assert results.count("conflict") == 9

    async with conc_engine.connect() as conn:
        count = await conn.scalar(
            text("SELECT count(*) FROM video_project_reconciliations WHERE project_id = :pid"),
            {"pid": project.id},
        )
    assert count == 1


async def test_unknown_video_blocks_fallback_retry_and_reconciles_attach_and_credit_back(
    conc_factory: async_sessionmaker[AsyncSession],
    tmp_path: Path,
) -> None:
    # 1. Unknown video submit triggers 0 backup calls and blocks retry-failed.
    project = _make_project(StepKey.SEEDANCE_CLIPS)
    await _insert_project(conc_factory, project)
    primary = _SlowVideoProvider(fail_unknown=True)
    backup = _SlowVideoProvider()
    fallback_provider = FallbackVideoProvider(
        [(primary, "pixverse-video-c1"), (backup, "minimax-video-h3")]
    )
    worker = VideoProjectWorker(
        conc_factory,
        _executor(tmp_path, conc_factory, video_provider=fallback_provider),
    )
    failed = await worker.execute_current(project.id)
    assert primary.submit_calls == 1
    assert backup.submit_calls == 0
    assert failed.current_step is not None
    assert failed.current_step.error_code == "VIDEO_SUBMIT_UNRECONCILED"

    async with await _api_client(conc_factory) as client:
        retry_res = await client.post(f"/api/v1/video-projects/{project.id}/retry-failed")
        assert retry_res.status_code == 409
        assert retry_res.json()["code"] == "VIDEO_SUBMIT_UNRECONCILED"

        list_res = await client.get(f"/api/v1/video-projects/{project.id}/reconciliations")
        assert list_res.status_code == 200
        attempt_id = list_res.json()["pending"][0]["attempt_id"]

        # 2. attach_task_id + idempotent replay + conflict + redaction.
        rec_payload = {
            "attempt_id": attempt_id,
            "resolution": "attach_task_id",
            "external_task_id": "secret-kling-task-42",
            "operator": "ops-alice",
            "evidence": "Found task in TokenHub dashboard",
        }
        rec1 = await client.post(
            f"/api/v1/video-projects/{project.id}/reconciliations",
            headers={"Idempotency-Key": "attach-key-1"},
            json=rec_payload,
        )
        assert rec1.status_code == 200
        assert rec1.json()["has_external_task_id"] is True
        assert "secret-kling-task-42" not in rec1.text

        replay = await client.post(
            f"/api/v1/video-projects/{project.id}/reconciliations",
            headers={"Idempotency-Key": "attach-key-1"},
            json=rec_payload,
        )
        assert replay.status_code == 200
        assert replay.json()["id"] == rec1.json()["id"]

        conflict = await client.post(
            f"/api/v1/video-projects/{project.id}/reconciliations",
            headers={"Idempotency-Key": "attach-key-1"},
            json={**rec_payload, "evidence": "Different evidence"},
        )
        assert conflict.status_code == 409
        assert conflict.json()["code"] == "IDEMPOTENCY_CONFLICT"

        listed_after = await client.get(f"/api/v1/video-projects/{project.id}/reconciliations")
        assert "secret-kling-task-42" not in listed_after.text
        assert listed_after.json()["pending"] == []

        # reconcile() atomically transitions the failed project back to RUNNING/PENDING.
        after_rec = await client.get(f"/api/v1/video-projects/{project.id}")
        assert after_rec.status_code == 200
        assert after_rec.json()["status"] == "running"
        assert after_rec.json()["steps"][0]["status"] == "pending"
        retry_redundant = await client.post(f"/api/v1/video-projects/{project.id}/retry-failed")
        assert retry_redundant.status_code == 409
        assert retry_redundant.json()["code"] == "INVALID_VIDEO_PROJECT_TRANSITION"

    # Mark step running (matches run-next contract) and resume polling with 0 new submits.
    async with conc_factory() as session, session.begin():
        repo = VideoProjectRepository(session)
        cur = await repo.get_for_update(project.id)
        assert cur is not None
        await repo.save(cur.start_current_step())
    resume_provider = _SlowVideoProvider()
    resumed = await VideoProjectWorker(
        conc_factory,
        _executor(tmp_path, conc_factory, video_provider=resume_provider),
    ).execute_current(project.id)
    assert resumed.status is VideoProjectStatus.COMPLETED
    assert resume_provider.submit_calls == 0
    assert resume_provider.status_calls == 1

    # 3. confirm_not_charged credits back 1 paid_submit and allows resubmit once.
    p2 = _make_project(StepKey.SEEDANCE_CLIPS)
    await _insert_project(conc_factory, p2)
    fail_p2 = _SlowVideoProvider(fail_unknown=True)
    await VideoProjectWorker(
        conc_factory,
        _executor(tmp_path, conc_factory, video_provider=fail_p2),
    ).execute_current(p2.id)

    async with await _api_client(conc_factory) as client:
        pend = await client.get(f"/api/v1/video-projects/{p2.id}/reconciliations")
        att2 = pend.json()["pending"][0]["attempt_id"]
        rec2 = await client.post(
            f"/api/v1/video-projects/{p2.id}/reconciliations",
            headers={"Idempotency-Key": "not-charged-key-1"},
            json={
                "attempt_id": att2,
                "resolution": "confirm_not_charged",
                "operator": "ops-bob",
                "evidence": "Provider billing shows zero charge",
            },
        )
        assert rec2.status_code == 200
        async with conc_factory() as session:
            events = await VideoProjectRepository(session).list_budget_events(p2.id)
        assert (
            usage_from_events([(event.event_type, event.payload) for event in events]).paid_submits
            == 0
        )

        after_rec2 = await client.get(f"/api/v1/video-projects/{p2.id}")
        assert after_rec2.status_code == 200
        assert after_rec2.json()["status"] == "running"
        assert after_rec2.json()["steps"][0]["status"] == "pending"

    async with conc_factory() as session, session.begin():
        repo = VideoProjectRepository(session)
        cur2 = await repo.get_for_update(p2.id)
        assert cur2 is not None
        await repo.save(cur2.start_current_step())
    ok_p2 = _SlowVideoProvider()
    done_p2 = await VideoProjectWorker(
        conc_factory,
        _executor(tmp_path, conc_factory, video_provider=ok_p2),
    ).execute_current(p2.id)
    assert done_p2.status is VideoProjectStatus.COMPLETED
    assert ok_p2.submit_calls == 1


async def test_retry_failed_blocks_image_and_tts_unreconciled_and_allows_changed_tts(
    conc_factory: async_sessionmaker[AsyncSession],
    tmp_path: Path,
) -> None:
    # Image unreconciled blocks retry-failed.
    img_project = _make_project(StepKey.KEYFRAME_IMAGES, scene=SceneKey.S1_PRODUCT_DIRECT)
    await _insert_project(conc_factory, img_project)
    async with conc_factory() as session, session.begin():
        repo = VideoProjectRepository(session)
        failed_img = img_project.fail_current_step(
            error_code="IMAGE_SUBMIT_UNRECONCILED",
            error_message="unknown",
        )
        await repo.save(failed_img)
    journal = DbVideoProjectStepJournal(conc_factory)
    await journal.reserve_image_submit(
        img_project.id,
        StepKey.KEYFRAME_IMAGES.value,
        input_digest="b" * 64,
        idempotency_key="img-unrec-1",
        provider="tencent_vod_aigc",
        model="OG:image2_high",
        image_count=1,
        limits=BudgetLimits(max_images=4, max_paid_submits=6),
    )

    # TTS unreconciled blocks same digest, allows changed voice_id.
    tts_project = _make_project(StepKey.TTS_AUDIO, scene=SceneKey.S1_PRODUCT_DIRECT)
    await _insert_project(conc_factory, tts_project)
    tts_unknown = _SlowTtsProvider(fail_unknown=True)
    tts_failed = await VideoProjectWorker(
        conc_factory,
        _executor(tmp_path, conc_factory, tts_provider=tts_unknown),
    ).execute_current(tts_project.id)
    assert tts_failed.current_step is not None
    assert tts_failed.current_step.error_code == "TTS_SUBMIT_UNRECONCILED"

    async with await _api_client(conc_factory) as client:
        img_retry = await client.post(f"/api/v1/video-projects/{img_project.id}/retry-failed")
        assert img_retry.status_code == 409
        assert img_retry.json()["code"] == "IMAGE_SUBMIT_UNRECONCILED"

        tts_retry = await client.post(f"/api/v1/video-projects/{tts_project.id}/retry-failed")
        assert tts_retry.status_code == 409
        assert tts_retry.json()["code"] == "TTS_SUBMIT_UNRECONCILED"

    # Changing voice_id yields a new input_digest and succeeds without conflict.
    changed_tts = VideoProject(
        id=tts_project.id,
        scene=tts_project.scene,
        title=tts_project.title,
        brief={**tts_project.brief, "voice_id": "voice-2"},
        status=VideoProjectStatus.FAILED,
        steps=tts_failed.steps,
        current_step_index=0,
        revision=tts_failed.revision + 1,
        created_at=tts_failed.created_at,
        updated_at=datetime.now(UTC),
    )
    assert compute_tts_input_digest(changed_tts, default_voice_id="voice-1") != (
        compute_tts_input_digest(tts_project, default_voice_id="voice-1")
    )
    async with conc_factory() as session, session.begin():
        await VideoProjectRepository(session).save(changed_tts)

    async with await _api_client(conc_factory) as client:
        tts_retry_changed = await client.post(
            f"/api/v1/video-projects/{tts_project.id}/retry-failed"
        )
        assert tts_retry_changed.status_code == 200

    async with conc_factory() as session, session.begin():
        repo = VideoProjectRepository(session)
        cur_tts = await repo.get_for_update(tts_project.id)
        assert cur_tts is not None
        await repo.save(cur_tts.start_current_step())
    tts_ok = _SlowTtsProvider()
    done_tts = await VideoProjectWorker(
        conc_factory,
        _executor(tmp_path, conc_factory, tts_provider=tts_ok),
    ).execute_current(tts_project.id)
    assert done_tts.status is VideoProjectStatus.COMPLETED
    assert tts_ok.calls == 1
