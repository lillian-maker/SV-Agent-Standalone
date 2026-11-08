import os
from pathlib import Path
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.background import BackgroundTask

from app.adapters.db.session import get_db_session
from app.adapters.db.video_project_models import VideoProjectEventRecord
from app.adapters.db.video_project_repository import VideoProjectRepository
from app.adapters.media.ffmpeg_contact_sheet import FfmpegContactSheet
from app.adapters.media.ffprobe import FfprobeMediaProbe
from app.api.problems import ApiProblem
from app.api.schemas.video_project_reviews import (
    VideoProjectReviewInput,
    VideoProjectReviewOutput,
    video_project_review_output,
)
from app.api.schemas.video_projects import (
    VideoProjectAssetOutput,
    VideoProjectBudgetOutput,
    VideoProjectDecisionInput,
    VideoProjectInput,
    VideoProjectOutput,
    VideoProjectReceiptOutput,
    VideoProjectSkipInput,
    VideoSceneOutput,
    video_project_asset_output,
    video_project_output,
    video_scene_output,
)
from app.application.video_project_assets import (
    VideoProjectAssetInvalid,
    VideoProjectAssetNotFound,
    VideoProjectAssetService,
    VideoProjectAssetTooLarge,
    VideoProjectAssetTypeUnsupported,
)
from app.application.video_project_reviews import (
    ReviewBundleUnavailable,
    ReviewGateBlocked,
    VideoProjectReviewNotFound,
    VideoProjectReviewService,
)
from app.application.video_projects import (
    VideoProjectCommand,
    VideoProjectNotFound,
    VideoProjectRunner,
    VideoProjectService,
)
from app.domain.video.assets import AssetKind
from app.domain.video.budget import (
    BudgetLimits,
    budget_snapshot,
    usage_from_events,
)
from app.domain.video.projects import (
    InvalidVideoProjectTransition,
    SceneBriefInvalid,
    VideoProject,
    VideoProjectRevisionConflict,
)
from app.domain.video.review import ReviewThresholds
from app.domain.video.scenes import SCENE_CATALOG
from app.ports.media_review import MediaContactSheetError
from app.settings import settings
from app.worker.tasks import run_video_project_step

router = APIRouter(tags=["video-projects"])


def _not_found(exc: Exception) -> ApiProblem:
    return ApiProblem(
        status=404,
        code="VIDEO_PROJECT_NOT_FOUND",
        title="Video project not found",
        detail="The requested video project does not exist.",
    )


def _conflict(exc: Exception) -> ApiProblem:
    return ApiProblem(
        status=409,
        code=getattr(exc, "code", "VIDEO_PROJECT_CONFLICT"),
        title="Video project conflict",
        detail=str(exc),
    )


@router.get(
    "/api/v1/video-scenes",
    response_model=list[VideoSceneOutput],
)
async def list_video_scenes() -> list[VideoSceneOutput]:
    return [video_scene_output(scene) for scene in SCENE_CATALOG]


