from pathlib import Path
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Response, status
from fastapi.responses import FileResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.session import get_db_session
from app.api.problems import ApiProblem
from app.api.schemas.video_generations import (
    VideoGenerationInput,
    VideoGenerationOutput,
    video_generation_output,
)
from app.application.video_generations import (
    VideoGenerationCommand,
    VideoGenerationIdempotencyConflict,
    VideoGenerationNotFound,
    VideoGenerationService,
)
from app.domain.video.contracts import VideoRequestInvalid
from app.domain.video.generation import TERMINAL_STATUSES, VideoGenerationInputs
from app.settings import settings
from app.worker.tasks import generate_video

router = APIRouter(tags=["video-generations"])


@router.post(
    "/api/v1/video-generations",
    response_model=VideoGenerationOutput,
    status_code=status.HTTP_202_ACCEPTED,
)
async def create_video_generation(
    payload: VideoGenerationInput,
    response: Response,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    idempotency_key: Annotated[
        str,
        Header(alias="Idempotency-Key", min_length=1, max_length=255),
    ],
) -> VideoGenerationOutput:
    try:
        async with session.begin():
            generation, _created = await VideoGenerationService(session).queue(
                VideoGenerationCommand(
                    scene=payload.scene_key,
                    prompt=payload.prompt,
                    duration_seconds=payload.duration_seconds,
                    resolution=payload.resolution,
                    aspect_ratio=payload.aspect_ratio,
                    audio=payload.audio,
                    requested_model=payload.requested_model,
                    inputs=VideoGenerationInputs.from_dict(payload.inputs.model_dump()),
                    idempotency_key=idempotency_key,
                )
            )
    except VideoGenerationIdempotencyConflict as exc:
        raise ApiProblem(
            status=409,
            code="IDEMPOTENCY_CONFLICT",
            title="Idempotency conflict",
            detail="The idempotency key was already used with a different request.",
        ) from exc
    except (VideoRequestInvalid, KeyError, ValueError) as exc:
        raise ApiProblem(
            status=422,
            code="VIDEO_INPUT_UNSUPPORTED",
            title="Video input unsupported",
            detail=str(exc),
        ) from exc
    if generation.status not in TERMINAL_STATUSES:
        try:
            generate_video.delay(str(generation.id))
        except Exception as exc:
            raise ApiProblem(
                status=503,
                code="VIDEO_DISPATCH_UNAVAILABLE",
                title="Video dispatch unavailable",
                detail=(
                    "The video generation was queued but the worker could not be "
                    "notified. Retry with the same idempotency key."
                ),
            ) from exc
    response.headers["Location"] = f"/api/v1/video-generations/{generation.id}"
    return video_generation_output(generation)


@router.get(
    "/api/v1/video-generations/{generation_id}",
    response_model=VideoGenerationOutput,
)
async def get_video_generation(
    generation_id: UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> VideoGenerationOutput:
    try:
        generation = await VideoGenerationService(session).get(generation_id)
    except VideoGenerationNotFound as exc:
        raise ApiProblem(
            status=404,
            code="VIDEO_GENERATION_NOT_FOUND",
            title="Video generation not found",
            detail="The requested video generation does not exist.",
        ) from exc
    return video_generation_output(generation)


@router.get(
    "/api/v1/video-generations",
    response_model=list[VideoGenerationOutput],
)
async def list_video_generations(
    session: Annotated[AsyncSession, Depends(get_db_session)],
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[VideoGenerationOutput]:
    generations = await VideoGenerationService(session).list_recent(limit=limit)
    return [video_generation_output(generation) for generation in generations]


@router.get("/api/v1/video-generations/{generation_id}/artifact")
async def download_video_artifact(
    generation_id: UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> FileResponse:
    try:
        generation = await VideoGenerationService(session).get(generation_id)
    except VideoGenerationNotFound as exc:
        raise ApiProblem(
            status=404,
            code="VIDEO_GENERATION_NOT_FOUND",
            title="Video generation not found",
            detail="The requested video generation does not exist.",
        ) from exc
    artifact = generation.artifact
    if artifact is None:
        raise ApiProblem(
            status=404,
            code="VIDEO_ARTIFACT_NOT_FOUND",
            title="Video artifact not found",
            detail="This video generation has no completed artifact.",
        )
    output_root = Path(settings.video_output_dir).resolve()
    path = (output_root / artifact.storage_path).resolve()
    if not path.is_relative_to(output_root) or not path.is_file():
        raise ApiProblem(
            status=404,
            code="VIDEO_ARTIFACT_NOT_FOUND",
            title="Video artifact not found",
            detail="The stored video artifact is unavailable.",
        )
    return FileResponse(
        path,
        media_type=artifact.mime_type,
        filename=f"{generation.id}{path.suffix or '.mp4'}",
    )
