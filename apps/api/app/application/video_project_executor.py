import json
import shutil
from pathlib import Path
from typing import Any

from app.application.video_generation import (
    VideoGenerationFailed,
    VideoGenerationService,
    VideoGenerationTimeout,
)
from app.domain.video.contracts import video_model, video_route
from app.domain.video.projects import VideoProject, VideoProjectStep
from app.domain.video.scenes import StepKey
from app.ports.media_assembly import MediaAssembler, MediaAssemblyError, MediaAssemblyRequest
from app.ports.media_intake import (
    MediaIntake,
    MediaIntakeError,
    MediaProbe,
    MediaProbeError,
)
from app.ports.text_provider import (
    TextGenerationRequest,
    TextProvider,
    TextProviderError,
)
from app.ports.video_provider import (
    VideoGenerationRequest,
    VideoProvider,
    VideoProviderError,
)


class StepBlocked(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class StepExecutionFailed(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


_IMAGE_STEPS = {StepKey.KEYFRAME_IMAGES, StepKey.THUMBNAIL_IMAGES}
_GENERIC_SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "items": {"type": "array", "items": {"type": "string"}},
        "notes": {"type": "string"},
    },
    "required": ["summary", "items", "notes"],
    "additionalProperties": False,
}
_FAST_SCHEMA = {
    "type": "object",
    "properties": {
        "prompt": {"type": "string"},
        "duration_seconds": {"type": "integer"},
        "resolution": {"type": "string"},
        "aspect_ratio": {"type": "string"},
    },
    "required": ["prompt", "duration_seconds", "resolution", "aspect_ratio"],
    "additionalProperties": False,
}
_VIDEO_PROMPT_SCHEMA = {
    "type": "object",
    "properties": {
        "prompt": {"type": "string"},
        "notes": {"type": "string"},
    },
    "required": ["prompt", "notes"],
    "additionalProperties": False,
}


class VideoProjectStepExecutor:
    def __init__(
        self,
        *,
        text_provider: TextProvider,
        video_provider: VideoProvider,
        intake: MediaIntake,
        probe: MediaProbe,
        assembler: MediaAssembler,
        output_root: Path,
        poll_interval_seconds: float = 5.0,
        max_polls: int = 120,
    ) -> None:
        self.text_provider = text_provider
        self.video_provider = video_provider
        self.intake = intake
        self.probe = probe
        self.assembler = assembler
        self.output_root = output_root
        self.poll_interval_seconds = poll_interval_seconds
        self.max_polls = max_polls

    async def execute(self, project: VideoProject, step: VideoProjectStep) -> dict[str, Any]:
        if step.key in _IMAGE_STEPS:
            raise StepBlocked(
                "IMAGE_PROVIDER_NOT_ENABLED",
                "The selected image services are not enabled in this TokenHub region.",
            )
        if step.key is StepKey.TTS_AUDIO:
            raise StepBlocked(
                "TTS_ENDPOINT_UNAVAILABLE",
                "The domestic TokenHub has no working TTS route.",
            )
        if step.key is StepKey.ASSEMBLE_FINAL:
            return await self._assemble(project)
        if step.key is StepKey.SEEDANCE_CLIPS:
            return await self._video(project)
        return await self._text(project, step)

    async def _text(self, project: VideoProject, step: VideoProjectStep) -> dict[str, Any]:
        try:
            result = await self.text_provider.generate(
                TextGenerationRequest(
                    system_prompt=(
                        "You are one step in an evidence-first short-video workflow. "
                        "Return only JSON matching the schema. Use only the supplied brief "
                        "and previous step outputs. Do not invent product claims."
                    ),
                    user_prompt=_text_prompt(project, step),
                    json_schema=_schema_for(step.key),
                    max_tokens=2500,
                )
            )
        except TextProviderError as exc:
            raise StepExecutionFailed(exc.code, str(exc)) from exc
        try:
            parsed = json.loads(result.content)
        except (json.JSONDecodeError, ValueError) as exc:
            raise StepExecutionFailed(
                "STEP_OUTPUT_INVALID",
                f"{step.key.value} returned non-JSON content.",
            ) from exc
        if not isinstance(parsed, dict):
            raise StepExecutionFailed(
                "STEP_OUTPUT_INVALID",
                f"{step.key.value} returned a non-object JSON value.",
            )
        return {"step": step.key.value, "model": result.model, "data": parsed}

    async def _video(self, project: VideoProject) -> dict[str, Any]:
        route = video_route(project.scene)
        spec = video_model(route.primary)
        if spec.motion_control:
            raise StepBlocked(
                "MOTION_INPUT_REQUIRED",
                "Motion control requires an authorized motion reference video.",
            )
        duration, resolution, aspect_ratio = _video_defaults(project, spec.model_id)
        prompt = _video_prompt(project)
        request = VideoGenerationRequest(
            model=spec.model_id,
            prompt=prompt,
            duration_seconds=duration,
            resolution=resolution,
            aspect_ratio=aspect_ratio,
            idempotency_key=f"project-{project.id}-{StepKey.SEEDANCE_CLIPS.value}",
        )
        clips_dir = self.output_root / str(project.id) / "clips"
        service = VideoGenerationService(
            self.video_provider,
            self.intake,
            self.probe,
            poll_interval_seconds=self.poll_interval_seconds,
            max_polls=self.max_polls,
        )
        try:
            result = await service.generate(request, clips_dir)
        except VideoProviderError as exc:
            raise StepExecutionFailed(exc.code, str(exc)) from exc
        except MediaIntakeError as exc:
            raise StepExecutionFailed(exc.code, str(exc)) from exc
        except MediaProbeError as exc:
            raise StepExecutionFailed(exc.code, str(exc)) from exc
        except VideoGenerationTimeout as exc:
            raise StepExecutionFailed(exc.code, str(exc)) from exc
        except VideoGenerationFailed as exc:
            raise StepExecutionFailed(exc.code, str(exc)) from exc
        stable_path = clips_dir / f"{StepKey.SEEDANCE_CLIPS.value}.mp4"
        shutil.copyfile(result.artifact.path, stable_path)
        return {
            "step": StepKey.SEEDANCE_CLIPS.value,
            "provider": result.submission.provider,
            "model": result.submission.model,
            "data": {
                "prompt": prompt,
                "storage_path": str(stable_path.relative_to(self.output_root)),
                "sha256": result.artifact.sha256,
                "duration_seconds": result.artifact.duration_seconds,
                "width": result.artifact.width,
                "height": result.artifact.height,
                "has_audio": result.artifact.has_audio,
            },
        }

    async def _assemble(self, project: VideoProject) -> dict[str, Any]:
        clips = _clip_paths(project, self.output_root)
        if not clips:
            raise StepBlocked(
                "NO_CLIPS_AVAILABLE",
                "No completed video clips are available to assemble.",
            )
        width = int(project.brief.get("width") or 720)
        height = int(project.brief.get("height") or 1280)
        fps = int(project.brief.get("fps") or 30)
        output_path = self.output_root / str(project.id) / "final.mp4"
        try:
            result = await self.assembler.compose(
                MediaAssemblyRequest(
                    clips=tuple(clips),
                    output_path=output_path,
                    width=width,
                    height=height,
                    fps=fps,
                )
            )
        except MediaAssemblyError as exc:
            raise StepExecutionFailed(exc.code, str(exc)) from exc
        return {
            "step": StepKey.ASSEMBLE_FINAL.value,
            "data": {
                "storage_path": str(result.path.relative_to(self.output_root)),
                "sha256": result.sha256,
                "duration_seconds": result.duration_seconds,
                "width": result.width,
                "height": result.height,
                "has_audio": result.has_audio,
            },
        }


