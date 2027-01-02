import base64
import hashlib
from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

from app.adapters.connectors.ssrf import SsrfGuard
from app.application.video_project_executor import (
    StepBlocked,
    StepExecutionFailed,
    VideoProjectStepExecutor,
    compute_tts_input_digest,
)
from app.domain.common.canonical import canonical_digest
from app.domain.video.assets import AssetKind, VideoProjectAsset
from app.domain.video.budget import BudgetExceeded, BudgetLimits, ProjectUsage, assert_budget
from app.domain.video.contracts import VideoTaskState
from app.domain.video.projects import (
    VideoProject,
    VideoProjectStatus,
    VideoProjectStep,
    VideoStepStatus,
)
from app.domain.video.scenes import GateKey, SceneKey, StepKey
from app.ports.image_provider import (
    ImageGenerationItem,
    ImageGenerationRequest,
    ImageGenerationResult,
    ImageSubmission,
)
from app.ports.media_assembly import MediaAssemblyRequest, MediaAssemblyResult
from app.ports.media_intake import DownloadedMedia, MediaProbeResult
from app.ports.media_quality import MediaQualityResult
from app.ports.text_provider import TextGenerationRequest, TextGenerationResult
from app.ports.tts_provider import (
    TtsInputUnsupported,
    TtsProviderUnavailable,
    TtsRequest,
    TtsResult,
)
from app.ports.video_project_journal import (
    ImageSubmitReservation,
    JournalSubmitBlocked,
    SubmitOperation,
    TtsSubmitReservation,
    VideoSubmitReservation,
)
from app.ports.video_provider import (
    VideoGenerationRequest,
    VideoInputUnsupported,
    VideoProviderUnavailable,
    VideoSubmission,
    VideoTaskStatus,
)


class FakeVideoProvider:
    provider_label = "fake"

    def __init__(
        self,
        *,
        states: Sequence[VideoTaskState] | None = None,
        output_url: str = "https://example.test/fake.mp4",
        fail_submit: bool = False,
    ) -> None:
        self._states = list(states or [VideoTaskState.SUCCEEDED])
        self.output_url = output_url
        self.fail_submit = fail_submit

    async def submit(self, request: VideoGenerationRequest) -> VideoSubmission:
        if self.fail_submit:
            raise VideoProviderUnavailable("Fake video provider rejected the task.")
        return VideoSubmission(
            provider=self.provider_label,
            model=request.model,
            task_id="fake-task",
            state=VideoTaskState.QUEUED,
        )

    async def get_status(self, submission: VideoSubmission) -> VideoTaskStatus:
        state = self._states.pop(0) if self._states else VideoTaskState.SUCCEEDED
        return VideoTaskStatus(
            task_id=submission.task_id,
            state=state,
            output_url=self.output_url if state is VideoTaskState.SUCCEEDED else None,
            provider_status=state.value,
        )


class FakeTextProvider:
    def __init__(self, content: str) -> None:
        self.content = content
        self.requests: list[TextGenerationRequest] = []

    async def generate(self, request: TextGenerationRequest) -> TextGenerationResult:
        self.requests.append(request)
        return TextGenerationResult(model="fake-text", content=self.content)


class FakeIntake:
    def __init__(
        self,
        *,
        mime_type: str = "video/mp4",
        suffix: str = ".mp4",
        payload: bytes = b"clip",
    ) -> None:
        self.mime_type = mime_type
        self.suffix = suffix
        self.payload = payload

    async def download(self, _url: str, destination_dir: Path) -> DownloadedMedia:
        destination_dir.mkdir(parents=True, exist_ok=True)
        path = destination_dir / f"raw{self.suffix}"
        path.write_bytes(self.payload)
        return DownloadedMedia(
            path=path,
            sha256="a" * 64,
            size_bytes=len(self.payload),
            mime_type=self.mime_type,
        )


class FakeProbe:
    async def probe(self, _media: DownloadedMedia) -> MediaProbeResult:
        return MediaProbeResult(
            duration_seconds=5.0,
            width=720,
            height=1280,
            video_codec="h264",
            has_audio=False,
        )


class FakeFrameExtractor:
    def __init__(self) -> None:
        self.calls: list[tuple[Path, int]] = []

    async def extract(
        self,
        source: Path,
        *,
        count: int,
        output_dir: Path,
    ) -> tuple[Path, ...]:
        self.calls.append((source, count))
        output_dir.mkdir(parents=True, exist_ok=True)
        frame = output_dir / "frame-01.jpg"
        frame.write_bytes(b"\xff\xd8\xff\xe0fake-jpeg")
        return (frame,)


class FakeQualityProbe:
    async def measure(self, _path: Path) -> MediaQualityResult:
        return MediaQualityResult(
            mean_volume_db=-16.0,
            max_volume_db=-1.0,
            silence_seconds=0.2,
            black_seconds=0.0,
            has_audio=True,
        )


class FakeAssembler:
    def __init__(self) -> None:
        self.requests: list[MediaAssemblyRequest] = []

    async def compose(self, request: MediaAssemblyRequest) -> MediaAssemblyResult:
        self.requests.append(request)
        request.output_path.parent.mkdir(parents=True, exist_ok=True)
        request.output_path.write_bytes(b"final")
        return MediaAssemblyResult(
            path=request.output_path,
            sha256="b" * 64,
            size_bytes=5,
            duration_seconds=5.0,
            width=request.width,
            height=request.height,
            video_codec="h264",
            has_audio=False,
        )


class FakeTtsProvider:
    def __init__(
        self,
        audio: bytes = b"tts-audio",
        *,
        duration_seconds: float | None = 1.5,
    ) -> None:
        self.audio = audio
        self.duration_seconds = duration_seconds
        self.requests: list[TtsRequest] = []

    async def synthesize(self, request: TtsRequest) -> TtsResult:
        self.requests.append(request)
        return TtsResult(
            model=request.model,
            audio=self.audio,
            mime_type="audio/mpeg",
            duration_seconds=self.duration_seconds,
        )