@router.post(
    "/api/v1/video-projects",
    response_model=VideoProjectOutput,
    status_code=status.HTTP_201_CREATED,
)
async def create_video_project(
    payload: VideoProjectInput,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> VideoProjectOutput:
    try:
        async with session.begin():
            project = await VideoProjectService(session).create(
                VideoProjectCommand(
                    scene=payload.scene_key,
                    title=payload.title,
                    brief=payload.brief,
                )
            )
    except SceneBriefInvalid as exc:
        raise ApiProblem(
            status=422,
            code=exc.code,
            title="Scene input missing",
            detail=str(exc),
        ) from exc
    return video_project_output(project)


@router.get(
    "/api/v1/video-projects",
    response_model=list[VideoProjectOutput],
)
async def list_video_projects(
    session: Annotated[AsyncSession, Depends(get_db_session)],
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[VideoProjectOutput]:
    projects = await VideoProjectService(session).list_recent(limit=limit)
    return [video_project_output(project) for project in projects]


@router.get(
    "/api/v1/video-projects/{project_id}",
    response_model=VideoProjectOutput,
)
async def get_video_project(
    project_id: UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> VideoProjectOutput:
    try:
        project = await VideoProjectService(session).get(project_id)
    except VideoProjectNotFound as exc:
        raise _not_found(exc) from exc
    return video_project_output(project)


@router.post(
    "/api/v1/video-projects/{project_id}/assets",
    response_model=VideoProjectAssetOutput,
    status_code=status.HTTP_201_CREATED,
)
async def upload_project_asset(
    project_id: UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    kind: Annotated[AssetKind, Form()],
    file: Annotated[UploadFile, File()],
) -> VideoProjectAssetOutput:
    output_root = Path(settings.video_project_output_dir).resolve()
    try:
        async with session.begin():
            asset = await VideoProjectAssetService(
                session,
                probe=FfprobeMediaProbe(),
                output_root=output_root,
                max_bytes=settings.video_project_asset_max_bytes,
            ).add(
                project_id,
                kind=kind,
                upload=file,
                filename=file.filename,
                content_type=file.content_type,
            )
    except VideoProjectAssetNotFound as exc:
        raise _not_found(exc) from exc
    except VideoProjectAssetTooLarge as exc:
        raise ApiProblem(
            status=413,
            code=exc.code,
            title="Media asset too large",
            detail=str(exc),
        ) from exc
    except VideoProjectAssetTypeUnsupported as exc:
        raise ApiProblem(
            status=422,
            code=exc.code,
            title="Media asset type unsupported",
            detail=str(exc),
        ) from exc
    except VideoProjectAssetInvalid as exc:
        raise ApiProblem(
            status=422,
            code=exc.code,
            title="Media asset invalid",
            detail=str(exc),
        ) from exc
    return video_project_asset_output(asset)


@router.get("/api/v1/video-projects/{project_id}/assets/{asset_id}/file")
async def download_project_asset(
    project_id: UUID,
    asset_id: UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> FileResponse:
    asset = await VideoProjectRepository(session).get_asset(project_id, asset_id)
    if asset is None:
        raise ApiProblem(
            status=404,
            code="MEDIA_ASSET_NOT_FOUND",
            title="Media asset not found",
            detail="The requested media asset does not exist.",
        )
    output_root = Path(settings.video_project_output_dir).resolve()
    path = (output_root / asset.storage_path).resolve()
    if not path.is_relative_to(output_root) or not path.is_file():
        raise ApiProblem(
            status=404,
            code="MEDIA_ASSET_NOT_FOUND",
            title="Media asset not found",
            detail="The stored media asset is unavailable.",
        )
    return FileResponse(
        path,
        media_type=asset.mime_type,
        filename=f"{asset.id}{path.suffix}",
    )


@router.get(
    "/api/v1/video-projects/{project_id}/budget",
    response_model=VideoProjectBudgetOutput,
)
async def get_project_budget(
    project_id: UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> VideoProjectBudgetOutput:
    try:
        await VideoProjectService(session).get(project_id)
    except VideoProjectNotFound as exc:
        raise _not_found(exc) from exc
    records = await VideoProjectRepository(session).list_provider_events(
        project_id,
        limit=1000,
    )
    usage = usage_from_events(
        (record.event_type, record.payload) for record in records
    )
    snapshot = budget_snapshot(
        BudgetLimits(
            max_images=settings.video_project_budget_max_images,
            max_video_seconds=settings.video_project_budget_max_video_seconds,
            max_tts_characters=settings.video_project_budget_max_tts_characters,
            max_paid_submits=settings.video_project_budget_max_paid_submits,
        ),
        usage,
    )
    remaining = snapshot["remaining"]
    exhausted = any(
        value is not None and value <= 0 for value in remaining.values()
    )
    return VideoProjectBudgetOutput(
        usage=snapshot["usage"],
        limits=snapshot["limits"],
        remaining=remaining,
        exhausted=exhausted,
    )


@router.get(
    "/api/v1/video-projects/{project_id}/review",
    response_model=VideoProjectReviewOutput,
)
async def get_project_review(
    project_id: UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> VideoProjectReviewOutput:
    try:
        review = await _review_service(session).get(project_id)
    except VideoProjectReviewNotFound as exc:
        raise _not_found(exc) from exc
    return video_project_review_output(review)


@router.post(
    "/api/v1/video-projects/{project_id}/review",
    response_model=VideoProjectReviewOutput,
)
async def record_project_review(
    project_id: UUID,
    payload: VideoProjectReviewInput,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> VideoProjectReviewOutput:
    try:
        async with session.begin():
            review = await _review_service(session).record_human_review(
                project_id,
                reviewer=payload.reviewer,
                decision=payload.decision,
                notes=payload.notes,
            )
    except VideoProjectReviewNotFound as exc:
        raise _not_found(exc) from exc
    except ReviewGateBlocked as exc:
        raise ApiProblem(
            status=409,
            code=exc.code,
            title="Review gate blocked",
            detail=str(exc),
        ) from exc
    return video_project_review_output(review)


@router.get("/api/v1/video-projects/{project_id}/review/bundle")
async def download_project_review_bundle(
    project_id: UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> FileResponse:
    try:
        path = await _review_service(session).bundle(project_id)
    except VideoProjectReviewNotFound as exc:
        raise _not_found(exc) from exc
    except ReviewBundleUnavailable as exc:
        raise ApiProblem(
            status=404,
            code=exc.code,
            title="Review bundle unavailable",
            detail=str(exc),
        ) from exc
    except MediaContactSheetError as exc:
        raise ApiProblem(
            status=503,
            code="REVIEW_BUNDLE_UNAVAILABLE",
            title="Review bundle unavailable",
            detail="The contact sheet could not be generated.",
        ) from exc
    return FileResponse(
        path,
        media_type="application/zip",
        filename=f"review-{project_id}.zip",
        background=BackgroundTask(os.unlink, path),
    )


@router.get(
    "/api/v1/video-projects/{project_id}/receipts",
    response_model=list[VideoProjectReceiptOutput],
)
async def list_project_receipts(
    project_id: UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> list[VideoProjectReceiptOutput]:
    try:
        await VideoProjectService(session).get(project_id)
    except VideoProjectNotFound as exc:
        raise _not_found(exc) from exc
    records = await VideoProjectRepository(session).list_provider_events(project_id)
    return [_receipt_output(record) for record in records]


@router.post(
    "/api/v1/video-projects/{project_id}/run-next",
    response_model=VideoProjectOutput,
    status_code=status.HTTP_202_ACCEPTED,
)
async def run_next_step(
    project_id: UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> VideoProjectOutput:
    try:
        async with session.begin():
            project = await VideoProjectRunner(session).start_next(project_id)
    except VideoProjectNotFound as exc:
        raise _not_found(exc) from exc
    except (InvalidVideoProjectTransition, VideoProjectRevisionConflict) as exc:
        raise _conflict(exc) from exc
    try:
        run_video_project_step.delay(str(project.id))
    except Exception as exc:
        try:
            async with session.begin():
                await VideoProjectRunner(session).fail_current(
                    project_id,
                    error_code="VIDEO_PROJECT_DISPATCH_UNAVAILABLE",
                    error_message="The worker could not be notified.",
                )
        except (
            VideoProjectNotFound,
            InvalidVideoProjectTransition,
            VideoProjectRevisionConflict,
        ):
            pass
        raise ApiProblem(
            status=503,
            code="VIDEO_PROJECT_DISPATCH_UNAVAILABLE",
            title="Video project dispatch unavailable",
            detail=(
                "The step was started but the worker could not be notified. "
                "The step is marked failed; retry after the worker is available."
            ),
        ) from exc
    return video_project_output(project)


@router.post(
    "/api/v1/video-projects/{project_id}/skip",
    response_model=VideoProjectOutput,
)
async def skip_current_step(
    project_id: UUID,
    payload: VideoProjectSkipInput,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> VideoProjectOutput:
    try:
        async with session.begin():
            project = await VideoProjectRunner(session).skip_current(project_id, payload.reason)
    except VideoProjectNotFound as exc:
        raise _not_found(exc) from exc
    except (InvalidVideoProjectTransition, VideoProjectRevisionConflict) as exc:
        raise _conflict(exc) from exc
    return video_project_output(project)


@router.post(
    "/api/v1/video-projects/{project_id}/approve",
    response_model=VideoProjectOutput,
)
async def decide_gate(
    project_id: UUID,
    payload: VideoProjectDecisionInput,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> VideoProjectOutput:
    try:
        async with session.begin():
            project = await VideoProjectRunner(session).decide_gate(
                project_id,
                decision=payload.decision,
                rationale=payload.rationale,
            )
    except VideoProjectNotFound as exc:
        raise _not_found(exc) from exc
    except (InvalidVideoProjectTransition, VideoProjectRevisionConflict) as exc:
        raise _conflict(exc) from exc
    return video_project_output(project)


@router.get("/api/v1/video-projects/{project_id}/artifact")
async def download_project_artifact(
    project_id: UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> FileResponse:
    try:
        project = await VideoProjectService(session).get(project_id)
    except VideoProjectNotFound as exc:
        raise _not_found(exc) from exc
    storage_path = _artifact_storage_path(project)
    if storage_path is None:
        raise ApiProblem(
            status=404,
            code="VIDEO_PROJECT_ARTIFACT_NOT_FOUND",
            title="Video project artifact not found",
            detail="This project has no completed media artifact.",
        )
    output_root = Path(settings.video_project_output_dir).resolve()
    path = (output_root / storage_path).resolve()
    if not path.is_relative_to(output_root) or not path.is_file():
        raise ApiProblem(
            status=404,
            code="VIDEO_PROJECT_ARTIFACT_NOT_FOUND",
            title="Video project artifact not found",
            detail="The stored project artifact is unavailable.",
        )
    return FileResponse(
        path,
        media_type="video/mp4",
        filename=f"{project.id}{path.suffix or '.mp4'}",
    )


def _review_service(session: AsyncSession) -> VideoProjectReviewService:
    return VideoProjectReviewService(
        session,
        output_root=Path(settings.video_project_output_dir).resolve(),
        thresholds=ReviewThresholds(
            max_duration_deviation_seconds=settings.review_max_duration_deviation_seconds,
            warn_silence_ratio=settings.review_warn_silence_ratio,
            max_silence_ratio=settings.review_max_silence_ratio,
            max_peak_db=settings.review_max_peak_db,
            max_black_seconds=settings.review_max_black_seconds,
            min_subtitle_cues=settings.review_min_subtitle_cues,
        ),
        contact_sheet=FfmpegContactSheet(),
    )


def _receipt_output(
    record: VideoProjectEventRecord,
) -> VideoProjectReceiptOutput:
    payload = dict(record.payload)
    payload.pop("task_id", None)
    payload.pop("input_digest", None)
    return VideoProjectReceiptOutput(
        sequence=record.sequence,
        event_type=record.event_type,
        payload=payload,
        created_at=record.created_at,
    )


def _artifact_storage_path(project: VideoProject) -> str | None:
    for step in project.steps:
        if step.key.value != "assemble_final":
            continue
        output = step.output
        if isinstance(output, dict):
            data = output.get("data")
            if isinstance(data, dict) and isinstance(data.get("storage_path"), str):
                return data["storage_path"]
    for step in reversed(project.steps):
        output = step.output
        if isinstance(output, dict):
            data = output.get("data")
            if isinstance(data, dict) and isinstance(data.get("storage_path"), str):
                return data["storage_path"]
    return None