def _schema_for(step_key: StepKey) -> dict[str, Any]:
    if step_key is StepKey.FAST_DRAFT:
        return _FAST_SCHEMA
    if step_key is StepKey.VIDEO_PROMPTS:
        return _VIDEO_PROMPT_SCHEMA
    return _GENERIC_SCHEMA


def _text_prompt(project: VideoProject, step: VideoProjectStep) -> str:
    previous = [
        {"step": item.key.value, "output": item.output}
        for item in project.steps[: project.current_step_index]
        if item.output is not None
    ]
    return (
        f"Scene: {project.scene.value}\n"
        f"Step: {step.label} ({step.key.value})\n"
        f"Brief: {json.dumps(project.brief, ensure_ascii=False)[:4000]}\n"
        f"Previous outputs: {json.dumps(previous, ensure_ascii=False)[:6000]}\n"
        "Produce this step's output as JSON."
    )


def _video_prompt(project: VideoProject) -> str:
    for item in reversed(project.steps[: project.current_step_index]):
        output = item.output
        if not isinstance(output, dict):
            continue
        data = output.get("data")
        if isinstance(data, dict) and isinstance(data.get("prompt"), str):
            return data["prompt"]
        if isinstance(output.get("prompt"), str):
            return output["prompt"]
    brief_prompt = project.brief.get("prompt")
    if isinstance(brief_prompt, str) and brief_prompt.strip():
        return brief_prompt.strip()
    product = project.brief.get("product_name")
    if isinstance(product, str) and product.strip():
        return f"{product}, clean product shot, vertical 9:16, soft light"
    return f"{project.title}, clean product shot, vertical 9:16, soft light"


def _video_defaults(project: VideoProject, model_id: str) -> tuple[int, str, str]:
    defaults = {
        "pixverse-video-c1": (5, "540p", "9:16"),
        "minimax-video-h3": (5, "768P", "9:16"),
        "kling-video-v3": (5, "720p", "9:16"),
        "kling-video-v4": (5, "720p", "9:16"),
    }
    duration, resolution, aspect_ratio = defaults.get(model_id, (5, "720p", "9:16"))
    return (
        int(project.brief.get("duration_seconds") or duration),
        str(project.brief.get("resolution") or resolution),
        str(project.brief.get("aspect_ratio") or aspect_ratio),
    )


def _clip_paths(project: VideoProject, output_root: Path) -> list[Path]:
    paths: list[Path] = []
    for item in project.steps:
        output = item.output
        if not isinstance(output, dict):
            continue
        data = output.get("data")
        if not isinstance(data, dict):
            continue
        storage_path = data.get("storage_path")
        if not isinstance(storage_path, str) or "clips/" not in storage_path:
            continue
        candidate = (output_root / storage_path).resolve()
        if candidate.is_file() and candidate.is_relative_to(output_root):
            paths.append(candidate)
    return paths