class FakeJournal:
    def __init__(self) -> None:
        self.attempted: set[tuple[object, str]] = set()
        self.submitted: dict[tuple[object, str], VideoSubmission] = {}
        self.image_attempted: set[tuple[object, str]] = set()
        self.image_submitted: dict[tuple[object, str], ImageSubmission] = {}
        self.tts_attempts: set[tuple[object, str]] = set()
        self.tts_attempt_digests: set[tuple[object, str, str]] = set()
        self.tts_receipts: dict[tuple[object, str, str], dict[str, Any]] = {}
        self.provider_completed: list[dict[str, Any]] = []
        self.attempt_states: dict[object, tuple[SubmitOperation, object, str, str | None, str]] = {}
        self.rejected: list[dict[str, Any]] = []
        self.usage_value = ProjectUsage()

    async def usage(self, project_id: object) -> ProjectUsage:
        return self.usage_value

    async def submit_attempted(self, project_id: object, step_key: str) -> bool:
        return (project_id, step_key) in self.attempted

    async def record_submit_attempted(self, project_id: object, step_key: str) -> None:
        self.attempted.add((project_id, step_key))
        self.usage_value = self.usage_value.with_projection()

    async def submitted_task(self, project_id: object, step_key: str) -> VideoSubmission | None:
        return self.submitted.get((project_id, step_key))

    async def record_submitted(
        self,
        project_id: object,
        step_key: str,
        submission: VideoSubmission,
    ) -> None:
        self.submitted[(project_id, step_key)] = submission

    async def image_submit_attempted(self, project_id: object, step_key: str) -> bool:
        return (project_id, step_key) in self.image_attempted

    async def record_image_submit_attempted(
        self,
        project_id: object,
        step_key: str,
        *,
        input_digest: str,
        provider: str,
        model: str,
    ) -> None:
        self.image_attempted.add((project_id, step_key))
        self.usage_value = self.usage_value.with_projection()

    async def image_submitted_task(
        self, project_id: object, step_key: str
    ) -> ImageSubmission | None:
        return self.image_submitted.get((project_id, step_key))

    async def record_image_submitted(
        self,
        project_id: object,
        step_key: str,
        submission: ImageSubmission,
        *,
        input_digest: str,
        units: dict[str, Any],
    ) -> None:
        self.image_submitted[(project_id, step_key)] = submission

    async def tts_attempted(
        self,
        project_id: object,
        step_key: str,
        *,
        input_digest: str | None = None,
    ) -> bool:
        if (project_id, step_key) in self.tts_attempts:
            return True
        if input_digest is None:
            return any(p == project_id and s == step_key for p, s, _ in self.tts_attempt_digests)
        return (project_id, step_key, input_digest) in self.tts_attempt_digests

    async def record_tts_attempted(
        self,
        project_id: object,
        step_key: str,
        *,
        input_digest: str,
        provider: str,
        model: str,
    ) -> None:
        self.tts_attempt_digests.add((project_id, step_key, input_digest))
        self.usage_value = self.usage_value.with_projection()

    async def tts_completed(
        self,
        project_id: object,
        step_key: str,
        input_digest: str,
    ) -> dict[str, Any] | None:
        return self.tts_receipts.get((project_id, step_key, input_digest))

    async def record_tts_completed(
        self,
        project_id: object,
        step_key: str,
        input_digest: str,
        payload: dict[str, Any],
    ) -> None:
        self.tts_receipts[(project_id, step_key, input_digest)] = {
            "input_digest": input_digest,
            **payload,
        }

    async def record_provider_completed(
        self,
        project_id: object,
        step_key: str,
        payload: dict[str, Any],
    ) -> None:
        self.provider_completed.append({"project_id": project_id, "step": step_key, **payload})
        operation = payload.get("operation")
        units = payload.get("units")
        units = units if isinstance(units, dict) else {}
        if operation == "image":
            self.usage_value = self.usage_value.with_projection(
                images=int(units.get("images") or 0),
                submit=False,
            )
        elif operation == "video":
            self.usage_value = self.usage_value.with_projection(
                video_seconds=float(units.get("seconds") or 0),
                submit=False,
            )
        elif operation == "tts":
            self.usage_value = self.usage_value.with_projection(
                tts_characters=int(units.get("characters") or 0),
                submit=False,
            )

    async def reserve_video_submit(
        self,
        project_id: object,
        step_key: str,
        *,
        input_digest: str,
        idempotency_key: str,
        provider: str,
        model: str,
        duration_seconds: float,
        limits: BudgetLimits,
        lease_token: object | None = None,
        resolution: str | None = None,
    ) -> VideoSubmitReservation:
        existing = await self.submitted_task(project_id, step_key)
        if existing is not None:
            return VideoSubmitReservation(kind="resume", submission=existing)
        if await self.submit_attempted(project_id, step_key):
            raise JournalSubmitBlocked(
                "VIDEO_SUBMIT_UNRECONCILED",
                "Video submit already attempted without a recorded task id.",
            )
        try:
            assert_budget(limits, self.usage_value, video_seconds=duration_seconds)
        except BudgetExceeded as exc:
            raise JournalSubmitBlocked(exc.code, str(exc)) from exc
        attempt_id = uuid4()
        self.attempt_states[attempt_id] = ("video", project_id, step_key, input_digest, "reserved")
        await self.record_submit_attempted(project_id, step_key)
        return VideoSubmitReservation(kind="proceed", attempt_id=attempt_id)

    async def reserve_image_submit(
        self,
        project_id: object,
        step_key: str,
        *,
        input_digest: str,
        idempotency_key: str,
        provider: str,
        model: str,
        image_count: int,
        limits: BudgetLimits,
        lease_token: object | None = None,
        resolution: str | None = None,
    ) -> ImageSubmitReservation:
        existing = await self.image_submitted_task(project_id, step_key)
        if existing is not None:
            return ImageSubmitReservation(kind="resume", submission=existing)
        if await self.image_submit_attempted(project_id, step_key):
            raise JournalSubmitBlocked(
                "IMAGE_SUBMIT_UNRECONCILED",
                "Image submit already attempted without a recorded task id.",
            )
        try:
            assert_budget(limits, self.usage_value, images=image_count)
        except BudgetExceeded as exc:
            raise JournalSubmitBlocked(exc.code, str(exc)) from exc
        attempt_id = uuid4()
        self.attempt_states[attempt_id] = ("image", project_id, step_key, input_digest, "reserved")
        await self.record_image_submit_attempted(
            project_id,
            step_key,
            input_digest=input_digest,
            provider=provider,
            model=model,
        )
        return ImageSubmitReservation(kind="proceed", attempt_id=attempt_id)

    async def reserve_tts_submit(
        self,
        project_id: object,
        step_key: str,
        *,
        input_digest: str,
        idempotency_key: str,
        provider: str,
        model: str,
        tts_characters: int,
        limits: BudgetLimits,
        lease_token: object | None = None,
    ) -> TtsSubmitReservation:
        receipt = await self.tts_completed(project_id, step_key, input_digest)
        if receipt is not None:
            return TtsSubmitReservation(kind="cached", receipt=receipt)
        if await self.tts_attempted(project_id, step_key, input_digest=input_digest):
            raise JournalSubmitBlocked(
                "TTS_SUBMIT_UNRECONCILED",
                "TTS submit already attempted without a completed receipt.",
            )
        try:
            assert_budget(limits, self.usage_value, tts_characters=tts_characters)
        except BudgetExceeded as exc:
            raise JournalSubmitBlocked(exc.code, str(exc)) from exc
        attempt_id = uuid4()
        self.attempt_states[attempt_id] = ("tts", project_id, step_key, input_digest, "reserved")
        await self.record_tts_attempted(
            project_id,
            step_key,
            input_digest=input_digest,
            provider=provider,
            model=model,
        )
        return TtsSubmitReservation(kind="proceed", attempt_id=attempt_id)

    async def mark_submit_accepted(
        self,
        attempt_id: object,
        *,
        external_task_id: str | None = None,
    ) -> None:
        op, project_id, step_key, input_digest, _ = self.attempt_states[attempt_id]
        self.attempt_states[attempt_id] = (op, project_id, step_key, input_digest, "accepted")

    async def mark_submit_rejected(
        self,
        attempt_id: object,
        *,
        project_id: object,
        step_key: str,
        operation: SubmitOperation,
        error_code: str,
        error_detail: str,
    ) -> None:
        op, proj, step, input_digest, _ = self.attempt_states[attempt_id]
        self.attempt_states[attempt_id] = (op, proj, step, input_digest, "rejected")
        if operation == "video":
            self.attempted.discard((project_id, step_key))
        elif operation == "image":
            self.image_attempted.discard((project_id, step_key))
        elif operation == "tts" and input_digest is not None:
            self.tts_attempt_digests.discard((project_id, step_key, input_digest))
        self.usage_value = replace(
            self.usage_value,
            paid_submits=max(0, self.usage_value.paid_submits - 1),
        )
        self.rejected.append(
            {
                "attempt_id": attempt_id,
                "project_id": project_id,
                "step_key": step_key,
                "operation": operation,
                "error_code": error_code,
                "error_detail": error_detail,
            }
        )

    async def mark_submit_unreconciled(
        self,
        attempt_id: object,
        *,
        error_code: str,
        error_detail: str,
    ) -> None:
        op, proj, step, input_digest, _ = self.attempt_states[attempt_id]
        self.attempt_states[attempt_id] = (op, proj, step, input_digest, "unreconciled")


class FakeImageProvider:
    provider_label = "fake-image"

    def __init__(
        self,
        *,
        b64_json: str | None = None,
        url: str | None = None,
    ) -> None:
        self.requests: list[ImageGenerationRequest] = []
        self.b64_json = (
            b64_json
            if b64_json is not None
            else base64.b64encode(b"\x89PNG\r\n\x1a\nfake").decode("ascii")
        )
        self.url = url

    async def generate(self, request: ImageGenerationRequest) -> ImageGenerationResult:
        self.requests.append(request)
        return ImageGenerationResult(
            model=request.model,
            images=[
                ImageGenerationItem(
                    b64_json=self.b64_json if self.url is None else None,
                    url=self.url,
                )
            ],
            provider_task_id="image-task-1",
        )


class FakeImageTaskProvider:
    provider_label = "fake-image-task"

    def __init__(self) -> None:
        self.submit_count = 0
        self.complete_count = 0
        self.requests: list[ImageGenerationRequest] = []

    async def submit(self, request: ImageGenerationRequest) -> ImageSubmission:
        self.submit_count += 1
        self.requests.append(request)
        return ImageSubmission(
            provider=self.provider_label,
            model=request.model,
            task_id="image-task-1",
        )

    async def complete(
        self,
        submission: ImageSubmission,
        _request: ImageGenerationRequest,
    ) -> ImageGenerationResult:
        self.complete_count += 1
        return ImageGenerationResult(
            model=submission.model,
            images=[
                ImageGenerationItem(
                    b64_json=base64.b64encode(b"\x89PNG\r\n\x1a\ntask").decode("ascii")
                )
            ],
            provider_task_id=submission.task_id,
        )


class CountingVideoProvider(FakeVideoProvider):
    def __init__(self) -> None:
        super().__init__()
        self.submit_count = 0

    async def submit(self, request: Any) -> VideoSubmission:
        self.submit_count += 1
        return await super().submit(request)


class CapturingVideoProvider(FakeVideoProvider):
    def __init__(self) -> None:
        super().__init__()
        self.requests: list[Any] = []

    async def submit(self, request: Any) -> VideoSubmission:
        self.requests.append(request)
        return await super().submit(request)


class _PublicResolver:
    async def resolve(self, host: str) -> tuple[str, ...]:
        if host in {"127.0.0.1", "169.254.169.254", "::1"}:
            return (host,)
        return ("93.184.216.34",)


def _executor(
    tmp_path: Path,
    text_content: str = '{"summary":"ok","items":[],"notes":""}',
    *,
    video_provider: Any | None = None,
    image_provider: Any | None = None,
    image_task_provider: Any | None = None,
    image_model: str = "OG:image2_high",
    tts_provider: Any | None = None,
    default_voice_id: str = "",
    intake: Any | None = None,
    journal: FakeJournal | None = None,
    frame_extractor: FakeFrameExtractor | None = None,
    assembler: Any | None = None,
    quality_probe: Any | None = None,
    budget_limits: BudgetLimits | None = None,
) -> VideoProjectStepExecutor:
    return VideoProjectStepExecutor(
        text_provider=FakeTextProvider(text_content),
        video_provider=video_provider or FakeVideoProvider(),
        image_provider=image_provider,
        image_task_provider=image_task_provider,
        image_model=image_model,
        tts_provider=tts_provider,
        tts_model="tts-l1-v3",
        default_voice_id=default_voice_id,
        intake=intake or FakeIntake(),
        probe=FakeProbe(),
        assembler=assembler or FakeAssembler(),
        journal=journal or FakeJournal(),
        output_root=tmp_path,
        frame_extractor=frame_extractor,
        quality_probe=quality_probe,
        budget_limits=budget_limits,
        poll_interval_seconds=0.01,
        max_polls=3,
        ssrf_guard=SsrfGuard(_PublicResolver()),
    )


def _fast_project() -> VideoProject:
    return VideoProject.create(
        scene=SceneKey.FAST_MODE,
        title="Fast product",
        brief={"prompt": "A bottle on a kitchen counter"},
        now=datetime(2026, 11, 7, tzinfo=UTC),
    )


async def test_text_step_uses_the_text_provider(tmp_path: Path) -> None:
    project = _fast_project()
    step = project.current_step
    assert step is not None

    output = await _executor(
        tmp_path,
        '{"prompt":"A bottle","duration_seconds":5,"resolution":"540p","aspect_ratio":"9:16"}',
    ).execute(project, step)

    assert output["step"] == "fast_draft"
    assert output["data"]["prompt"] == "A bottle"


