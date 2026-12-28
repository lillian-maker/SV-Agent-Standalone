from pathlib import Path
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from fastapi.responses import FileResponse, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.session import get_db_session
from app.adapters.storage.tenant_paths import (
    resolve_within_subdir,
    validate_video_generation_storage_path,
)
from app.api.account_context import AccountContextDependency
from app.api.problems import ApiProblem
from app.api.schemas.video_generations import (
    VideoGenerationOutput,
    video_generation_output,
)
from app.application.video_generations import (
    VideoGenerationNotFound,
    VideoGenerationService,
)
from app.settings import settings

router = APIRouter(tags=["video-generations"])


@router.post("/api/v1/video-generations")
async def create_video_generation() -> Response:
    raise ApiProblem(
        status=410,
        code="VIDEO_GENERATIONS_RETIRED",
        title="Video generations write endpoint retired",
        detail=(
            "POST /api/v1/video-generations has been retired because it bypassed "
            "project budgets, outbox dispatch, and quality review. Use "
            "POST /api/v1/video-projects with scene_key='fast_mode' instead."
        ),
    )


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
    account_context: AccountContextDependency,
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
    safe_rel = validate_video_generation_storage_path(
        artifact.storage_path,
        tenant_id=account_context.tenant_id,
        generation_id=generation.id,
    )
    if safe_rel is None:
        raise ApiProblem(
            status=404,
            code="VIDEO_ARTIFACT_NOT_FOUND",
            title="Video artifact not found",
            detail="The stored video artifact is unavailable.",
        )
    output_root = Path(settings.video_output_dir).resolve()
    expected_subdir = (
        f"tenants/{account_context.tenant_id}/{generation.id}"
        if safe_rel.startswith("tenants/")
        else f"{generation.id}"
    )
    path = resolve_within_subdir(output_root, expected_subdir, output_root / safe_rel)
    if path is None:
        raise ApiProblem(
            status=404,
            code="VIDEO_ARTIFACT_NOT_FOUND",
            title="Video artifact not found",
            detail="The stored video artifact is unavailable.",
        )
    if isinstance(session, AsyncSession):
        from app.application.points_ledger import (
            ArtifactWaivedNotDeliverableError,
            PointsLedgerService,
        )

        try:
            await PointsLedgerService(session).assert_file_not_tenant_waiver_blocked(path)
        except ArtifactWaivedNotDeliverableError as exc:
            raise ApiProblem(
                status=409,
                code=exc.code,
                title="Artifact not deliverable",
                detail=str(exc),
            ) from exc
    return FileResponse(
        path,
        media_type=artifact.mime_type,
        filename=f"{generation.id}{path.suffix or '.mp4'}",
    )
