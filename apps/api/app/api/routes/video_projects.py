from pathlib import Path
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from fastapi.responses import FileResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.session import get_db_session
from app.adapters.db.video_project_models import VideoProjectEventRecord
from app.adapters.db.video_project_repository import VideoProjectRepository
from app.api.problems import ApiProblem
from app.api.schemas.video_projects import (
    VideoProjectDecisionInput,
    VideoProjectInput,
    VideoProjectOutput,
    VideoProjectReceiptOutput,
    VideoProjectSkipInput,
    video_project_output,
)
from app.application.video_projects import (
    VideoProjectCommand,
    VideoProjectNotFound,
    VideoProjectRunner,
    VideoProjectService,
)
from app.domain.video.projects import (
    InvalidVideoProjectTransition,
    VideoProject,
    VideoProjectRevisionConflict,
)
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


@router.post(
    "/api/v1/video-projects",
    response_model=VideoProjectOutput,
    status_code=status.HTTP_201_CREATED,
)
async def create_video_project(
    payload: VideoProjectInput,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> VideoProjectOutput:
    async with session.begin():
        project = await VideoProjectService(session).create(
            VideoProjectCommand(
                scene=payload.scene_key,
                title=payload.title,
                brief=payload.brief,
            )
        )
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