async def test_scripts_step_requests_a_timed_voiceover(tmp_path: Path) -> None:
    now = datetime(2026, 11, 7, tzinfo=UTC)
    project = VideoProject(
        id=uuid4(),
        scene=SceneKey.S1_PRODUCT_DIRECT,
        title="Scripts",
        brief={"duration_seconds": 4},
        status=VideoProjectStatus.RUNNING,
        steps=(
            VideoProjectStep(
                key=StepKey.SCRIPTS,
                label="Scripts",
                gate_after=GateKey.SCRIPT,
                status=VideoStepStatus.RUNNING,
            ),
        ),
        current_step_index=0,
        revision=2,
        created_at=now,
        updated_at=now,
    )
    executor = _executor(
        tmp_path,
        '{"voiceover":"A calm four second line.","shots":['
        '{"index":1,"duration_seconds":4,"visual":"Bottle on counter",'
        '"voiceover":"A calm four second line."}],'
        '"summary":"ok","items":[],"notes":""}',
    )

    await executor.execute(project, project.steps[0])

    provider = executor.text_provider
    assert isinstance(provider, FakeTextProvider)
    request = provider.requests[0]
    assert request.json_schema is not None
    assert "voiceover" in request.json_schema["properties"]
    assert "shots" in request.json_schema["properties"]
    assert "at most 10 English words" in request.user_prompt
    assert "10 Chinese characters" in request.user_prompt
    assert "speakable in 4.0 seconds" in request.user_prompt
    assert "structured shots" in request.user_prompt


async def test_video_step_generates_and_copies_a_stable_clip(
    tmp_path: Path,
) -> None:
    project = _fast_project().start_current_step()
    project = project.complete_current_step({"data": {"prompt": "A bottle on a counter"}})
    step = project.current_step
    assert step is not None
    assert step.key is StepKey.SEEDANCE_CLIPS

    output = await _executor(tmp_path).execute(project, step)

    storage_path = output["data"]["storage_path"]
    assert storage_path == f"{project.id}/clips/seedance_clips.mp4"
    assert (tmp_path / storage_path).read_bytes() == b"clip"
    assert output["model"] == "pixverse-video-c1"
    assert output["data"]["sha256"] == "a" * 64


async def test_assemble_step_uses_completed_clips(tmp_path: Path) -> None:
    executor = _executor(tmp_path)
    project = _fast_project().start_current_step()
    project = project.complete_current_step({"data": {"prompt": "A bottle on a counter"}})
    video_step = project.current_step
    assert video_step is not None
    video_output = await executor.execute(project, video_step)
    project = project.start_current_step()
    project = project.complete_current_step(video_output)
    project = project.approve_current_gate(decision="approved")
    assemble_step = project.current_step
    assert assemble_step is not None
    assert assemble_step.key is StepKey.ASSEMBLE_FINAL

    output = await executor.execute(project, assemble_step)

    assert output["data"]["storage_path"] == f"{project.id}/final.mp4"
    assert (tmp_path / output["data"]["storage_path"]).read_bytes() == b"final"


def _image_project(brief: dict[str, Any] | None = None) -> VideoProject:
    now = datetime(2026, 11, 7, tzinfo=UTC)
    return VideoProject(
        id=uuid4(),
        scene=SceneKey.S1_PRODUCT_DIRECT,
        title="Image step",
        brief=brief
        or {
            "prompt": "A white baby bottle on a clean kitchen counter",
            "aspect_ratio": "9:16",
        },
        status=VideoProjectStatus.RUNNING,
        steps=(
            VideoProjectStep(
                key=StepKey.KEYFRAME_IMAGES,
                label="生成关键帧图像",
                gate_after=GateKey.KEYFRAME,
                status=VideoStepStatus.RUNNING,
            ),
        ),
        current_step_index=0,
        revision=2,
        created_at=now,
        updated_at=now,
    )


def _tts_project(brief: dict[str, Any] | None = None) -> VideoProject:
    now = datetime(2026, 11, 7, tzinfo=UTC)
    return VideoProject(
        id=uuid4(),
        scene=SceneKey.S1_PRODUCT_DIRECT,
        title="TTS step",
        brief=brief or {"voice_id": "voice-1", "voiceover": "Hello product"},
        status=VideoProjectStatus.RUNNING,
        steps=(
            VideoProjectStep(
                key=StepKey.TTS_AUDIO,
                label="生成配音音频",
                gate_after=None,
                status=VideoStepStatus.RUNNING,
            ),
        ),
        current_step_index=0,
        revision=2,
        created_at=now,
        updated_at=now,
    )


async def test_image_steps_are_blocked_without_an_image_provider(
    tmp_path: Path,
) -> None:
    now = datetime(2026, 11, 7, tzinfo=UTC)
    image_project = VideoProject(
        id=uuid4(),
        scene=SceneKey.S1_PRODUCT_DIRECT,
        title="Image step",
        brief={},
        status=VideoProjectStatus.RUNNING,
        steps=(
            VideoProjectStep(
                key=StepKey.KEYFRAME_IMAGES,
                label="生成关键帧图像",
                gate_after=GateKey.KEYFRAME,
                status=VideoStepStatus.RUNNING,
            ),
        ),
        current_step_index=0,
        revision=2,
        created_at=now,
        updated_at=now,
    )

    with pytest.raises(StepBlocked) as image_error:
        await _executor(tmp_path).execute(image_project, image_project.steps[0])

    assert image_error.value.code == "IMAGE_PROVIDER_NOT_ENABLED"


async def test_image_step_writes_a_base64_artifact(tmp_path: Path) -> None:
    provider = FakeImageProvider()
    project = _image_project()

    output = await _executor(tmp_path, image_provider=provider).execute(project, project.steps[0])

    image = output["data"]["images"][0]
    assert image["storage_path"] == (f"{project.id}/images/keyframe_images-0.png")
    assert (tmp_path / image["storage_path"]).read_bytes() == (b"\x89PNG\r\n\x1a\nfake")
    assert provider.requests[0].model == "OG:image2_high"
    assert provider.requests[0].size == "1024x1792"
    key = provider.requests[0].idempotency_key
    assert key is not None
    assert len(key) == 48
    assert all(ch in "0123456789abcdef" for ch in key)


async def test_image_step_downloads_a_url_artifact(tmp_path: Path) -> None:
    provider = FakeImageProvider(url="https://example.test/image.png")
    intake = FakeIntake(
        mime_type="image/png",
        suffix=".png",
        payload=b"\x89PNG\r\n\x1a\nurl",
    )
    project = _image_project()

    output = await _executor(
        tmp_path,
        image_provider=provider,
        intake=intake,
    ).execute(project, project.steps[0])

    image = output["data"]["images"][0]
    assert image["mime_type"] == "image/png"
    assert (tmp_path / image["storage_path"]).read_bytes() == (b"\x89PNG\r\n\x1a\nurl")


async def test_image_task_resumes_without_resubmitting(
    tmp_path: Path,
) -> None:
    journal = FakeJournal()
    project = _image_project()
    journal.image_submitted[(project.id, "keyframe_images")] = ImageSubmission(
        provider="fake-image-task",
        model="OG:image2_high",
        task_id="existing-task",
    )
    provider = FakeImageTaskProvider()

    output = await _executor(
        tmp_path,
        image_task_provider=provider,
        journal=journal,
    ).execute(project, project.steps[0])

    assert provider.submit_count == 0
    assert provider.complete_count == 1
    assert output["data"]["images"]
    assert journal.provider_completed[-1]["task_id"] == "existing-task"
    assert journal.provider_completed[-1]["units"] == {}
    assert journal.provider_completed[-1]["resumed"] is True


async def test_image_task_fails_closed_when_submit_was_attempted(
    tmp_path: Path,
) -> None:
    journal = FakeJournal()
    project = _image_project()
    journal.image_attempted.add((project.id, "keyframe_images"))
    provider = FakeImageTaskProvider()

    with pytest.raises(StepBlocked) as failure:
        await _executor(
            tmp_path,
            image_task_provider=provider,
            journal=journal,
        ).execute(project, project.steps[0])

    assert failure.value.code == "IMAGE_SUBMIT_UNRECONCILED"
    assert provider.submit_count == 0


async def test_image_task_records_a_usage_receipt(tmp_path: Path) -> None:
    journal = FakeJournal()
    project = _image_project()
    provider = FakeImageTaskProvider()

    output = await _executor(
        tmp_path,
        image_task_provider=provider,
        journal=journal,
    ).execute(project, project.steps[0])

    assert "provider_task_id" not in output["data"]
    receipt = journal.provider_completed[-1]
    assert receipt["operation"] == "image"
    assert receipt["task_id"] == "image-task-1"
    assert receipt["units"] == {"images": 1}
    assert receipt["resumed"] is False
    assert receipt["status"] == "succeeded"


