"""Monotonic seller-safe stream event service and execution hooks (seam for B3)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.adapters.db.video_project_repository import VideoProjectRepository
from app.adapters.db.video_shot_repository import VideoShotRepository
from app.domain.video.shots import ShotStatus


@dataclass(frozen=True, slots=True)
class StreamEventEnvelope:
    sequence: int
    project_id: UUID
    event_type: str
    occurred_at: datetime
    payload: dict[str, Any]


class VideoStreamEventService:
    """Commit-free service exposing gap-free monotonic project events for SSE/WS replay."""

    def __init__(self, session: AsyncSession, *, tenant_id: UUID | None = None) -> None:
        self._shots = VideoShotRepository(session, tenant_id=tenant_id)

    async def append(
        self,
        project_id: UUID,
        event_type: str,
        payload: dict[str, Any],
        *,
        occurred_at: datetime | None = None,
    ) -> int:
        return await self._shots.append_stream_event(
            project_id,
            event_type,
            payload,
            occurred_at=occurred_at,
        )

    async def list_after(
        self,
        project_id: UUID,
        *,
        after_sequence: int = 0,
        limit: int = 100,
    ) -> list[StreamEventEnvelope]:
        records = await self._shots.list_stream_events_after(
            project_id,
            after_sequence=after_sequence,
            limit=limit,
        )
        return [
            StreamEventEnvelope(
                sequence=int(r.sequence),
                project_id=r.project_id,
                event_type=r.event_type,
                occurred_at=r.occurred_at,
                payload=dict(r.payload) if isinstance(r.payload, dict) else {},
            )
            for r in records
        ]

    async def latest_sequence(self, project_id: UUID) -> int:
        return await self._shots.latest_stream_event_sequence(project_id)


class DbStreamEventWriter:
    """Session-factory adapter satisfying ports.video_execution_hooks.StreamEventWriter."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        tenant_id: UUID | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._tenant_id = tenant_id

    async def append(
        self,
        project_id: UUID,
        event_type: str,
        payload: dict[str, Any],
    ) -> int:
        async with self._session_factory() as session, session.begin():
            return await VideoShotRepository(
                session, tenant_id=self._tenant_id
            ).append_stream_event(project_id, event_type, payload)


class DbCancellationCheck:
    """Session-factory adapter satisfying ports.video_execution_hooks.CancellationCheck."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        tenant_id: UUID | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._tenant_id = tenant_id

    async def is_cancelled(
        self,
        project_id: UUID,
        *,
        shot_id: UUID | None = None,
    ) -> bool:
        async with self._session_factory() as session:
            project = await VideoProjectRepository(
                session, tenant_id=self._tenant_id
            ).get(project_id)
            if project is None:
                return True
            if project.cancel_requested_at is not None or project.cancelled_at is not None:
                return True
            if shot_id is not None:
                raw_cancel_ids = (
                    project.brief.get("cancel_requested_shot_ids")
                    if isinstance(project.brief, dict)
                    else None
                )
                if isinstance(raw_cancel_ids, list) and str(shot_id) in {
                    str(item) for item in raw_cancel_ids
                }:
                    return True
                shot = await VideoShotRepository(
                    session, tenant_id=self._tenant_id
                ).get_shot(project_id, shot_id, include_archived=True)
                if shot is None or shot.archived_at is not None:
                    return True
                if shot.status is ShotStatus.CANCELLED:
                    return True
            return False
