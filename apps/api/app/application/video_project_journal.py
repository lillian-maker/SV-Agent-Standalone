from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.adapters.db.video_project_models import VideoProjectEventRecord
from app.adapters.db.video_project_repository import VideoProjectRepository
from app.domain.video.budget import ProjectUsage, usage_from_events
from app.domain.video.contracts import VideoTaskState
from app.ports.image_provider import ImageSubmission
from app.ports.video_project_journal import PROVIDER_RECEIPT_EVENT_TYPES
from app.ports.video_provider import VideoSubmission

_ATTEMPTED = "video.project.video_submit_attempted"
_SUBMITTED = "video.project.video_submitted"
_IMAGE_ATTEMPTED = "video.project.image_submit_attempted"
_IMAGE_SUBMITTED = "video.project.image_submitted"
_TTS_ATTEMPTED = "video.project.tts_submit_attempted"
_TTS_COMPLETED = "video.project.tts_completed"
_PROVIDER_COMPLETED = "video.project.provider_completed"


class DbVideoProjectStepJournal:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def usage(self, project_id: UUID) -> ProjectUsage:
        async with self._session_factory() as session:
            rows = await session.execute(
                select(
                    VideoProjectEventRecord.event_type,
                    VideoProjectEventRecord.payload,
                ).where(
                    VideoProjectEventRecord.project_id == project_id,
                    VideoProjectEventRecord.event_type.in_(
                        PROVIDER_RECEIPT_EVENT_TYPES
                    ),
                )
            )
        return usage_from_events(
            (event_type, payload)
            for event_type, payload in rows
        )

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

    async def image_submit_attempted(
        self,
        project_id: UUID,
        step_key: str,
    ) -> bool:
        return await self._has_event(project_id, _IMAGE_ATTEMPTED, step_key)

    async def record_image_submit_attempted(
        self,
        project_id: UUID,
        step_key: str,
        *,
        input_digest: str,
        provider: str,
        model: str,
    ) -> None:
        await self._append(
            project_id,
            _IMAGE_ATTEMPTED,
            {
                "step": step_key,
                "input_digest": input_digest,
                "provider": provider,
                "model": model,
            },
        )

    async def image_submitted_task(
        self,
        project_id: UUID,
        step_key: str,
    ) -> ImageSubmission | None:
        payload = await self._latest_payload(project_id, _IMAGE_SUBMITTED, step_key)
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
        return ImageSubmission(
            provider=provider,
            model=model,
            task_id=task_id,
        )

    async def record_image_submitted(
        self,
        project_id: UUID,
        step_key: str,
        submission: ImageSubmission,
        *,
        input_digest: str,
        units: dict[str, Any],
    ) -> None:
        await self._append(
            project_id,
            _IMAGE_SUBMITTED,
            {
                "step": step_key,
                "input_digest": input_digest,
                "provider": submission.provider,
                "model": submission.model,
                "task_id": submission.task_id,
                "units": units,
            },
        )

    async def tts_attempted(
        self,
        project_id: UUID,
        step_key: str,
    ) -> bool:
        return await self._has_event(project_id, _TTS_ATTEMPTED, step_key)

    async def record_tts_attempted(
        self,
        project_id: UUID,
        step_key: str,
        *,
        input_digest: str,
        provider: str,
        model: str,
    ) -> None:
        await self._append(
            project_id,
            _TTS_ATTEMPTED,
            {
                "step": step_key,
                "input_digest": input_digest,
                "provider": provider,
                "model": model,
            },
        )

    async def tts_completed(
        self,
        project_id: UUID,
        step_key: str,
        input_digest: str,
    ) -> dict[str, Any] | None:
        async with self._session_factory() as session:
            payload = await session.scalar(
                select(VideoProjectEventRecord.payload)
                .where(
                    VideoProjectEventRecord.project_id == project_id,
                    VideoProjectEventRecord.event_type == _TTS_COMPLETED,
                    VideoProjectEventRecord.payload["step"].astext == step_key,
                    VideoProjectEventRecord.payload["input_digest"].astext == input_digest,
                )
                .order_by(VideoProjectEventRecord.sequence.desc())
                .limit(1)
            )
        return payload if isinstance(payload, dict) else None

    async def record_tts_completed(
        self,
        project_id: UUID,
        step_key: str,
        input_digest: str,
        payload: dict[str, Any],
    ) -> None:
        await self._append(
            project_id,
            _TTS_COMPLETED,
            {
                "step": step_key,
                "input_digest": input_digest,
                **payload,
            },
        )

    async def record_provider_completed(
        self,
        project_id: UUID,
        step_key: str,
        payload: dict[str, Any],
    ) -> None:
        await self._append(
            project_id,
            _PROVIDER_COMPLETED,
            {"step": step_key, **payload},
        )

    async def _has_event(
        self,
        project_id: UUID,
        event_type: str,
        step_key: str,
    ) -> bool:
        async with self._session_factory() as session:
            sequence = await session.scalar(
                select(VideoProjectEventRecord.sequence)
                .where(
                    VideoProjectEventRecord.project_id == project_id,
                    VideoProjectEventRecord.event_type == event_type,
                    VideoProjectEventRecord.payload["step"].astext == step_key,
                )
                .limit(1)
            )
        return sequence is not None

    async def _latest_payload(
        self,
        project_id: UUID,
        event_type: str,
        step_key: str,
    ) -> dict[str, Any] | None:
        async with self._session_factory() as session:
            payload = await session.scalar(
                select(VideoProjectEventRecord.payload)
                .where(
                    VideoProjectEventRecord.project_id == project_id,
                    VideoProjectEventRecord.event_type == event_type,
                    VideoProjectEventRecord.payload["step"].astext == step_key,
                )
                .order_by(VideoProjectEventRecord.sequence.desc())
                .limit(1)
            )
        return payload if isinstance(payload, dict) else None

    async def _append(self, project_id: UUID, event_type: str, payload: dict[str, Any]) -> None:
        async with self._session_factory() as session, session.begin():
            await VideoProjectRepository(session).append_event(project_id, event_type, payload)