async def test_keyframe_image_uses_the_storyboard_shot_visual(
    tmp_path: Path,
) -> None:
    now = datetime(2026, 11, 7, tzinfo=UTC)
    project = VideoProject(
        id=uuid4(),
        scene=SceneKey.S1_PRODUCT_DIRECT,
        title="Keyframe shot",
        brief={},
        status=VideoProjectStatus.RUNNING,
        steps=(
            VideoProjectStep(
                key=StepKey.SCRIPTS,
                label="Scripts",
                gate_after=None,
                status=VideoStepStatus.COMPLETED,
                output={
                    "data": {
                        "shots": [
                            {
                                "index": 1,
                                "duration_seconds": 4,
                                "visual": "Bottle on a counter",
                                "voiceover": "Hi",
                            }
                        ]
                    }
                },
            ),
            VideoProjectStep(
                key=StepKey.STORYBOARDS,
                label="Storyboards",
                gate_after=None,
                status=VideoStepStatus.COMPLETED,
                output={
                    "data": {
                        "shots": [
                            {
                                "index": 1,
                                "duration_seconds": 4,
                                "visual": "Storyboard visual",
                                "voiceover": "Hi",
                                "camera": "Slow push-in",
                                "on_screen_text": "Hands-free",
                            }
                        ],
                        "notes": "ok",
                    }
                },
            ),
            VideoProjectStep(
                key=StepKey.KEYFRAME_IMAGES,
                label="Keyframes",
                gate_after=GateKey.KEYFRAME,
                status=VideoStepStatus.RUNNING,
            ),
        ),
        current_step_index=2,
        revision=4,
        created_at=now,
        updated_at=now,
    )
    provider = FakeImageProvider()

    await _executor(tmp_path, image_provider=provider).execute(project, project.steps[2])

    assert provider.requests[0].prompt == "Storyboard visual"


async def test_keyframe_image_falls_back_to_the_script_shot_visual(
    tmp_path: Path,
) -> None:
    now = datetime(2026, 11, 7, tzinfo=UTC)
    project = VideoProject(
        id=uuid4(),
        scene=SceneKey.S1_PRODUCT_DIRECT,
        title="Script fallback",
        brief={},
        status=VideoProjectStatus.RUNNING,
        steps=(
            VideoProjectStep(
                key=StepKey.SCRIPTS,
                label="Scripts",
                gate_after=None,
                status=VideoStepStatus.COMPLETED,
                output={
                    "data": {
                        "shots": [
                            {
                                "index": 1,
                                "duration_seconds": 4,
                                "visual": "Script visual",
                                "voiceover": "Hi",
                            }
                        ]
                    }
                },
            ),
            VideoProjectStep(
                key=StepKey.KEYFRAME_IMAGES,
                label="Keyframes",
                gate_after=GateKey.KEYFRAME,
                status=VideoStepStatus.RUNNING,
            ),
        ),
        current_step_index=1,
        revision=3,
        created_at=now,
        updated_at=now,
    )
    provider = FakeImageProvider()

    await _executor(tmp_path, image_provider=provider).execute(project, project.steps[1])

    assert provider.requests[0].prompt == "Script visual"


async def test_storyboards_step_requests_structured_shots(
    tmp_path: Path,
) -> None:
    now = datetime(2026, 11, 7, tzinfo=UTC)
    project = VideoProject(
        id=uuid4(),
        scene=SceneKey.S1_PRODUCT_DIRECT,
        title="Storyboards",
        brief={"duration_seconds": 4},
        status=VideoProjectStatus.RUNNING,
        steps=(
            VideoProjectStep(
                key=StepKey.SCRIPTS,
                label="Scripts",
                gate_after=None,
                status=VideoStepStatus.COMPLETED,
                output={
                    "data": {
                        "voiceover": "Hi",
                        "shots": [
                            {
                                "index": 1,
                                "duration_seconds": 4,
                                "visual": "Script visual",
                                "voiceover": "Hi",
                            }
                        ],
                    }
                },
            ),
            VideoProjectStep(
                key=StepKey.STORYBOARDS,
                label="Storyboards",
                gate_after=None,
                status=VideoStepStatus.RUNNING,
            ),
        ),
        current_step_index=1,
        revision=3,
        created_at=now,
        updated_at=now,
    )
    executor = _executor(
        tmp_path,
        '{"shots":[{"index":1,"duration_seconds":4,'
        '"visual":"Storyboard visual","voiceover":"Hi",'
        '"camera":"Slow push-in","on_screen_text":"Hands-free"}],'
        '"notes":"ok"}',
    )

    await executor.execute(project, project.steps[1])

    provider = executor.text_provider
    assert isinstance(provider, FakeTextProvider)
    request = provider.requests[0]
    assert request.json_schema is not None
    shot_properties = request.json_schema["properties"]["shots"]["items"]["properties"]
    assert "camera" in shot_properties
    assert "on_screen_text" in shot_properties
    assert "Preserve the shot count" in request.user_prompt


async def test_explicit_image_prompt_overrides_shots(tmp_path: Path) -> None:
    now = datetime(2026, 11, 7, tzinfo=UTC)
    project = VideoProject(
        id=uuid4(),
        scene=SceneKey.S1_PRODUCT_DIRECT,
        title="Safe image prompt",
        brief={"image_prompt": "Safe product-only prompt"},
        status=VideoProjectStatus.RUNNING,
        steps=(
            VideoProjectStep(
                key=StepKey.SCRIPTS,
                label="Scripts",
                gate_after=None,
                status=VideoStepStatus.COMPLETED,
                output={
                    "data": {
                        "shots": [
                            {
                                "index": 1,
                                "duration_seconds": 4,
                                "visual": "Sensitive shot visual",
                                "voiceover": "Hi",
                            }
                        ]
                    }
                },
            ),
            VideoProjectStep(
                key=StepKey.KEYFRAME_IMAGES,
                label="Keyframes",
                gate_after=GateKey.KEYFRAME,
                status=VideoStepStatus.RUNNING,
            ),
        ),
        current_step_index=1,
        revision=3,
        created_at=now,
        updated_at=now,
    )
    provider = FakeImageProvider()

    await _executor(tmp_path, image_provider=provider).execute(project, project.steps[1])

    assert provider.requests[0].prompt == "Safe product-only prompt"


async def test_thumbnail_image_prefers_the_thumbnail_prompt(
    tmp_path: Path,
) -> None:
    now = datetime(2026, 11, 7, tzinfo=UTC)
    project = VideoProject(
        id=uuid4(),
        scene=SceneKey.S1_PRODUCT_DIRECT,
        title="Thumbnail",
        brief={},
        status=VideoProjectStatus.RUNNING,
        steps=(
            VideoProjectStep(
                key=StepKey.THUMBNAIL_PROMPTS,
                label="Thumbnail prompts",
                gate_after=None,
                status=VideoStepStatus.COMPLETED,
                output={"data": {"prompt": "Thumbnail prompt"}},
            ),
            VideoProjectStep(
                key=StepKey.SEEDANCE_CLIPS,
                label="Clips",
                gate_after=None,
                status=VideoStepStatus.COMPLETED,
                output={"data": {"prompt": "Video prompt"}},
            ),
            VideoProjectStep(
                key=StepKey.THUMBNAIL_IMAGES,
                label="Thumbnails",
                gate_after=None,
                status=VideoStepStatus.RUNNING,
            ),
        ),
        current_step_index=2,
        revision=3,
        created_at=now,
        updated_at=now,
    )
    provider = FakeImageProvider()

    await _executor(tmp_path, image_provider=provider).execute(project, project.steps[2])

    assert provider.requests[0].prompt == "Thumbnail prompt"


async def test_tts_prefers_the_script_over_storyboard_summary(
    tmp_path: Path,
) -> None:
    now = datetime(2026, 11, 7, tzinfo=UTC)
    project = VideoProject(
        id=uuid4(),
        scene=SceneKey.S1_PRODUCT_DIRECT,
        title="TTS",
        brief={"voice_id": "voice-1"},
        status=VideoProjectStatus.RUNNING,
        steps=(
            VideoProjectStep(
                key=StepKey.SCRIPTS,
                label="Scripts",
                gate_after=None,
                status=VideoStepStatus.COMPLETED,
                output={"data": {"items": ["Script line"]}},
            ),
            VideoProjectStep(
                key=StepKey.STORYBOARDS,
                label="Storyboards",
                gate_after=None,
                status=VideoStepStatus.COMPLETED,
                output={"data": {"summary": "Storyboard summary"}},
            ),
            VideoProjectStep(
                key=StepKey.TTS_AUDIO,
                label="TTS",
                gate_after=None,
                status=VideoStepStatus.RUNNING,
            ),
        ),
        current_step_index=2,
        revision=3,
        created_at=now,
        updated_at=now,
    )
    provider = FakeTtsProvider()

    await _executor(tmp_path, tts_provider=provider).execute(project, project.steps[2])

    assert provider.requests[0].text == "Script line"


async def test_explicit_video_prompt_overrides_generated_prompt(
    tmp_path: Path,
) -> None:
    now = datetime(2026, 11, 7, tzinfo=UTC)
    project = VideoProject(
        id=uuid4(),
        scene=SceneKey.FAST_MODE,
        title="Safe video prompt",
        brief={
            "video_prompt": "Safe product-only video prompt",
            "duration_seconds": 1,
            "resolution": "360p",
            "aspect_ratio": "9:16",
        },
        status=VideoProjectStatus.RUNNING,
        steps=(
            VideoProjectStep(
                key=StepKey.VIDEO_PROMPTS,
                label="Video prompts",
                gate_after=None,
                status=VideoStepStatus.COMPLETED,
                output={"data": {"prompt": "Generated video prompt"}},
            ),
            VideoProjectStep(
                key=StepKey.SEEDANCE_CLIPS,
                label="Clips",
                gate_after=GateKey.CLIP,
                status=VideoStepStatus.RUNNING,
            ),
        ),
        current_step_index=1,
        revision=3,
        created_at=now,
        updated_at=now,
    )
    provider = CapturingVideoProvider()

    await _executor(tmp_path, video_provider=provider).execute(project, project.current_step)

    assert provider.requests[0].prompt == "Safe product-only video prompt"


