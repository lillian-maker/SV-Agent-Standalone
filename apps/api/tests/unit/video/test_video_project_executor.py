from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest

from app.adapters.providers.fake_video import FakeVideoProvider
from app.application.video_project_executor import (
    StepBlocked,
    StepExecutionFailed,
    VideoProjectStepExecutor,
)
from app.domain.video.projects import (
    VideoProject,
    VideoProjectStatus,
    VideoProjectStep,
    VideoStepStatus,
)
from app.domain.video.scenes import GateKey, SceneKey, StepKey
from app.ports.media_assembly import MediaAssemblyRequest, MediaAssemblyResult
from app.ports.media_intake import DownloadedMedia, MediaProbeResult
from app.ports.text_provider import TextGenerationRequest, TextGenerationResult


class FakeTextProvider:
    def __init__(self, content: str) -> None:
        self.content = content
        self.requests: list[TextGenerationRequest] = []

    async def generate(self, request: TextGenerationRequest) -> TextGenerationResult:
        self.requests.append(request)
        return TextGenerationResult(model="fake-text", content=self.content)


class FakeIntake:
    async def download(self, _url: str, destination_dir: Path) -> DownloadedMedia:
        destination_dir.mkdir(parents=True, exist_ok=True)
        path = destination_dir / "raw.mp4"
        path.write_bytes(b"clip")
        return DownloadedMedia(
            path=path,
            sha256="a" * 64,
            size_bytes=4,
            mime_type="video/mp4",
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


class FakeAssembler:
    async def compose(self, request: MediaAssemblyRequest) -> MediaAssemblyResult:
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


def _executor(
    tmp_path: Path, text_content: str = '{"summary":"ok","items":[],"notes":""}'
) -> VideoProjectStepExecutor:
    return VideoProjectStepExecutor(
        text_provider=FakeTextProvider(text_content),
        video_provider=FakeVideoProvider(),
        intake=FakeIntake(),
        probe=FakeProbe(),
        assembler=FakeAssembler(),
        output_root=tmp_path,
        poll_interval_seconds=0.01,
        max_polls=3,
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


async def test_image_and_tts_steps_are_blocked(tmp_path: Path) -> None:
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

    tts_project = VideoProject(
        id=uuid4(),
        scene=SceneKey.S1_PRODUCT_DIRECT,
        title="TTS step",
        brief={},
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
    with pytest.raises(StepBlocked) as tts_error:
        await _executor(tmp_path).execute(tts_project, tts_project.steps[0])
    assert tts_error.value.code == "TTS_ENDPOINT_UNAVAILABLE"


async def test_invalid_text_json_fails_the_step(tmp_path: Path) -> None:
    project = _fast_project()
    step = project.current_step
    assert step is not None

    with pytest.raises(StepExecutionFailed) as failure:
        await _executor(tmp_path, "not-json").execute(project, step)

    assert failure.value.code == "STEP_OUTPUT_INVALID"
