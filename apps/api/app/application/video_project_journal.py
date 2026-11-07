from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.adapters.db.video_project_models import VideoProjectEventRecord
from app.adapters.db.video_project_repository import VideoProjectRepository
from app.domain.video.contracts import VideoTaskState
from app.ports.video_provider import VideoSubmission

_ATTEMPTED = "video.project.video_submit_attempted"
_SUBMITTED = "video.project.video_submitted"


class DbVideoProjectStepJournal:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def submit_attempted(self, project_id: UUID, step_key: str) -> bool:
        async with self._session_factory() as session:
            sequence = await session.scalar(
                select(VideoProjectEventRecord.sequence)
                .where(
                    VideoProjectEventRecord.project_id == project_id,
                    VideoProjectEventRecord.event_type == _ATTEMPTED,
                    VideoProjectEventRecord.payload["step"].astext == step_key,
                )
                .limit(1)
            )
        return sequence is not None

    async def record_submit_attempted(self, project_id: UUID, step_key: str) -> None:
        await self._append(project_id, _ATTEMPTED, {"step": step_key})

    async def submitted_task(self, project_id: UUID, step_key: str) -> VideoSubmission | None:
        async with self._session_factory() as session:
            payload = await session.scalar(
                select(VideoProjectEventRecord.payload)
                .where(
                    VideoProjectEventRecord.project_id == project_id,
                    VideoProjectEventRecord.event_type == _SUBMITTED,
                    VideoProjectEventRecord.payload["step"].astext == step_key,
                )
                .order_by(VideoProjectEventRecord.sequence.desc())
                .limit(1)
            )
        if not isinstance(payload, dict):
            return None
        provider = payload.get("provider")
        model = payload.get("model")
        task_id = payload.get("task_id")
        if (
            not isinstance(provider, str)
            or not provider
            or not isinstance(model, str)
            or not model
            or not isinstance(task_id, str)
            or not task_id
        ):
            return None
        return VideoSubmission(
            provider=provider,
            model=model,
            task_id=task_id,
            state=VideoTaskState.QUEUED,
        )

    async def record_submitted(
        self,
        project_id: UUID,
        step_key: str,
        submission: VideoSubmission,
    ) -> None:
        await self._append(
            project_id,
            _SUBMITTED,
            {
                "step": step_key,
                "provider": submission.provider,
                "model": submission.model,
                "task_id": submission.task_id,
            },
        )

    async def _append(self, project_id: UUID, event_type: str, payload: dict[str, Any]) -> None:
        async with self._session_factory() as session, session.begin():
            await VideoProjectRepository(session).append_event(project_id, event_type, payload)