async def test_video_step_passes_the_keyframe_as_first_frame(
    tmp_path: Path,
) -> None:
    now = datetime(2026, 11, 7, tzinfo=UTC)
    project_id = uuid4()
    image_path = tmp_path / str(project_id) / "images" / "keyframe_images-0.png"
    image_path.parent.mkdir(parents=True)
    image_path.write_bytes(b"\x89PNG\r\n\x1a\nkeyframe")
    project = VideoProject(
        id=project_id,
        scene=SceneKey.FAST_MODE,
        title="Video step",
        brief={
            "prompt": "A white baby bottle on a clean kitchen counter",
            "duration_seconds": 1,
            "resolution": "360p",
            "aspect_ratio": "9:16",
        },
        status=VideoProjectStatus.RUNNING,
        steps=(
            VideoProjectStep(
                key=StepKey.FAST_DRAFT,
                label="Draft",
                gate_after=None,
                status=VideoStepStatus.COMPLETED,
                output={
                    "data": {
                        "images": [
                            {
                                "storage_path": (f"{project_id}/images/keyframe_images-0.png"),
                                "mime_type": "image/png",
                            }
                        ]
                    }
                },
            ),
            VideoProjectStep(
                key=StepKey.SEEDANCE_CLIPS,
                label="Clips",
                gate_after=None,
                status=VideoStepStatus.RUNNING,
            ),
        ),
        current_step_index=1,
        revision=3,
        created_at=now,
        updated_at=now,
    )
    provider = CapturingVideoProvider()

    await _executor(tmp_path, video_provider=provider).execute(project, project.current_step)

    assert provider.requests[0].first_frame_url.startswith("data:image/png;base64,")


async def test_tts_step_requires_a_provider(tmp_path: Path) -> None:
    project = _tts_project()

    with pytest.raises(StepBlocked) as failure:
        await _executor(tmp_path).execute(project, project.steps[0])

    assert failure.value.code == "TTS_PROVIDER_NOT_CONFIGURED"


async def test_tts_step_requires_a_voice_id(tmp_path: Path) -> None:
    project = _tts_project({"voiceover": "Hello product"})

    with pytest.raises(StepBlocked) as failure:
        await _executor(tmp_path, tts_provider=FakeTtsProvider()).execute(project, project.steps[0])

    assert failure.value.code == "TTS_VOICE_REQUIRED"


async def test_tts_step_writes_an_audio_artifact(tmp_path: Path) -> None:
    provider = FakeTtsProvider()
    project = _tts_project()

    output = await _executor(tmp_path, tts_provider=provider).execute(project, project.steps[0])

    storage_path = output["data"]["storage_path"]
    assert storage_path == f"{project.id}/audio/tts_audio.mp3"
    assert (tmp_path / storage_path).read_bytes() == b"tts-audio"
    assert output["data"]["sha256"] == (
        "0e8dff602a060952e762c89219914ac3bf30e855d20d6b575fac2dbf444f1afc"
    )
    assert output["data"]["duration_seconds"] == 1.5
    assert provider.requests[0].text == "Hello product"
    assert provider.requests[0].voice == "voice-1"
    assert provider.requests[0].model == "tts-l1-v3"


async def test_tts_step_rejects_audio_longer_than_the_target(
    tmp_path: Path,
) -> None:
    provider = FakeTtsProvider(duration_seconds=10.0)
    project = _tts_project(
        {
            "voice_id": "voice-1",
            "voiceover": "Hello product",
            "duration_seconds": 4,
        }
    )

    with pytest.raises(StepExecutionFailed) as failure:
        await _executor(tmp_path, tts_provider=provider).execute(project, project.steps[0])

    assert failure.value.code == "TTS_AUDIO_TOO_LONG"


def _tts_input_digest() -> str:
    request = TtsRequest(
        model="tts-l1-v3",
        text="Hello product",
        voice="voice-1",
        response_format="mp3",
        speed=1.0,
    )
    return canonical_digest(request.model_dump(mode="json"))


async def test_tts_reuses_a_completed_receipt(tmp_path: Path) -> None:
    journal = FakeJournal()
    project = _tts_project()
    audio_path = tmp_path / str(project.id) / "audio" / "tts_audio.mp3"
    audio_path.parent.mkdir(parents=True)
    audio_path.write_bytes(b"tts-audio")
    digest = _tts_input_digest()
    journal.tts_receipts[(project.id, "tts_audio", digest)] = {
        "input_digest": digest,
        "provider": "tencent_mps",
        "model": "tts-l1-v3",
        "text": "Hello product",
        "voice_id": "voice-1",
        "storage_path": f"{project.id}/audio/tts_audio.mp3",
        "sha256": hashlib.sha256(b"tts-audio").hexdigest(),
        "size_bytes": 9,
        "mime_type": "audio/mpeg",
        "duration_seconds": 1.5,
        "target_duration_seconds": 5.0,
        "units": {"characters": 13, "seconds": 1.5},
    }
    provider = FakeTtsProvider()

    output = await _executor(
        tmp_path,
        tts_provider=provider,
        journal=journal,
    ).execute(project, project.steps[0])

    assert provider.requests == []
    assert output["data"]["storage_path"] == (f"{project.id}/audio/tts_audio.mp3")
    assert output["data"]["sha256"] == hashlib.sha256(b"tts-audio").hexdigest()


async def test_tts_fails_closed_when_attempted_without_receipt(
    tmp_path: Path,
) -> None:
    journal = FakeJournal()
    project = _tts_project()
    journal.tts_attempts.add((project.id, "tts_audio"))
    provider = FakeTtsProvider()

    with pytest.raises(StepBlocked) as failure:
        await _executor(
            tmp_path,
            tts_provider=provider,
            journal=journal,
        ).execute(project, project.steps[0])

    assert failure.value.code == "TTS_SUBMIT_UNRECONCILED"
    assert provider.requests == []


async def test_assemble_step_mixes_the_tts_audio(tmp_path: Path) -> None:
    now = datetime(2026, 11, 7, tzinfo=UTC)
    project_id = uuid4()
    audio_path = tmp_path / str(project_id) / "audio" / "tts_audio.mp3"
    clip_path = tmp_path / str(project_id) / "clips" / "seedance_clips.mp4"
    audio_path.parent.mkdir(parents=True)
    clip_path.parent.mkdir(parents=True)
    audio_path.write_bytes(b"tts-audio")
    clip_path.write_bytes(b"clip")
    project = VideoProject(
        id=project_id,
        scene=SceneKey.FAST_MODE,
        title="Assemble",
        brief={},
        status=VideoProjectStatus.RUNNING,
        steps=(
            VideoProjectStep(
                key=StepKey.FAST_DRAFT,
                label="Draft",
                gate_after=None,
                status=VideoStepStatus.COMPLETED,
                output={"data": {"storage_path": f"{project_id}/audio/tts_audio.mp3"}},
            ),
            VideoProjectStep(
                key=StepKey.SEEDANCE_CLIPS,
                label="Clips",
                gate_after=None,
                status=VideoStepStatus.COMPLETED,
                output={"data": {"storage_path": f"{project_id}/clips/seedance_clips.mp4"}},
            ),
            VideoProjectStep(
                key=StepKey.ASSEMBLE_FINAL,
                label="Assemble",
                gate_after=None,
                status=VideoStepStatus.RUNNING,
            ),
        ),
        current_step_index=2,
        revision=3,
        created_at=now,
        updated_at=now,
    )
    executor = _executor(tmp_path)

    await executor.execute(project, project.current_step)

    assembler = executor.assembler
    assert isinstance(assembler, FakeAssembler)
    assert len(assembler.requests) == 1
    assert assembler.requests[0].voiceover_path == audio_path.resolve()


async def test_assemble_records_audio_truncation(tmp_path: Path) -> None:
    now = datetime(2026, 11, 7, tzinfo=UTC)
    project_id = uuid4()
    audio_path = tmp_path / str(project_id) / "audio" / "tts_audio.mp3"
    clip_path = tmp_path / str(project_id) / "clips" / "seedance_clips.mp4"
    audio_path.parent.mkdir(parents=True)
    clip_path.parent.mkdir(parents=True)
    audio_path.write_bytes(b"tts-audio")
    clip_path.write_bytes(b"clip")
    project = VideoProject(
        id=project_id,
        scene=SceneKey.FAST_MODE,
        title="Assemble truncation",
        brief={},
        status=VideoProjectStatus.RUNNING,
        steps=(
            VideoProjectStep(
                key=StepKey.TTS_AUDIO,
                label="TTS",
                gate_after=None,
                status=VideoStepStatus.COMPLETED,
                output={
                    "data": {
                        "storage_path": f"{project_id}/audio/tts_audio.mp3",
                        "duration_seconds": 10.0,
                    }
                },
            ),
            VideoProjectStep(
                key=StepKey.SEEDANCE_CLIPS,
                label="Clips",
                gate_after=None,
                status=VideoStepStatus.COMPLETED,
                output={
                    "data": {
                        "storage_path": f"{project_id}/clips/seedance_clips.mp4",
                        "duration_seconds": 5.0,
                    }
                },
            ),
            VideoProjectStep(
                key=StepKey.ASSEMBLE_FINAL,
                label="Assemble",
                gate_after=None,
                status=VideoStepStatus.RUNNING,
            ),
        ),
        current_step_index=2,
        revision=3,
        created_at=now,
        updated_at=now,
    )

    output = await _executor(tmp_path).execute(project, project.current_step)

    assert output["data"]["voiceover_duration_seconds"] == 10.0
    assert output["data"]["video_duration_seconds"] == 5.0
    assert output["data"]["audio_truncated"] is True


async def test_invalid_text_json_fails_the_step(tmp_path: Path) -> None:
    project = _fast_project()
    step = project.current_step
    assert step is not None

    with pytest.raises(StepExecutionFailed) as failure:
        await _executor(tmp_path, "not-json").execute(project, step)

    assert failure.value.code == "STEP_OUTPUT_INVALID"


def _at_video_step() -> VideoProject:
    project = _fast_project().start_current_step()
    return project.complete_current_step({"data": {"prompt": "A bottle"}})


async def test_video_step_records_submit_attempt_and_task(
    tmp_path: Path,
) -> None:
    journal = FakeJournal()
    project = _at_video_step()
    step = project.current_step
    assert step is not None

    await _executor(tmp_path, journal=journal).execute(project, step)

    assert (project.id, "seedance_clips") in journal.attempted
    assert (project.id, "seedance_clips") in journal.submitted


