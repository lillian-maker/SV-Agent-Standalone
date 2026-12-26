"""Unit tests for M3-5 global REM_PAID_CALLS_ENABLED kill switch."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from uuid import UUID

import pytest

from app.application import paid_calls_guard
from app.application.paid_calls_guard import ensure_paid_calls_enabled, is_paid_calls_enabled
from app.application.video_project_executor import VideoProjectStepExecutor
from app.application.video_project_journal import (
    ImageSubmitReservation,
    TtsSubmitReservation,
    VideoSubmitReservation,
)
from app.application.video_projects import StepBlocked
from app.domain.video.projects import SceneKey, StepKey, VideoProject
from app.ports.image_provider import ImageGenerationResult, ImageSubmission
from app.ports.media_assembly import MediaAssemblyResult
from app.ports.text_provider import TextGenerationResult
from app.ports.video_provider import VideoSubmission, VideoTaskState
from app.settings import settings


@pytest.mark.parametrize("operation", ["text", "image", "video", "tts"])
async def test_kill_switch_blocks_all_four_paid_operations_with_zero_provider_calls(
    monkeypatch: pytest.MonkeyPatch,
    operation: str,
) -> None:
    monkeypatch.setattr(settings, "paid_calls_enabled", False)
    provider_calls = 0

    async def fake_provider_call() -> str:
        nonlocal provider_calls
        provider_calls += 1
        return "should-not-happen"

    with pytest.raises(StepBlocked) as exc_info:
        await ensure_paid_calls_enabled(operation)  # type: ignore[arg-type]
        await fake_provider_call()

    assert exc_info.value.code == "PAID_CALLS_DISABLED"
    assert provider_calls == 0


async def test_kill_switch_allows_paid_operations_after_reenabled_without_duplicates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "paid_calls_enabled", False)
    calls: list[str] = []

    with pytest.raises(StepBlocked) as exc_info:
        await ensure_paid_calls_enabled("video")
        calls.append("video")
    assert exc_info.value.code == "PAID_CALLS_DISABLED"
    assert calls == []

    monkeypatch.setattr(settings, "paid_calls_enabled", True)
    monkeypatch.setattr(paid_calls_guard, "_read_redis_override_sync", lambda: None)
    await ensure_paid_calls_enabled("video")
    calls.append("video")
    assert calls == ["video"]


async def test_kill_switch_honors_redis_override_and_falls_back_when_redis_down(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "paid_calls_enabled", True)
    monkeypatch.setattr(paid_calls_guard, "_read_redis_override_sync", lambda: "false")
    enabled, source = await is_paid_calls_enabled()
    assert enabled is False
    assert source == "redis_override"

    with pytest.raises(StepBlocked) as exc_info:
        await ensure_paid_calls_enabled("text")
    assert exc_info.value.code == "PAID_CALLS_DISABLED"

    def _boom() -> str | None:
        raise OSError("redis down")

    monkeypatch.setattr(paid_calls_guard, "_read_redis_override_sync", _boom)
    enabled_fb, source_fb = await is_paid_calls_enabled()
    assert enabled_fb is True
    assert source_fb == "env_fallback"


class _SpyJournal:
    def __init__(self, *, resume_video: bool = False) -> None:
        self.rejected: list[tuple[str, str]] = []
        self._resume_video = resume_video

    async def reserve_video_submit(self, *_args: Any, **_kwargs: Any) -> VideoSubmitReservation:
        if self._resume_video:
            return VideoSubmitReservation(
                kind="resume",
                submission=VideoSubmission(
                    provider="fake",
                    model="fake-video",
                    task_id="existing-task-1",
                    state=VideoTaskState.RUNNING,
                ),
            )
        return VideoSubmitReservation(kind="proceed", attempt_id=UUID(int=1))

    async def reserve_image_submit(self, *_args: Any, **_kwargs: Any) -> ImageSubmitReservation:
        return ImageSubmitReservation(kind="proceed", attempt_id=UUID(int=2))

    async def reserve_tts_submit(self, *_args: Any, **_kwargs: Any) -> TtsSubmitReservation:
        return TtsSubmitReservation(kind="proceed", attempt_id=UUID(int=3))

    async def mark_submit_rejected(
        self,
        _attempt_id: UUID,
        *,
        operation: str,
        error_code: str,
        **_kwargs: Any,
    ) -> None:
        self.rejected.append((operation, error_code))

    async def record_provider_completed(self, *_args: Any, **_kwargs: Any) -> None:
        return None


class _CountingTextProvider:
    def __init__(self) -> None:
        self.calls = 0

    async def generate(self, _req: Any) -> TextGenerationResult:
        self.calls += 1
        return TextGenerationResult(content='{"ok": true}', model="fake-text")


class _CountingImageProvider:
    provider_label = "fake-img"

    def __init__(self) -> None:
        self.calls = 0

    async def generate(self, _req: Any) -> ImageGenerationResult:
        self.calls += 1
        raise AssertionError("sync image provider must not be called when kill switch is off")


class _CountingImageTaskProvider:
    provider_label = "fake-img-task"

    def __init__(self) -> None:
        self.submit_calls = 0

    async def submit(self, _req: Any) -> ImageSubmission:
        self.submit_calls += 1
        return ImageSubmission(
            provider="fake",
            model="fake-img",
            task_id="img-1",
        )

    async def complete(self, *_args: Any, **_kwargs: Any) -> ImageGenerationResult:
        raise AssertionError("must not complete")


class _CountingVideoProvider:
    provider_label = "fake-vid"

    def __init__(self) -> None:
        self.submit_calls = 0
        self.poll_calls = 0

    async def submit(self, _req: Any) -> VideoSubmission:
        self.submit_calls += 1
        raise AssertionError("video provider submit must not be called when kill switch is off")

    async def get_status(self, submission: VideoSubmission) -> VideoSubmission:
        self.poll_calls += 1
        return VideoSubmission(
            provider=submission.provider,
            model=submission.model,
            task_id=submission.task_id,
            state=VideoTaskState.RUNNING,
        )


class _CountingTtsProvider:
    provider_label = "fake-tts"

    def __init__(self) -> None:
        self.calls = 0

    async def synthesize(self, _req: Any) -> Any:
        self.calls += 1
        raise AssertionError("tts provider must not be called when kill switch is off")


class _NoopAssembler:
    async def compose(self, _req: Any) -> MediaAssemblyResult:
        raise AssertionError("not used")


class _NoopIntake:
    async def download(self, *_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("not used")


class _NoopProbe:
    async def probe(self, *_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("not used")


async def test_executor_blocks_text_image_sync_async_video_tts_and_releases_attempts(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(settings, "paid_calls_enabled", False)
    text_p = _CountingTextProvider()
    img_sync_p = _CountingImageProvider()
    img_task_p = _CountingImageTaskProvider()
    vid_p = _CountingVideoProvider()
    tts_p = _CountingTtsProvider()
    journal = _SpyJournal()

    project = VideoProject.create(
        scene=SceneKey.S1_PRODUCT_DIRECT,
        title="Kill switch test",
        brief={
            "product_name": "Synthetic Product",
            "selling_points": ["Fast", "Reliable"],
            "usage_scene": "Daily studio",
            "tone": "Clear",
            "prompt": "Synthetic product brief",
            "voiceover": "Hello world",
            "duration_seconds": 5,
            "image_count": 1,
        },
    )
    script_step = next(s for s in project.steps if s.key is StepKey.SCRIPTS)
    img_step = next(s for s in project.steps if s.key is StepKey.KEYFRAME_IMAGES)
    vid_step = next(s for s in project.steps if s.key is StepKey.SEEDANCE_CLIPS)
    tts_step = next(s for s in project.steps if s.key is StepKey.TTS_AUDIO)

    exec_sync = VideoProjectStepExecutor(
        output_root=tmp_path,
        text_provider=text_p,  # type: ignore[arg-type]
        video_provider=vid_p,  # type: ignore[arg-type]
        image_provider=img_sync_p,  # type: ignore[arg-type]
        tts_provider=tts_p,  # type: ignore[arg-type]
        default_voice_id="voice-test",
        intake=_NoopIntake(),  # type: ignore[arg-type]
        probe=_NoopProbe(),  # type: ignore[arg-type]
        assembler=_NoopAssembler(),  # type: ignore[arg-type]
        journal=journal,  # type: ignore[arg-type]
    )
    for step in (script_step, img_step, vid_step, tts_step):
        with pytest.raises(StepBlocked) as exc_info:
            await exec_sync.execute_with_lease(project, step)
        assert exc_info.value.code == "PAID_CALLS_DISABLED"

    exec_async_img = VideoProjectStepExecutor(
        output_root=tmp_path,
        text_provider=text_p,  # type: ignore[arg-type]
        video_provider=vid_p,  # type: ignore[arg-type]
        image_task_provider=img_task_p,  # type: ignore[arg-type]
        tts_provider=tts_p,  # type: ignore[arg-type]
        default_voice_id="voice-test",
        intake=_NoopIntake(),  # type: ignore[arg-type]
        probe=_NoopProbe(),  # type: ignore[arg-type]
        assembler=_NoopAssembler(),  # type: ignore[arg-type]
        journal=journal,  # type: ignore[arg-type]
    )
    with pytest.raises(StepBlocked) as exc_info:
        await exec_async_img.execute_with_lease(project, img_step)
    assert exc_info.value.code == "PAID_CALLS_DISABLED"

    assert text_p.calls == 0
    assert img_sync_p.calls == 0
    assert img_task_p.submit_calls == 0
    assert vid_p.submit_calls == 0
    assert tts_p.calls == 0
    assert ("video", "PAID_CALLS_DISABLED") in journal.rejected
    assert ("tts", "PAID_CALLS_DISABLED") in journal.rejected
    assert ("image", "PAID_CALLS_DISABLED") in journal.rejected


async def test_resume_already_submitted_video_task_is_not_blocked_by_kill_switch(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(settings, "paid_calls_enabled", False)
    vid_p = _CountingVideoProvider()
    journal = _SpyJournal(resume_video=True)
    project = VideoProject.create(
        scene=SceneKey.S1_PRODUCT_DIRECT,
        title="Resume kill switch test",
        brief={
            "product_name": "Synthetic Product",
            "selling_points": ["Fast"],
            "usage_scene": "Studio",
            "tone": "Clear",
            "prompt": "Synthetic brief",
            "voiceover": "Hello",
            "duration_seconds": 5,
            "image_count": 1,
        },
    )
    vid_step = next(s for s in project.steps if s.key is StepKey.SEEDANCE_CLIPS)
    executor = VideoProjectStepExecutor(
        output_root=tmp_path,
        text_provider=_CountingTextProvider(),  # type: ignore[arg-type]
        video_provider=vid_p,  # type: ignore[arg-type]
        intake=_NoopIntake(),  # type: ignore[arg-type]
        probe=_NoopProbe(),  # type: ignore[arg-type]
        assembler=_NoopAssembler(),  # type: ignore[arg-type]
        journal=journal,  # type: ignore[arg-type]
        requeue_on_poll_pending=True,
        max_polls_per_invocation=1,
    )
    from app.application.video_project_executor import StepPollPending

    with pytest.raises(StepPollPending):
        await executor.execute_with_lease(project, vid_step)
    assert vid_p.submit_calls == 0
    assert vid_p.poll_calls == 1
    assert journal.rejected == []


async def test_run_generation_blocks_openai_compatible_and_allows_deterministic(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from uuid import uuid4

    from app.worker import tasks as worker_tasks

    monkeypatch.setattr(settings, "paid_calls_enabled", False)
    failed_codes: list[str] = []
    ran_deterministic: list[bool] = []
    created_clients: list[object] = []

    class _FakeEngine:
        async def dispose(self) -> None:
            return None

    class _FakeWorker:
        def __init__(self, _factory: Any, _provider: Any) -> None:
            pass

        async def fail_before_provider(self, _job_id: UUID, *, code: str, **_kw: Any) -> None:
            failed_codes.append(code)

        async def run(self, _job_id: UUID, **_kw: Any) -> str:
            ran_deterministic.append(True)
            return "det-ok"

    monkeypatch.setattr(worker_tasks, "create_async_engine", lambda *_a, **_k: _FakeEngine())
    monkeypatch.setattr(worker_tasks, "async_sessionmaker", lambda *_a, **_k: object())
    monkeypatch.setattr(worker_tasks, "GenerationWorker", _FakeWorker)
    monkeypatch.setattr(
        worker_tasks.httpx,
        "AsyncClient",
        lambda *_a, **_k: created_clients.append(True),
    )

    monkeypatch.setattr(settings, "script_provider", "openai_compatible")
    assert await worker_tasks._run_generation(uuid4()) is None
    assert failed_codes == ["PAID_CALLS_DISABLED"]
    assert created_clients == []

    monkeypatch.setattr(settings, "script_provider", "deterministic")
    assert await worker_tasks._run_generation(uuid4()) == "det-ok"
    assert ran_deterministic == [True]
