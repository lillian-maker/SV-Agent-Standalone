import asyncio
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any, Literal, Protocol, cast

from app.domain.video.contracts import VideoTaskState
from app.domain.video.generation import (
    TERMINAL_STATUSES,
    VideoGeneration,
    VideoGenerationArtifact,
    VideoGenerationStatus,
)
from app.ports.media_intake import (
    MediaIntake,
    MediaIntakeError,
    MediaProbe,
    MediaProbeError,
)
from app.ports.video_provider import (
    VideoGenerationRequest,
    VideoProvider,
    VideoProviderError,
    VideoSubmission,
)

Sleep = Callable[[float], Awaitable[None]]


class VideoGenerationPersister(Protocol):
    async def persist(
        self,
        generation: VideoGeneration,
        event_type: str,
        payload: dict[str, Any],
        *,
        save: bool = True,
    ) -> None: ...


async def run_video_generation(
    generation: VideoGeneration,
    *,
    provider: VideoProvider,
    intake: MediaIntake,
    probe: MediaProbe,
    output_root: Path,
    persister: VideoGenerationPersister,
    submit_attempted: bool,
    poll_interval_seconds: float = 10.0,
    max_polls: int = 60,
    sleep: Sleep = asyncio.sleep,
) -> VideoGeneration:
    if generation.status in TERMINAL_STATUSES:
        return generation

    if generation.status is VideoGenerationStatus.QUEUED:
        if submit_attempted:
            failed = generation.mark_failed(
                error_code="VIDEO_SUBMIT_UNRECONCILED",
                error_message=(
                    "A previous submit may have reached the provider. "
                    "Reconcile the provider task before creating a new generation."
                ),
            )
            await persister.persist(
                failed,
                "video.generation.failed",
                {"error_code": failed.error_code, "error_message": failed.error_message},
            )
            return failed
        await persister.persist(
            generation,
            "video.generation.submit_attempted",
            {"model": generation.model, "fallback_model": generation.fallback_model},
            save=False,
        )
        try:
            submission = await provider.submit(_request(generation))
        except VideoProviderError as exc:
            failed = generation.mark_failed(error_code=exc.code, error_message=str(exc))
            await persister.persist(
                failed,
                "video.generation.failed",
                {"error_code": failed.error_code, "error_message": failed.error_message},
            )
            return failed
        generation = generation.mark_submitted(
            provider=submission.provider,
            provider_task_id=submission.task_id,
            model=submission.model,
        )
        await persister.persist(
            generation,
            "video.generation.submitted",
            {
                "provider": generation.provider,
                "task_id": generation.provider_task_id,
                "model": generation.model,
            },
        )

    if generation.provider is None or generation.provider_task_id is None:
        failed = generation.mark_failed(
            error_code="VIDEO_TASK_UNKNOWN",
            error_message="The submitted provider task id is missing.",
        )
        await persister.persist(
            failed,
            "video.generation.failed",
            {"error_code": failed.error_code, "error_message": failed.error_message},
        )
        return failed

    submission = VideoSubmission(
        provider=generation.provider,
        model=generation.model,
        task_id=generation.provider_task_id,
        state=VideoTaskState.QUEUED,
    )
    for attempt in range(max_polls):
        try:
            status = await provider.get_status(submission)
        except VideoProviderError as exc:
            failed = generation.mark_failed(error_code=exc.code, error_message=str(exc))
            await persister.persist(
                failed,
                "video.generation.failed",
                {"error_code": failed.error_code, "error_message": failed.error_message},
            )
            return failed
        if status.state is VideoTaskState.SUCCEEDED:
            return await _finish_success(
                generation,
                status.output_url,
                intake=intake,
                probe=probe,
                output_root=output_root,
                persister=persister,
            )
        if status.state in (VideoTaskState.FAILED, VideoTaskState.CANCELLED):
            code = status.error_code or (
                "VIDEO_GENERATION_CANCELLED"
                if status.state is VideoTaskState.CANCELLED
                else "VIDEO_GENERATION_FAILED"
            )
            failed = generation.mark_failed(
                error_code=code,
                error_message=status.error_message or "Video generation failed.",
            )
            await persister.persist(
                failed,
                "video.generation.failed",
                {"error_code": failed.error_code, "error_message": failed.error_message},
            )
            return failed
        if (
            status.state is VideoTaskState.RUNNING
            and generation.status is VideoGenerationStatus.SUBMITTED
        ):
            generation = generation.mark_running()
            await persister.persist(
                generation,
                "video.generation.running",
                {"provider_status": status.provider_status},
            )
        if attempt + 1 < max_polls:
            await sleep(poll_interval_seconds)

    failed = generation.mark_failed(
        error_code="VIDEO_GENERATION_TIMEOUT",
        error_message=f"Video task did not finish within {max_polls} polls.",
    )
    await persister.persist(
        failed,
        "video.generation.failed",
        {"error_code": failed.error_code, "error_message": failed.error_message},
    )
    return failed