async def test_video_step_resumes_a_submitted_task_without_resubmitting(
    tmp_path: Path,
) -> None:
    journal = FakeJournal()
    project = _at_video_step()
    step = project.current_step
    assert step is not None
    journal.submitted[(project.id, "seedance_clips")] = VideoSubmission(
        provider="fake",
        model="pixverse-video-c1",
        task_id="existing-task",
        state=VideoTaskState.QUEUED,
    )
    provider = CountingVideoProvider()

    output = await _executor(tmp_path, video_provider=provider, journal=journal).execute(
        project, step
    )

    assert provider.submit_count == 0
    assert output["data"]["storage_path"] == (f"{project.id}/clips/seedance_clips.mp4")


async def test_image_budget_blocks_before_the_paid_submit(tmp_path: Path) -> None:
    journal = FakeJournal()
    journal.usage_value = ProjectUsage(images=1)
    provider = FakeImageTaskProvider()
    project = _image_project(
        {
            "prompt": "A bottle on a counter",
            "image_count": 1,
        }
    )
    step = project.current_step
    assert step is not None

    with pytest.raises(StepBlocked) as failure:
        await _executor(
            tmp_path,
            image_task_provider=provider,
            journal=journal,
            budget_limits=BudgetLimits(max_images=1),
        ).execute(project, step)

    assert failure.value.code == "BUDGET_IMAGE_LIMIT"
    assert provider.submit_count == 0


async def test_video_budget_blocks_before_the_paid_submit(tmp_path: Path) -> None:
    journal = FakeJournal()
    journal.usage_value = ProjectUsage(video_seconds=30.0)
    provider = CountingVideoProvider()
    project = _at_video_step()
    step = project.current_step
    assert step is not None

    with pytest.raises(StepBlocked) as failure:
        await _executor(
            tmp_path,
            video_provider=provider,
            journal=journal,
            budget_limits=BudgetLimits(max_video_seconds=30.0),
        ).execute(project, step)

    assert failure.value.code == "BUDGET_VIDEO_SECONDS_LIMIT"
    assert provider.submit_count == 0


async def test_tts_budget_blocks_before_the_paid_submit(tmp_path: Path) -> None:
    journal = FakeJournal()
    journal.usage_value = ProjectUsage(tts_characters=2000)
    provider = FakeTtsProvider()
    project = _tts_project()
    step = project.current_step
    assert step is not None

    with pytest.raises(StepBlocked) as failure:
        await _executor(
            tmp_path,
            tts_provider=provider,
            journal=journal,
            budget_limits=BudgetLimits(max_tts_characters=2000),
        ).execute(project, step)

    assert failure.value.code == "BUDGET_TTS_CHARACTERS_LIMIT"
    assert provider.requests == []


async def test_paid_submit_budget_blocks_before_the_paid_submit(
    tmp_path: Path,
) -> None:
    journal = FakeJournal()
    journal.usage_value = ProjectUsage(paid_submits=1)
    provider = FakeImageTaskProvider()
    project = _image_project(
        {
            "prompt": "A bottle on a counter",
            "image_count": 1,
        }
    )
    step = project.current_step
    assert step is not None

    with pytest.raises(StepBlocked) as failure:
        await _executor(
            tmp_path,
            image_task_provider=provider,
            journal=journal,
            budget_limits=BudgetLimits(max_paid_submits=1),
        ).execute(project, step)

    assert failure.value.code == "BUDGET_PAID_SUBMIT_LIMIT"
    assert provider.submit_count == 0


async def test_resumed_image_task_is_not_blocked_by_budget(tmp_path: Path) -> None:
    journal = FakeJournal()
    journal.usage_value = ProjectUsage(images=1, paid_submits=1)
    project = _image_project(
        {
            "prompt": "A bottle on a counter",
            "image_count": 1,
        }
    )
    step = project.current_step
    assert step is not None
    journal.image_submitted[(project.id, "keyframe_images")] = ImageSubmission(
        provider="fake-image-task",
        model="OG:image2_high",
        task_id="existing-image-task",
    )
    provider = FakeImageTaskProvider()

    await _executor(
        tmp_path,
        image_task_provider=provider,
        journal=journal,
        budget_limits=BudgetLimits(max_images=1, max_paid_submits=1),
    ).execute(project, step)

    assert provider.submit_count == 0


async def test_video_step_fails_closed_when_submit_was_attempted(
    tmp_path: Path,
) -> None:
    journal = FakeJournal()
    project = _at_video_step()
    step = project.current_step
    assert step is not None
    journal.attempted.add((project.id, "seedance_clips"))
    provider = CountingVideoProvider()

    with pytest.raises(StepBlocked) as failure:
        await _executor(tmp_path, video_provider=provider, journal=journal).execute(project, step)

    assert failure.value.code == "VIDEO_SUBMIT_UNRECONCILED"
    assert provider.submit_count == 0


def _asset_project(
    tmp_path: Path,
    *,
    scene: SceneKey,
    step_key: StepKey,
    asset_kind: AssetKind,
    duration_seconds: float | None = 3.0,
    include_asset: bool = True,
) -> VideoProject:
    now = datetime(2026, 11, 8, tzinfo=UTC)
    project_id = uuid4()
    source = tmp_path / str(project_id) / "source" / "upload.mp4"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"source-video")
    asset = VideoProjectAsset(
        id=uuid4(),
        project_id=project_id,
        kind=asset_kind,
        storage_path=str(source.relative_to(tmp_path)),
        sha256="c" * 64,
        mime_type="video/mp4",
        size_bytes=source.stat().st_size,
        duration_seconds=duration_seconds,
        width=720,
        height=1280,
        video_codec="h264",
        has_audio=True,
        created_at=now,
    )
    return VideoProject(
        id=project_id,
        scene=scene,
        title="Asset project",
        brief={"duration_seconds": 10},
        status=VideoProjectStatus.RUNNING,
        steps=(
            VideoProjectStep(
                key=step_key,
                label=step_key.value,
                gate_after=None,
                status=VideoStepStatus.RUNNING,
            ),
        ),
        current_step_index=0,
        revision=2,
        created_at=now,
        updated_at=now,
        assets=(asset,) if include_asset else (),
    )


async def test_s5_vlog_strategy_uses_the_scene_contract(tmp_path: Path) -> None:
    now = datetime(2026, 11, 8, tzinfo=UTC)
    project = VideoProject(
        id=uuid4(),
        scene=SceneKey.S5_BRAND_VLOG,
        title="VLOG",
        brief={
            "product_sku": "Momcozy M5",
            "model_identity": "warm mother",
            "scene": "morning kitchen",
            "story_direction": "day in the life",
        },
        status=VideoProjectStatus.RUNNING,
        steps=(
            VideoProjectStep(
                key=StepKey.VLOG_STRATEGY,
                label="VLOG strategy",
                gate_after=None,
                status=VideoStepStatus.RUNNING,
            ),
        ),
        current_step_index=0,
        revision=2,
        created_at=now,
        updated_at=now,
    )
    provider = FakeTextProvider(
        '{"concept":"Morning routine","locations":["kitchen"],'
        '"product_views":["front","back","side","top","in use","detail"],'
        '"shot_list":["pour coffee"],"notes":""}'
    )
    executor = _executor(tmp_path)
    executor.text_provider = provider
    step = project.current_step
    assert step is not None

    await executor.execute(project, step)

    request = provider.requests[0]
    assert request.json_schema is not None
    assert set(request.json_schema["properties"]) == {
        "concept",
        "locations",
        "product_views",
        "shot_list",
        "notes",
    }
    assert request.json_schema["properties"]["product_views"]["minItems"] == 6
    assert "brand VLOG" in request.user_prompt


async def test_audit_uses_media_quality_facts(tmp_path: Path) -> None:
    now = datetime(2026, 11, 8, tzinfo=UTC)
    project = VideoProject(
        id=uuid4(),
        scene=SceneKey.S4_LIVE_SHOOT,
        title="Audit",
        brief={},
        status=VideoProjectStatus.RUNNING,
        steps=(
            VideoProjectStep(
                key=StepKey.ASSEMBLE_FINAL,
                label="Assemble",
                gate_after=GateKey.FINAL,
                status=VideoStepStatus.COMPLETED,
                output={
                    "data": {
                        "duration_seconds": 4.0,
                        "has_audio": True,
                        "has_subtitles": True,
                        "quality": {
                            "available": True,
                            "mean_volume_db": -16.0,
                            "max_volume_db": -1.0,
                            "silence_seconds": 0.2,
                            "black_seconds": 0.0,
                        },
                    }
                },
            ),
            VideoProjectStep(
                key=StepKey.AUDIT,
                label="Audit",
                gate_after=None,
                status=VideoStepStatus.RUNNING,
            ),
        ),
        current_step_index=1,
        revision=2,
        created_at=now,
        updated_at=now,
    )
    provider = FakeTextProvider('{"verdict":"pass","summary":"ok","findings":[],"notes":""}')
    executor = _executor(tmp_path)
    executor.text_provider = provider
    step = project.current_step
    assert step is not None

    await executor.execute(project, step)

    request = provider.requests[0]
    assert request.json_schema is not None
    assert request.json_schema["properties"]["verdict"]["enum"] == [
        "pass",
        "warn",
        "fail",
    ]
    assert "mean_volume_db" in request.user_prompt
    assert "duration_seconds" in request.user_prompt
    assert "has_subtitles" in request.user_prompt
    assert "audit the final artifact" in request.user_prompt.lower()


