import base64
import hashlib
import logging
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest

from app.adapters.storage.object_store import DualWriteObjectStore
from app.application.video_project_executor import VideoProjectStepExecutor
from app.domain.video.budget import BudgetLimits, ProjectUsage
from app.domain.video.contracts import VideoTaskState
from app.domain.video.projects import VideoProject
from app.domain.video.scenes import SceneKey, StepKey
from app.ports.image_provider import (
    ImageGenerationItem,
    ImageGenerationRequest,
    ImageGenerationResult,
    ImageSubmission,
)
from app.ports.media_assembly import MediaAssemblyRequest, MediaAssemblyResult
from app.ports.media_intake import DownloadedMedia, MediaProbeResult
from app.ports.object_store import ObjectStoreError, StoredObject
from app.ports.text_provider import TextGenerationRequest, TextGenerationResult
from app.ports.tts_provider import TtsRequest, TtsResult
from app.ports.video_project_journal import (
    ImageSubmitReservation,
    TtsSubmitReservation,
    VideoSubmitReservation,
)
from app.ports.video_provider import (
    VideoGenerationRequest,
    VideoSubmission,
    VideoTaskStatus,
)


class _FailingRemoteStore:
    def __init__(self, *, code: str = "COS_UPLOAD_FAILED", message: str = "boom") -> None:
        self.code = code
        self.message = message

    async def put_file(
        self,
        relative_path: str,
        source_path: Path,
        *,
        content_type: str = "application/octet-stream",
    ) -> StoredObject:
        raise ObjectStoreError(self.code, self.message)

    async def put_bytes(
        self,
        relative_path: str,
        data: bytes,
        *,
        content_type: str = "application/octet-stream",
    ) -> StoredObject:
        raise ObjectStoreError(self.code, self.message)

    async def get_to_file(self, relative_path: str, destination: Path) -> StoredObject | None:
        raise ObjectStoreError("COS_DOWNLOAD_FAILED", self.message)


class _InMemoryObjectStore:
    remote_enabled = True

    def __init__(self, *, fail_put: bool = False) -> None:
        self.fail_put = fail_put
        self.blobs: dict[str, bytes] = {}
        self.materialize_calls: list[str] = []

    async def put_file(
        self,
        relative_path: str,
        source_path: Path,
        *,
        content_type: str = "application/octet-stream",
    ) -> StoredObject:
        if self.fail_put:
            raise ObjectStoreError("COS_UPLOAD_FAILED", "simulated COS outage")
        data = source_path.read_bytes()
        self.blobs[relative_path] = data
        return StoredObject(
            key=relative_path,
            sha256=hashlib.sha256(data).hexdigest(),
            size_bytes=len(data),
            content_type=content_type,
        )

    async def put_bytes(
        self,
        relative_path: str,
        data: bytes,
        *,
        content_type: str = "application/octet-stream",
    ) -> StoredObject:
        if self.fail_put:
            raise ObjectStoreError("COS_UPLOAD_FAILED", "simulated COS outage")
        self.blobs[relative_path] = data
        return StoredObject(
            key=relative_path,
            sha256=hashlib.sha256(data).hexdigest(),
            size_bytes=len(data),
            content_type=content_type,
        )

    async def materialize(self, relative_path: str) -> Path | None:
        self.materialize_calls.append(relative_path)
        return None


class _MaterializingObjectStore(_InMemoryObjectStore):
    def __init__(self, root: Path, blobs: dict[str, bytes]) -> None:
        super().__init__(fail_put=False)
        self._root = root.resolve()
        self.blobs = dict(blobs)

    async def materialize(self, relative_path: str) -> Path | None:
        self.materialize_calls.append(relative_path)
        data = self.blobs.get(relative_path)
        if data is None:
            return None
        target = (self._root / relative_path).resolve()
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        return target


class _DummyText:
    async def generate(self, _request: TextGenerationRequest) -> TextGenerationResult:
        return TextGenerationResult(model="fake-text", content='{"summary":"ok"}')