async def _finish_success(
    generation: VideoGeneration,
    output_url: str | None,
    *,
    intake: MediaIntake,
    probe: MediaProbe,
    output_root: Path,
    persister: VideoGenerationPersister,
) -> VideoGeneration:
    if not output_url:
        failed = generation.mark_failed(
            error_code="VIDEO_OUTPUT_INVALID",
            error_message="The provider reported success without an output URL.",
        )
        await persister.persist(
            failed,
            "video.generation.failed",
            {"error_code": failed.error_code, "error_message": failed.error_message},
        )
        return failed
    try:
        media = await intake.download(output_url, output_root / str(generation.id))
    except MediaIntakeError as exc:
        failed = generation.mark_failed(error_code=exc.code, error_message=str(exc))
        await persister.persist(
            failed,
            "video.generation.failed",
            {"error_code": failed.error_code, "error_message": failed.error_message},
        )
        return failed
    try:
        probe_result = await probe.probe(media)
    except MediaProbeError as exc:
        failed = generation.mark_failed(error_code=exc.code, error_message=str(exc))
        await persister.persist(
            failed,
            "video.generation.failed",
            {"error_code": failed.error_code, "error_message": failed.error_message},
        )
        return failed
    try:
        storage_path = str(media.path.relative_to(output_root))
    except ValueError:
        failed = generation.mark_failed(
            error_code="VIDEO_ARTIFACT_INVALID",
            error_message="The downloaded media escaped the configured output root.",
        )
        await persister.persist(
            failed,
            "video.generation.failed",
            {"error_code": failed.error_code, "error_message": failed.error_message},
        )
        return failed
    artifact = VideoGenerationArtifact(
        storage_path=storage_path,
        sha256=media.sha256,
        mime_type=media.mime_type,
        size_bytes=media.size_bytes,
        duration_seconds=probe_result.duration_seconds,
        width=probe_result.width,
        height=probe_result.height,
        video_codec=probe_result.video_codec,
        has_audio=probe_result.has_audio,
    )
    succeeded = generation.mark_succeeded(artifact)
    await persister.persist(
        succeeded,
        "video.generation.succeeded",
        {
            "storage_path": artifact.storage_path,
            "sha256": artifact.sha256,
            "duration_seconds": artifact.duration_seconds,
            "width": artifact.width,
            "height": artifact.height,
            "has_audio": artifact.has_audio,
        },
    )
    return succeeded


def _request(generation: VideoGeneration) -> VideoGenerationRequest:
    return VideoGenerationRequest(
        model=generation.model,
        prompt=generation.prompt,
        duration_seconds=generation.duration_seconds,
        resolution=generation.resolution,
        aspect_ratio=generation.aspect_ratio,
        audio=generation.audio,
        first_frame_url=generation.inputs.first_frame_url,
        last_frame_url=generation.inputs.last_frame_url,
        reference_image_urls=list(generation.inputs.reference_image_urls),
        reference_video_url=generation.inputs.reference_video_url,
        base_video_url=generation.inputs.base_video_url,
        motion_video_url=generation.inputs.motion_video_url,
        character_orientation=cast(
            Literal["image", "video"],
            generation.inputs.character_orientation,
        ),
        idempotency_key=generation.idempotency_key,
    )