async def test_s3_remix_script_uses_the_duration_contract(tmp_path: Path) -> None:
    now = datetime(2026, 11, 8, tzinfo=UTC)
    project = VideoProject(
        id=uuid4(),
        scene=SceneKey.S3_INFLUENCER_REMIX,
        title="Remix",
        brief={
            "product_to_feature": "Bottle warmer",
            "influencer_name": "Creator",
            "duration_seconds": 4,
        },
        status=VideoProjectStatus.RUNNING,
        steps=(
            VideoProjectStep(
                key=StepKey.REMIX_SCRIPT,
                label="Remix script",
                gate_after=GateKey.SCRIPT,
                status=VideoStepStatus.RUNNING,
            ),
        ),
        current_step_index=0,
        revision=2,
        created_at=now,
        updated_at=now,
    )
    provider = FakeTextProvider(
        '{"voiceover":"One short line.","shots":['
        '{"index":1,"duration_seconds":4,"visual":"Kitchen",'
        '"voiceover":"One short line."}],'
        '"summary":"ok","items":[],"notes":""}'
    )
    executor = _executor(tmp_path)
    executor.text_provider = provider
    step = project.current_step
    assert step is not None

    await executor.execute(project, step)

    prompt = provider.requests[0].user_prompt
    assert "speakable in 4.0 seconds" in prompt
    assert "at most" in prompt


async def test_s2_scripts_use_brand_campaign_guidance(tmp_path: Path) -> None:
    now = datetime(2026, 11, 8, tzinfo=UTC)
    project = VideoProject(
        id=uuid4(),
        scene=SceneKey.S2_BRAND_CAMPAIGN,
        title="Campaign",
        brief={
            "brand_package": "Momcozy",
            "campaign_theme": "quiet mornings",
            "key_message": "more time for you",
            "target_audience": "new parents",
            "duration_seconds": 4,
        },
        status=VideoProjectStatus.RUNNING,
        steps=(
            VideoProjectStep(
                key=StepKey.SCRIPTS,
                label="Scripts",
                gate_after=GateKey.SCRIPT,
                status=VideoStepStatus.RUNNING,
            ),
        ),
        current_step_index=0,
        revision=2,
        created_at=now,
        updated_at=now,
    )
    provider = FakeTextProvider(
        '{"voiceover":"More time for you.","shots":['
        '{"index":1,"duration_seconds":4,"visual":"Quiet kitchen",'
        '"voiceover":"More time for you."}],'
        '"summary":"brand film","items":[],"notes":""}'
    )
    executor = _executor(tmp_path)
    executor.text_provider = provider
    step = project.current_step
    assert step is not None

    await executor.execute(project, step)

    request = provider.requests[0]
    assert "brand campaign" in request.user_prompt
    assert "key message" in request.user_prompt
    assert "voiceover" in request.json_schema["properties"]


async def test_s3_video_analysis_requires_an_uploaded_source_video(
    tmp_path: Path,
) -> None:
    project = _asset_project(
        tmp_path,
        scene=SceneKey.S3_INFLUENCER_REMIX,
        step_key=StepKey.VIDEO_ANALYSIS,
        asset_kind=AssetKind.SOURCE_VIDEO,
        include_asset=False,
    )
    step = project.current_step
    assert step is not None

    with pytest.raises(StepBlocked) as failure:
        await _executor(tmp_path).execute(project, step)

    assert failure.value.code == "SCENE_ASSET_REQUIRED"


async def test_s3_video_analysis_sends_keyframes_to_the_text_provider(
    tmp_path: Path,
) -> None:
    project = _asset_project(
        tmp_path,
        scene=SceneKey.S3_INFLUENCER_REMIX,
        step_key=StepKey.VIDEO_ANALYSIS,
        asset_kind=AssetKind.SOURCE_VIDEO,
    )
    step = project.current_step
    assert step is not None
    response = (
        '{"summary":"A creator shows a bottle.","shots":[],"key_visuals":["bottle"],"notes":""}'
    )
    provider = FakeTextProvider(response)
    extractor = FakeFrameExtractor()
    executor = _executor(tmp_path, response, frame_extractor=extractor)
    executor.text_provider = provider

    output = await executor.execute(project, step)

    assert len(extractor.calls) == 1
    assert len(provider.requests[0].image_data_uris) == 1
    assert provider.requests[0].image_data_uris[0].startswith("data:image/jpeg;base64,")
    assert output["analysis_image_count"] == 1


async def test_s4_assembly_requires_uploaded_live_footage(tmp_path: Path) -> None:
    project = _asset_project(
        tmp_path,
        scene=SceneKey.S4_LIVE_SHOOT,
        step_key=StepKey.ASSEMBLE_FINAL,
        asset_kind=AssetKind.LIVE_FOOTAGE,
        include_asset=False,
    )
    step = project.current_step
    assert step is not None

    with pytest.raises(StepBlocked) as failure:
        await _executor(tmp_path).execute(project, step)

    assert failure.value.code == "SCENE_ASSET_REQUIRED"


async def test_assembly_writes_subtitles_cta_and_quality_facts(
    tmp_path: Path,
) -> None:
    now = datetime(2026, 11, 8, tzinfo=UTC)
    project_id = uuid4()
    source = tmp_path / str(project_id) / "source" / "upload.mp4"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"source-video")
    asset = VideoProjectAsset(
        id=uuid4(),
        project_id=project_id,
        kind=AssetKind.LIVE_FOOTAGE,
        storage_path=str(source.relative_to(tmp_path)),
        sha256="c" * 64,
        mime_type="video/mp4",
        size_bytes=source.stat().st_size,
        duration_seconds=3.0,
        width=720,
        height=1280,
        video_codec="h264",
        has_audio=True,
        created_at=now,
    )
    project = VideoProject(
        id=project_id,
        scene=SceneKey.S4_LIVE_SHOOT,
        title="Quality",
        brief={
            "brand_name": "Momcozy",
            "cta_text": "Shop the M5",
            "product_url": "https://example.com/m5",
        },
        status=VideoProjectStatus.RUNNING,
        steps=(
            VideoProjectStep(
                key=StepKey.STORYBOARDS,
                label="Storyboards",
                gate_after=None,
                status=VideoStepStatus.COMPLETED,
                output={
                    "data": {
                        "shots": [
                            {
                                "index": 1,
                                "duration_seconds": 1.5,
                                "visual": "Kitchen",
                                "voiceover": "A quiet morning.",
                                "camera": "Static",
                                "on_screen_text": (
                                    "Quiet mornings Shop the M5 https://example.com/m5"
                                ),
                            },
                            {
                                "index": 2,
                                "duration_seconds": 1.5,
                                "visual": "Counter",
                                "voiceover": "",
                                "camera": "Static",
                                "on_screen_text": ".",
                            },
                        ],
                        "notes": "",
                    }
                },
            ),
            VideoProjectStep(
                key=StepKey.ASSEMBLE_FINAL,
                label="Assemble",
                gate_after=GateKey.FINAL,
                status=VideoStepStatus.RUNNING,
            ),
        ),
        current_step_index=1,
        revision=2,
        created_at=now,
        updated_at=now,
        assets=(asset,),
    )
    step = project.current_step
    assert step is not None
    assembler = FakeAssembler()

    output = await _executor(
        tmp_path,
        assembler=assembler,
        quality_probe=FakeQualityProbe(),
    ).execute(project, step)

    subtitle_path = assembler.requests[0].subtitles_path
    assert subtitle_path is not None
    subtitle_text = subtitle_path.read_text(encoding="utf-8")
    assert "Quiet mornings" in subtitle_text
    assert subtitle_text.count("Shop the M5") == 1
    assert subtitle_text.count("https://example.com/m5") == 1
    data = output["data"]
    assert data["has_subtitles"] is True
    assert data["subtitle_cue_count"] == 2
    assert data["quality"] == {
        "available": True,
        "mean_volume_db": -16.0,
        "max_volume_db": -1.0,
        "silence_seconds": 0.2,
        "black_seconds": 0.0,
        "first_second_black_seconds": 0.0,
        "first_second_black_verdict": "pass",
        "first_second_black_detail": "",
        "has_audio": True,
    }


async def test_s4_assembly_uses_uploaded_live_footage(
    tmp_path: Path,
) -> None:
    project = _asset_project(
        tmp_path,
        scene=SceneKey.S4_LIVE_SHOOT,
        step_key=StepKey.ASSEMBLE_FINAL,
        asset_kind=AssetKind.LIVE_FOOTAGE,
        duration_seconds=3.0,
    )
    step = project.current_step
    assert step is not None
    assembler = FakeAssembler()

    output = await _executor(tmp_path, assembler=assembler).execute(project, step)

    source = tmp_path / project.assets[0].storage_path
    assert assembler.requests[0].clips == (source,)
    assert output["data"]["video_duration_seconds"] == 3.0


async def test_s3_motion_control_passes_url_and_source_frame(
    tmp_path: Path,
) -> None:
    project = _asset_project(
        tmp_path,
        scene=SceneKey.S3_INFLUENCER_REMIX,
        step_key=StepKey.SEEDANCE_CLIPS,
        asset_kind=AssetKind.SOURCE_VIDEO,
        duration_seconds=10.0,
    )
    project = replace(
        project,
        brief={
            **project.brief,
            "motion_video_url": "https://cos.example.test/motion.mp4",
            "resolution": "720p",
            "aspect_ratio": "9:16",
        },
    )
    step = project.current_step
    assert step is not None
    provider = CapturingVideoProvider()
    extractor = FakeFrameExtractor()

    await _executor(
        tmp_path,
        video_provider=provider,
        frame_extractor=extractor,
    ).execute(project, step)

    request = provider.requests[0]
    assert request.motion_video_url == "https://cos.example.test/motion.mp4"
    assert request.first_frame_url is not None
    assert request.first_frame_url.startswith("data:image/jpeg;base64,")
    assert extractor.calls[0][1] == 1