class _DummyVideo:
    provider_label = "tokenhub"

    async def submit(self, request: VideoGenerationRequest) -> VideoSubmission:
        return VideoSubmission(
            provider=self.provider_label,
            model=request.model,
            task_id="vid-1",
            state=VideoTaskState.QUEUED,
        )

    async def get_status(self, submission: VideoSubmission) -> VideoTaskStatus:
        return VideoTaskStatus(
            task_id=submission.task_id,
            state=VideoTaskState.SUCCEEDED,
            output_url="https://cdn.example/clip.mp4",
        )


class _DummyIntake:
    async def download(self, _url: str, destination_dir: Path) -> DownloadedMedia:
        destination_dir.mkdir(parents=True, exist_ok=True)
        path = destination_dir / "dl.mp4"
        payload = b"video-bytes"
        path.write_bytes(payload)
        return DownloadedMedia(
            path=path,
            sha256=hashlib.sha256(payload).hexdigest(),
            size_bytes=len(payload),
            mime_type="video/mp4",
        )


class _DummyProbe:
    async def probe(self, _media: DownloadedMedia) -> MediaProbeResult:
        return MediaProbeResult(
            duration_seconds=5.0,
            width=720,
            height=1280,
            video_codec="h264",
            has_audio=False,
        )


class _DummyAssembler:
    def __init__(self) -> None:
        self.last_request: MediaAssemblyRequest | None = None

    async def compose(self, request: MediaAssemblyRequest) -> MediaAssemblyResult:
        self.last_request = request
        request.output_path.parent.mkdir(parents=True, exist_ok=True)
        payload = b"final-video"
        request.output_path.write_bytes(payload)
        return MediaAssemblyResult(
            path=request.output_path,
            sha256=hashlib.sha256(payload).hexdigest(),
            size_bytes=len(payload),
            duration_seconds=5.0,
            width=720,
            height=1280,
            video_codec="h264",
            has_audio=request.voiceover_path is not None,
        )


class _DummyImage:
    provider_label = "fake_img"

    async def generate(self, request: ImageGenerationRequest) -> ImageGenerationResult:
        png = base64.b64encode(b"\x89PNG\r\n\x1a\nfake").decode("ascii")
        return ImageGenerationResult(
            model=request.model,
            images=[ImageGenerationItem(b64_json=png)],
        )


class _DummyTts:
    provider_label = "tencent_mps"

    async def synthesize(self, request: TtsRequest) -> TtsResult:
        return TtsResult(
            model="tts-l1-v3",
            audio=b"ID3fakeaudio",
            mime_type="audio/mpeg",
            duration_seconds=3.0,
        )