async def test_s3_motion_control_requires_motion_url(tmp_path: Path) -> None:
    project = _asset_project(
        tmp_path,
        scene=SceneKey.S3_INFLUENCER_REMIX,
        step_key=StepKey.SEEDANCE_CLIPS,
        asset_kind=AssetKind.SOURCE_VIDEO,
        duration_seconds=10.0,
    )
    step = project.current_step
    assert step is not None

    with pytest.raises(StepBlocked) as failure:
        await _executor(tmp_path).execute(project, step)

    assert failure.value.code == "MOTION_INPUT_REQUIRED"


async def test_s3_motion_control_requires_first_frame(tmp_path: Path) -> None:
    project = _asset_project(
        tmp_path,
        scene=SceneKey.S3_INFLUENCER_REMIX,
        step_key=StepKey.SEEDANCE_CLIPS,
        asset_kind=AssetKind.SOURCE_VIDEO,
        duration_seconds=10.0,
        include_asset=False,
    )
    project = replace(
        project,
        brief={
            **project.brief,
            "motion_video_url": "https://cos.example.test/motion.mp4",
            "resolution": "720p",
            "aspect_ratio": "9:16",
        },
    )
    step = project.current_step
    assert step is not None

    with pytest.raises(StepBlocked) as failure:
        await _executor(tmp_path).execute(project, step)

    assert failure.value.code == "MOTION_FIRST_FRAME_REQUIRED"


async def test_s3_motion_control_rejects_non_http_url(tmp_path: Path) -> None:
    project = _asset_project(
        tmp_path,
        scene=SceneKey.S3_INFLUENCER_REMIX,
        step_key=StepKey.SEEDANCE_CLIPS,
        asset_kind=AssetKind.SOURCE_VIDEO,
        duration_seconds=10.0,
    )
    project = replace(
        project,
        brief={
            **project.brief,
            "motion_video_url": "ftp://cos.example.test/motion.mp4",
        },
    )
    step = project.current_step
    assert step is not None

    with pytest.raises(StepBlocked) as failure:
        await _executor(tmp_path).execute(project, step)

    assert failure.value.code == "MOTION_URL_INVALID"


async def test_s3_motion_control_rejects_plain_http_url(tmp_path: Path) -> None:
    project = _asset_project(
        tmp_path,
        scene=SceneKey.S3_INFLUENCER_REMIX,
        step_key=StepKey.SEEDANCE_CLIPS,
        asset_kind=AssetKind.SOURCE_VIDEO,
        duration_seconds=10.0,
    )
    project = replace(
        project,
        brief={
            **project.brief,
            "motion_video_url": "http://cos.example.test/motion.mp4",
        },
    )
    step = project.current_step
    assert step is not None

    with pytest.raises(StepBlocked) as failure:
        await _executor(tmp_path).execute(project, step)

    assert failure.value.code == "MOTION_URL_INVALID"
    assert "https" in str(failure.value)


@pytest.mark.parametrize(
    "private_url",
    [
        "https://127.0.0.1/motion.mp4",
        "https://169.254.169.254/latest/meta-data/",
        "https://[::1]/motion.mp4",
    ],
)
async def test_s3_motion_control_rejects_private_ip_url(
    tmp_path: Path,
    private_url: str,
) -> None:
    journal = FakeJournal()
    video_provider = CapturingVideoProvider()
    project = _asset_project(
        tmp_path,
        scene=SceneKey.S3_INFLUENCER_REMIX,
        step_key=StepKey.SEEDANCE_CLIPS,
        asset_kind=AssetKind.SOURCE_VIDEO,
        duration_seconds=10.0,
    )
    project = replace(
        project,
        brief={
            **project.brief,
            "motion_video_url": private_url,
        },
    )
    step = project.current_step
    assert step is not None

    with pytest.raises(StepBlocked) as failure:
        await _executor(
            tmp_path,
            video_provider=video_provider,
            journal=journal,
        ).execute(project, step)

    assert failure.value.code == "MOTION_URL_INVALID"
    assert journal.attempt_states == {}
    assert journal.attempted == set()
    assert journal.submitted == {}
    assert journal.usage_value.paid_submits == 0
    assert video_provider.requests == []


async def test_video_step_fails_closed_on_a_non_integer_duration_brief(
    tmp_path: Path,
) -> None:
    project = _at_video_step()
    project = replace(
        project,
        brief={**project.brief, "duration_seconds": "5s"},
    )
    step = project.current_step
    assert step is not None

    with pytest.raises(StepExecutionFailed) as failure:
        await _executor(tmp_path).execute(project, step)

    assert failure.value.code == "VIDEO_INPUT_INVALID"
    assert "duration_seconds" in str(failure.value)


async def test_assemble_fails_closed_on_non_integer_dimensions_brief(
    tmp_path: Path,
) -> None:
    now = datetime(2026, 11, 7, tzinfo=UTC)
    project_id = uuid4()
    storage_path = f"{project_id}/clips/seedance_clips.mp4"
    (tmp_path / str(project_id) / "clips").mkdir(parents=True)
    (tmp_path / storage_path).write_bytes(b"clip-bytes")
    project = VideoProject(
        id=project_id,
        scene=SceneKey.S1_PRODUCT_DIRECT,
        title="Assemble",
        brief={"width": "wide"},
        status=VideoProjectStatus.RUNNING,
        steps=(
            VideoProjectStep(
                key=StepKey.SEEDANCE_CLIPS,
                label="Clips",
                gate_after=None,
                status=VideoStepStatus.COMPLETED,
                output={"data": {"storage_path": storage_path}},
            ),
            VideoProjectStep(
                key=StepKey.ASSEMBLE_FINAL,
                label="Assemble",
                gate_after=None,
                status=VideoStepStatus.RUNNING,
            ),
        ),
        current_step_index=1,
        revision=3,
        created_at=now,
        updated_at=now,
    )
    step = project.current_step
    assert step is not None

    with pytest.raises(StepExecutionFailed) as failure:
        await _executor(tmp_path).execute(project, step)

    assert failure.value.code == "VIDEO_INPUT_INVALID"
    assert "width" in str(failure.value)


async def test_video_submit_unknown_error_marks_unreconciled_and_blocks(
    tmp_path: Path,
) -> None:
    class UnknownVideoProvider(FakeVideoProvider):
        async def submit(self, request: VideoGenerationRequest) -> VideoSubmission:
            raise VideoProviderUnavailable("timeout", submit_outcome="unknown")

    journal = FakeJournal()
    project = _at_video_step()
    step = project.current_step
    assert step is not None

    with pytest.raises(StepBlocked) as failure:
        await _executor(
            tmp_path,
            video_provider=UnknownVideoProvider(),
            journal=journal,
        ).execute(project, step)

    assert failure.value.code == "VIDEO_SUBMIT_UNRECONCILED"
    assert next(iter(journal.attempt_states.values()))[4] == "unreconciled"
    assert journal.usage_value.paid_submits == 1


async def test_video_submit_not_accepted_4xx_fails_without_burning_units(
    tmp_path: Path,
) -> None:
    class RejectedVideoProvider(FakeVideoProvider):
        async def submit(self, request: VideoGenerationRequest) -> VideoSubmission:
            raise VideoInputUnsupported("bad prompt")

    journal = FakeJournal()
    project = _at_video_step()
    step = project.current_step
    assert step is not None

    with pytest.raises(StepExecutionFailed) as failure:
        await _executor(
            tmp_path,
            video_provider=RejectedVideoProvider(),
            journal=journal,
        ).execute(project, step)

    assert failure.value.code == "VIDEO_INPUT_UNSUPPORTED"
    assert next(iter(journal.attempt_states.values()))[4] == "rejected"
    assert journal.usage_value.paid_submits == 0
    assert journal.usage_value.video_seconds == 0.0
    assert journal.rejected[0]["operation"] == "video"


async def test_tts_submit_not_accepted_and_unknown_outcome_handling(
    tmp_path: Path,
) -> None:
    class RejectedTtsProvider(FakeTtsProvider):
        async def synthesize(self, request: TtsRequest) -> TtsResult:
            raise TtsInputUnsupported("unsupported voice")

    class UnknownTtsProvider(FakeTtsProvider):
        async def synthesize(self, request: TtsRequest) -> TtsResult:
            raise TtsProviderUnavailable("socket closed", submit_outcome="unknown")

    journal = FakeJournal()
    project = _tts_project()
    with pytest.raises(StepExecutionFailed) as rejected:
        await _executor(
            tmp_path,
            tts_provider=RejectedTtsProvider(),
            journal=journal,
        ).execute(project, project.steps[0])

    assert rejected.value.code == "TTS_INPUT_UNSUPPORTED"
    assert journal.usage_value.paid_submits == 0
    assert journal.rejected[0]["operation"] == "tts"

    with pytest.raises(StepBlocked) as unknown:
        await _executor(
            tmp_path,
            tts_provider=UnknownTtsProvider(),
            journal=journal,
        ).execute(project, project.steps[0])

    assert unknown.value.code == "TTS_SUBMIT_UNRECONCILED"
    assert journal.usage_value.paid_submits == 1


async def test_tts_input_digest_scopes_unreconciled_attempts(tmp_path: Path) -> None:
    journal = FakeJournal()
    original = _tts_project()
    original_digest = compute_tts_input_digest(original, default_voice_id="voice-1")
    assert original_digest is not None
    journal.tts_attempt_digests.add((original.id, "tts_audio", original_digest))
    provider = FakeTtsProvider()

    with pytest.raises(StepBlocked) as blocked:
        await _executor(
            tmp_path,
            tts_provider=provider,
            journal=journal,
        ).execute(original, original.steps[0])

    assert blocked.value.code == "TTS_SUBMIT_UNRECONCILED"
    assert provider.requests == []

    changed = replace(original, brief={**original.brief, "voice_id": "voice-2"})
    output = await _executor(
        tmp_path,
        tts_provider=provider,
        journal=journal,
    ).execute(changed, changed.steps[0])

    assert len(provider.requests) == 1
    assert output["data"]["voice_id"] == "voice-2"