class _RecordingJournal:
    def __init__(self, *, cached_tts: dict[str, Any] | None = None) -> None:
        self.degraded: list[tuple[UUID, str, dict[str, Any]]] = []
        self.provider_completed: list[tuple[UUID, str, dict[str, Any]]] = []
        self.cached_tts = cached_tts

    async def usage(self, _project_id: UUID) -> ProjectUsage:
        return ProjectUsage()

    async def submit_attempted(self, _project_id: UUID, _step_key: str) -> bool:
        return False

    async def record_submit_attempted(self, _project_id: UUID, _step_key: str) -> None:
        return None

    async def submitted_task(self, _project_id: UUID, _step_key: str) -> VideoSubmission | None:
        return None

    async def record_submitted(
        self, _project_id: UUID, _step_key: str, _submission: VideoSubmission
    ) -> None:
        return None

    async def image_submit_attempted(self, _project_id: UUID, _step_key: str) -> bool:
        return False

    async def record_image_submit_attempted(
        self, _project_id: UUID, _step_key: str, **_kwargs: Any
    ) -> None:
        return None

    async def image_submitted_task(
        self, _project_id: UUID, _step_key: str
    ) -> ImageSubmission | None:
        return None

    async def record_image_submitted(
        self, _project_id: UUID, _step_key: str, _submission: ImageSubmission, **_kwargs: Any
    ) -> None:
        return None

    async def tts_attempted(
        self, _project_id: UUID, _step_key: str, *, input_digest: str | None = None
    ) -> bool:
        return False

    async def record_tts_attempted(
        self, _project_id: UUID, _step_key: str, **_kwargs: Any
    ) -> None:
        return None

    async def tts_completed(
        self, _project_id: UUID, _step_key: str, _input_digest: str
    ) -> dict[str, Any] | None:
        return self.cached_tts

    async def record_tts_completed(
        self, _project_id: UUID, _step_key: str, _input_digest: str, _payload: dict[str, Any]
    ) -> None:
        return None

    async def record_provider_completed(
        self, project_id: UUID, step_key: str, payload: dict[str, Any]
    ) -> None:
        self.provider_completed.append((project_id, step_key, payload))

    async def record_storage_degraded(
        self, project_id: UUID, step_key: str, payload: dict[str, Any]
    ) -> None:
        self.degraded.append((project_id, step_key, payload))

    async def reserve_video_submit(self, *_args: Any, **_kwargs: Any) -> VideoSubmitReservation:
        return VideoSubmitReservation(kind="proceed")

    async def reserve_image_submit(self, *_args: Any, **_kwargs: Any) -> ImageSubmitReservation:
        return ImageSubmitReservation(kind="proceed")

    async def reserve_tts_submit(self, *_args: Any, **_kwargs: Any) -> TtsSubmitReservation:
        if self.cached_tts is not None:
            return TtsSubmitReservation(kind="cached", receipt=self.cached_tts)
        return TtsSubmitReservation(kind="proceed")

    async def mark_submit_accepted(self, *_args: Any, **_kwargs: Any) -> None:
        return None

    async def mark_submit_rejected(self, *_args: Any, **_kwargs: Any) -> None:
        return None

    async def mark_submit_unreconciled(self, *_args: Any, **_kwargs: Any) -> None:
        return None


def _make_project(step_key: StepKey, *, prior_outputs: dict[StepKey, dict[str, Any]] | None = None) -> VideoProject:
    project = VideoProject.create(
        scene=SceneKey.S1_PRODUCT_DIRECT,
        title="COS degradation test",
        brief={
            "product_name": "Bottle",
            "selling_points": ["fast heating"],
            "usage_scene": "night feed",
            "tone": "warm",
            "duration_seconds": 5,
            "voiceover": "Hello world",
            "voice_id": "test-voice",
            "image_prompt": "A white bottle",
        },
    )
    while project.current_step is not None and project.current_step.key is not step_key:
        current_key = project.current_step.key
        project = project.start_current_step()
        project = project.complete_current_step((prior_outputs or {}).get(current_key, {}))
        if project.status.value == "awaiting_approval":
            project = project.approve_current_gate(decision="approved", rationale="ok")
    return project.start_current_step()


async def test_dual_write_materialize_logs_structured_warning_on_object_store_error(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    store = DualWriteObjectStore(tmp_path, remote=_FailingRemoteStore())  # type: ignore[arg-type]

    with caplog.at_level(logging.WARNING):
        result = await store.materialize("proj/clips/seedance_clips.mp4")

    assert result is None
    warnings = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert len(warnings) == 1
    assert "local_only_degraded" in warnings[0].getMessage()
    assert getattr(warnings[0], "storage_sync", None) == "local_only_degraded"
    assert getattr(warnings[0], "error_code", None) == "COS_DOWNLOAD_FAILED"
    assert getattr(warnings[0], "relative_path", None) == "proj/clips/seedance_clips.mp4"


@pytest.mark.parametrize("step_key", [StepKey.SEEDANCE_CLIPS, StepKey.KEYFRAME_IMAGES, StepKey.TTS_AUDIO])
async def test_executor_sync_failure_logs_records_event_and_marks_local_only_degraded(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    step_key: StepKey,
) -> None:
    project = _make_project(step_key)
    assert project.current_step is not None
    journal = _RecordingJournal()
    executor = VideoProjectStepExecutor(
        text_provider=_DummyText(),
        video_provider=_DummyVideo(),
        image_provider=_DummyImage(),
        tts_provider=_DummyTts(),
        intake=_DummyIntake(),
        probe=_DummyProbe(),
        assembler=_DummyAssembler(),
        journal=journal,
        output_root=tmp_path,
        object_store=_InMemoryObjectStore(fail_put=True),
        budget_limits=BudgetLimits(),
        poll_interval_seconds=0.01,
        max_polls=2,
    )

    with caplog.at_level(logging.WARNING):
        output = await executor.execute(project, project.current_step)

    assert output["data"]["storage_sync"] == "local_only_degraded"
    assert len(journal.degraded) >= 1
    assert journal.degraded[0][1] == step_key.value
    assert journal.degraded[0][2]["storage_sync"] == "local_only_degraded"
    assert journal.degraded[0][2]["error_code"] == "COS_UPLOAD_FAILED"
    assert journal.provider_completed[-1][2]["storage_sync"] == "local_only_degraded"
    assert any(
        getattr(r, "storage_sync", None) == "local_only_degraded"
        for r in caplog.records
        if r.levelno >= logging.WARNING
    )


async def test_executor_materializes_missing_local_clip_voiceover_image_and_tts_cache(
    tmp_path: Path,
) -> None:
    clip_rel = "proj-x/clips/seedance_clips.mp4"
    audio_rel = "proj-x/audio/tts_audio.mp3"
    image_rel = "proj-x/images/keyframe_images-0.png"
    audio_bytes = b"ID3restored-audio"
    blobs = {
        clip_rel: b"restored-clip",
        audio_rel: audio_bytes,
        image_rel: b"\x89PNG\r\n\x1a\nrestored-img",
    }
    store = _MaterializingObjectStore(tmp_path, blobs)
    assembler = _DummyAssembler()
    journal = _RecordingJournal(
        cached_tts={
            "storage_path": audio_rel,
            "sha256": hashlib.sha256(audio_bytes).hexdigest(),
            "size_bytes": len(audio_bytes),
            "mime_type": "audio/mpeg",
            "duration_seconds": 3.0,
            "target_duration_seconds": 5.0,
        }
    )
    executor = VideoProjectStepExecutor(
        text_provider=_DummyText(),
        video_provider=_DummyVideo(),
        image_provider=_DummyImage(),
        tts_provider=_DummyTts(),
        intake=_DummyIntake(),
        probe=_DummyProbe(),
        assembler=assembler,
        journal=journal,
        output_root=tmp_path,
        object_store=store,
        budget_limits=BudgetLimits(),
        poll_interval_seconds=0.01,
        max_polls=2,
    )

    # 1. TTS cached receipt materializes when local audio is missing
    tts_project = _make_project(StepKey.TTS_AUDIO)
    assert tts_project.current_step is not None
    tts_out = await executor.execute(tts_project, tts_project.current_step)
    assert tts_out["data"]["storage_path"] == audio_rel
    assert audio_rel in store.materialize_calls

    # Delete local files again to prove assemble and first-frame materialize too
    (tmp_path / audio_rel).unlink()
    store.materialize_calls.clear()

    assemble_project = _make_project(
        StepKey.ASSEMBLE_FINAL,
        prior_outputs={
            StepKey.KEYFRAME_IMAGES: {
                "data": {"images": [{"storage_path": image_rel}]}
            },
            StepKey.SEEDANCE_CLIPS: {
                "data": {"storage_path": clip_rel, "duration_seconds": 5.0}
            },
            StepKey.TTS_AUDIO: {
                "data": {"storage_path": audio_rel, "duration_seconds": 3.0}
            },
        },
    )
    assert assemble_project.current_step is not None
    await executor.execute(assemble_project, assemble_project.current_step)
    assert assembler.last_request is not None
    assert assembler.last_request.clips == ((tmp_path / clip_rel).resolve(),)
    assert assembler.last_request.voiceover_path == (tmp_path / audio_rel).resolve()
    assert clip_rel in store.materialize_calls
    assert audio_rel in store.materialize_calls

    # First image data URI helper also materializes missing local image
    first_frame_uri = await executor._resolve_first_image_data_uri(assemble_project)
    assert first_frame_uri is not None and first_frame_uri.startswith("data:image/png;base64,")
    assert image_rel in store.materialize_calls
