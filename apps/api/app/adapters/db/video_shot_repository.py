"""Commit-free repository for shots, append-only shot versions, and monotonic stream events."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.tenant_guard import resolve_session_tenant
from app.adapters.db.video_project_models import VideoProjectRecord
from app.adapters.db.video_shot_models import (
    VideoProjectShotRecord,
    VideoProjectShotVersionRecord,
    VideoProjectStreamEventRecord,
)
from app.domain.video.shots import (
    ShotKind,
    ShotStatus,
    TransitionType,
    VideoShot,
    VideoShotVersion,
)
from app.domain.video.stream_events import assert_sanitized_event_payload

ACTIVE_SHOT_VERSION_STATUSES = (ShotStatus.PENDING.value, ShotStatus.GENERATING.value)


class VideoShotRepository:
    """Commit-free, tenant-scoped repository inheriting ownership via video_projects."""

    def __init__(self, session: AsyncSession, *, tenant_id: UUID | None = None) -> None:
        self._session = session
        self._tenant_id = resolve_session_tenant(session, tenant_id)

    async def _require_project_owner(
        self,
        project_id: UUID,
        *,
        for_update: bool = False,
    ) -> VideoProjectRecord:
        query = select(VideoProjectRecord).where(
            VideoProjectRecord.id == project_id,
            VideoProjectRecord.tenant_id == self._tenant_id,
        )
        if for_update:
            query = query.with_for_update()
        record = await self._session.scalar(query)
        if record is None:
            raise LookupError(f"video project {project_id} does not exist")
        return record

    async def add_shots(self, shots: Sequence[VideoShot]) -> None:
        if not shots:
            return
        project_ids = {s.project_id for s in shots}
        for pid in project_ids:
            await self._require_project_owner(pid)
        for shot in shots:
            self._session.add(_shot_record(shot))
        await self._session.flush()

    async def add_shot(self, shot: VideoShot) -> None:
        await self._require_project_owner(shot.project_id)
        self._session.add(_shot_record(shot))
        await self._session.flush()

    async def list_shots(
        self,
        project_id: UUID,
        *,
        include_archived: bool = False,
    ) -> list[VideoShot]:
        conditions = [
            VideoProjectShotRecord.project_id == project_id,
            VideoProjectRecord.tenant_id == self._tenant_id,
        ]
        if not include_archived:
            conditions.append(VideoProjectShotRecord.archived_at.is_(None))
        records = list(
            await self._session.scalars(
                select(VideoProjectShotRecord)
                .join(
                    VideoProjectRecord,
                    VideoProjectRecord.id == VideoProjectShotRecord.project_id,
                )
                .where(*conditions)
                .order_by(VideoProjectShotRecord.position, VideoProjectShotRecord.created_at)
            )
        )
        if not records:
            return []
        version_ids = [r.current_version_id for r in records if r.current_version_id is not None]
        versions_by_id: dict[UUID, VideoProjectShotVersionRecord] = {}
        if version_ids:
            v_records = await self._session.scalars(
                select(VideoProjectShotVersionRecord).where(
                    VideoProjectShotVersionRecord.id.in_(version_ids),
                    VideoProjectShotVersionRecord.project_id == project_id,
                )
            )
            versions_by_id = {v.id: v for v in v_records}
        return [
            _shot_entity(r, versions_by_id.get(r.current_version_id) if r.current_version_id else None)
            for r in records
        ]

    async def list_shots_with_blocked_errors(
        self,
        project_ids: Sequence[UUID],
        *,
        include_archived: bool = False,
    ) -> tuple[dict[UUID, list[VideoShot]], dict[UUID, str]]:
        """Batch-load shots and pending-shot blocking error codes for multiple projects."""
        if not project_ids:
            return {}, {}
        conditions = [
            VideoProjectShotRecord.project_id.in_(list(project_ids)),
            VideoProjectRecord.tenant_id == self._tenant_id,
        ]
        if not include_archived:
            conditions.append(VideoProjectShotRecord.archived_at.is_(None))
        records = list(
            await self._session.scalars(
                select(VideoProjectShotRecord)
                .join(
                    VideoProjectRecord,
                    VideoProjectRecord.id == VideoProjectShotRecord.project_id,
                )
                .where(*conditions)
                .order_by(
                    VideoProjectShotRecord.project_id,
                    VideoProjectShotRecord.position,
                    VideoProjectShotRecord.created_at,
                )
            )
        )
        shots_by_project: dict[UUID, list[VideoShot]] = {pid: [] for pid in project_ids}
        if not records:
            return shots_by_project, {}
        version_ids = [r.current_version_id for r in records if r.current_version_id is not None]
        versions_by_id: dict[UUID, VideoProjectShotVersionRecord] = {}
        blocked_error_by_version_id: dict[UUID, str] = {}
        if version_ids:
            v_records = await self._session.scalars(
                select(VideoProjectShotVersionRecord).where(
                    VideoProjectShotVersionRecord.id.in_(version_ids),
                    VideoProjectShotVersionRecord.project_id.in_(list(project_ids)),
                )
            )
            for v in v_records:
                versions_by_id[v.id] = v
                if v.status == ShotStatus.PENDING.value and v.error_code and (
                    v.error_code == "INSUFFICIENT_CREDITS" or v.error_code.startswith("QUOTA_")
                ):
                    blocked_error_by_version_id[v.id] = str(v.error_code)
        for r in records:
            shots_by_project.setdefault(r.project_id, []).append(
                _shot_entity(
                    r,
                    versions_by_id.get(r.current_version_id) if r.current_version_id else None,
                )
            )
        return shots_by_project, blocked_error_by_version_id

    async def get_shot(
        self,
        project_id: UUID,
        shot_id: UUID,
        *,
        for_update: bool = False,
        include_archived: bool = False,
    ) -> VideoShot | None:
        conditions = [
            VideoProjectShotRecord.project_id == project_id,
            VideoProjectShotRecord.id == shot_id,
            VideoProjectRecord.tenant_id == self._tenant_id,
        ]
        if not include_archived:
            conditions.append(VideoProjectShotRecord.archived_at.is_(None))
        query = (
            select(VideoProjectShotRecord)
            .join(
                VideoProjectRecord,
                VideoProjectRecord.id == VideoProjectShotRecord.project_id,
            )
            .where(*conditions)
        )
        if for_update:
            # Lock only the shot row; VideoProjectRecord is joined solely for tenant scoping.
            query = query.with_for_update(of=VideoProjectShotRecord)
        record = await self._session.scalar(query)
        if record is None:
            return None
        current_version: VideoProjectShotVersionRecord | None = None
        if record.current_version_id is not None:
            current_version = await self._session.scalar(
                select(VideoProjectShotVersionRecord).where(
                    VideoProjectShotVersionRecord.id == record.current_version_id,
                    VideoProjectShotVersionRecord.project_id == project_id,
                )
            )
        return _shot_entity(record, current_version)

    async def get_shot_by_id(
        self,
        shot_id: UUID,
        *,
        for_update: bool = False,
    ) -> VideoShot | None:
        query = (
            select(VideoProjectShotRecord)
            .join(
                VideoProjectRecord,
                VideoProjectRecord.id == VideoProjectShotRecord.project_id,
            )
            .where(
                VideoProjectShotRecord.id == shot_id,
                VideoProjectRecord.tenant_id == self._tenant_id,
            )
        )
        if for_update:
            # Lock only the shot row; VideoProjectRecord is joined solely for tenant scoping.
            query = query.with_for_update(of=VideoProjectShotRecord)
        record = await self._session.scalar(query)
        if record is None:
            return None
        current_version: VideoProjectShotVersionRecord | None = None
        if record.current_version_id is not None:
            current_version = await self._session.scalar(
                select(VideoProjectShotVersionRecord).where(
                    VideoProjectShotVersionRecord.id == record.current_version_id
                )
            )
        return _shot_entity(record, current_version)

    async def update_shot(
        self,
        project_id: UUID,
        shot_id: UUID,
        *,
        values: dict[str, Any],
        updated_at: datetime | None = None,
    ) -> VideoShot | None:
        await self._require_project_owner(project_id)
        payload = {**values, "updated_at": updated_at or datetime.now(UTC)}
        result = await self._session.execute(
            update(VideoProjectShotRecord)
            .where(
                VideoProjectShotRecord.project_id == project_id,
                VideoProjectShotRecord.id == shot_id,
            )
            .values(**payload)
        )
        if getattr(result, "rowcount", 0) != 1:
            return None
        await self._session.flush()
        return await self.get_shot(project_id, shot_id, include_archived=True)

    async def reorder_shots(
        self,
        project_id: UUID,
        ordered_shot_ids: Sequence[UUID],
        *,
        updated_at: datetime | None = None,
    ) -> list[VideoShot]:
        await self._require_project_owner(project_id, for_update=True)
        now = updated_at or datetime.now(UTC)
        # Shift positions above existing max first to avoid partial unique index collisions.
        offset = 10000
        for idx, shot_id in enumerate(ordered_shot_ids, start=1):
            await self._session.execute(
                update(VideoProjectShotRecord)
                .where(
                    VideoProjectShotRecord.project_id == project_id,
                    VideoProjectShotRecord.id == shot_id,
                    VideoProjectShotRecord.archived_at.is_(None),
                )
                .values(position=offset + idx, updated_at=now)
            )
        await self._session.flush()
        for idx, shot_id in enumerate(ordered_shot_ids, start=1):
            await self._session.execute(
                update(VideoProjectShotRecord)
                .where(
                    VideoProjectShotRecord.project_id == project_id,
                    VideoProjectShotRecord.id == shot_id,
                    VideoProjectShotRecord.archived_at.is_(None),
                )
                .values(position=idx, updated_at=now)
            )
        await self._session.flush()
        return await self.list_shots(project_id)

    async def archive_shot(
        self,
        project_id: UUID,
        shot_id: UUID,
        *,
        archived_at: datetime | None = None,
    ) -> list[VideoShot]:
        await self._require_project_owner(project_id, for_update=True)
        now = archived_at or datetime.now(UTC)
        await self._session.execute(
            update(VideoProjectShotRecord)
            .where(
                VideoProjectShotRecord.project_id == project_id,
                VideoProjectShotRecord.id == shot_id,
                VideoProjectShotRecord.archived_at.is_(None),
            )
            .values(archived_at=now, updated_at=now)
        )
        await self._session.flush()
        remaining = await self.list_shots(project_id)
        if remaining:
            return await self.reorder_shots(project_id, [s.id for s in remaining], updated_at=now)
        return []

    async def count_active_versions(self, project_id: UUID) -> int:
        """Count pending/generating shot versions for DB-level concurrency enforcement."""
        await self._require_project_owner(project_id)
        count = await self._session.scalar(
            select(func.count(VideoProjectShotVersionRecord.id))
            .join(
                VideoProjectRecord,
                VideoProjectRecord.id == VideoProjectShotVersionRecord.project_id,
            )
            .where(
                VideoProjectShotVersionRecord.project_id == project_id,
                VideoProjectRecord.tenant_id == self._tenant_id,
                VideoProjectShotVersionRecord.status.in_(ACTIVE_SHOT_VERSION_STATUSES),
            )
        )
        return int(count or 0)

    async def create_shot_version(self, version: VideoShotVersion) -> None:
        await self._require_project_owner(version.project_id)
        self._session.add(_version_record(version))
        await self._session.flush()

    async def get_shot_version(
        self,
        version_id: UUID,
        *,
        for_update: bool = False,
    ) -> VideoShotVersion | None:
        query = (
            select(VideoProjectShotVersionRecord)
            .join(
                VideoProjectRecord,
                VideoProjectRecord.id == VideoProjectShotVersionRecord.project_id,
            )
            .where(
                VideoProjectShotVersionRecord.id == version_id,
                VideoProjectRecord.tenant_id == self._tenant_id,
            )
        )
        if for_update:
            # Lock only the shot version row; VideoProjectRecord is joined solely for tenant
            # scoping (matches acquire_shot_version_lease and avoids FOR KEY SHARE deadlocks).
            query = query.with_for_update(of=VideoProjectShotVersionRecord)
        record = await self._session.scalar(query)
        return _version_entity(record) if record is not None else None

    async def get_active_version_for_shot(self, shot_id: UUID) -> VideoShotVersion | None:
        record = await self._session.scalar(
            select(VideoProjectShotVersionRecord)
            .join(
                VideoProjectRecord,
                VideoProjectRecord.id == VideoProjectShotVersionRecord.project_id,
            )
            .where(
                VideoProjectShotVersionRecord.shot_id == shot_id,
                VideoProjectRecord.tenant_id == self._tenant_id,
                VideoProjectShotVersionRecord.status.in_(
                    (
                        ShotStatus.PENDING.value,
                        ShotStatus.GENERATING.value,
                        ShotStatus.RECONCILING.value,
                    )
                ),
            )
            .limit(1)
        )
        return _version_entity(record) if record is not None else None

    async def list_shot_versions(
        self,
        project_id: UUID,
        shot_id: UUID,
        *,
        limit: int = 50,
    ) -> list[VideoShotVersion]:
        records = await self._session.scalars(
            select(VideoProjectShotVersionRecord)
            .join(
                VideoProjectRecord,
                VideoProjectRecord.id == VideoProjectShotVersionRecord.project_id,
            )
            .where(
                VideoProjectShotVersionRecord.project_id == project_id,
                VideoProjectShotVersionRecord.shot_id == shot_id,
                VideoProjectRecord.tenant_id == self._tenant_id,
            )
            .order_by(VideoProjectShotVersionRecord.version_number.desc())
            .limit(limit)
        )
        return [_version_entity(r) for r in records]

    async def list_project_versions(
        self,
        project_id: UUID,
    ) -> list[VideoShotVersion]:
        records = await self._session.scalars(
            select(VideoProjectShotVersionRecord)
            .join(
                VideoProjectRecord,
                VideoProjectRecord.id == VideoProjectShotVersionRecord.project_id,
            )
            .where(
                VideoProjectShotVersionRecord.project_id == project_id,
                VideoProjectRecord.tenant_id == self._tenant_id,
            )
            .order_by(
                VideoProjectShotVersionRecord.shot_id,
                VideoProjectShotVersionRecord.version_number,
            )
        )
        return [_version_entity(r) for r in records]

    async def update_shot_version(
        self,
        version_id: UUID,
        *,
        values: dict[str, Any],
        updated_at: datetime | None = None,
    ) -> VideoShotVersion | None:
        current = await self.get_shot_version(version_id, for_update=True)
        if current is None:
            return None
        payload = {**values, "updated_at": updated_at or datetime.now(UTC)}
        await self._session.execute(
            update(VideoProjectShotVersionRecord)
            .where(VideoProjectShotVersionRecord.id == version_id)
            .values(**payload)
        )
        await self._session.flush()
        return await self.get_shot_version(version_id)

    async def acquire_shot_version_lease(
        self,
        project_id: UUID,
        version_id: UUID,
        *,
        lease_token: UUID,
        ttl_seconds: int,
        now: datetime | None = None,
    ) -> tuple[VideoShotVersion | None, bool]:
        """Acquire an exclusive execution lease on an active shot version."""
        record = await self._session.scalar(
            select(VideoProjectShotVersionRecord)
            .join(
                VideoProjectRecord,
                VideoProjectRecord.id == VideoProjectShotVersionRecord.project_id,
            )
            .where(
                VideoProjectShotVersionRecord.id == version_id,
                VideoProjectShotVersionRecord.project_id == project_id,
                VideoProjectRecord.tenant_id == self._tenant_id,
            )
            .with_for_update(of=VideoProjectShotVersionRecord)
        )
        if record is None:
            return None, False
        if record.status in (
            ShotStatus.SUCCEEDED.value,
            ShotStatus.FAILED.value,
            ShotStatus.CANCELLED.value,
        ):
            return _version_entity(record), False
        current_time = now or datetime.now(UTC)
        if (
            record.execution_lease_token is not None
            and record.execution_lease_expires_at is not None
            and record.execution_lease_expires_at > current_time
        ):
            return _version_entity(record), False
        record.execution_lease_token = lease_token
        record.execution_lease_expires_at = current_time + timedelta(seconds=ttl_seconds)
        record.updated_at = current_time
        await self._session.flush()
        return _version_entity(record), True

    async def release_shot_version_lease(
        self,
        version_id: UUID,
        *,
        lease_token: UUID,
    ) -> bool:
        result = await self._session.execute(
            update(VideoProjectShotVersionRecord)
            .where(
                VideoProjectShotVersionRecord.id == version_id,
                VideoProjectShotVersionRecord.execution_lease_token == lease_token,
            )
            .values(
                execution_lease_token=None,
                execution_lease_expires_at=None,
            )
        )
        return getattr(result, "rowcount", 0) == 1

    async def append_stream_event(
        self,
        project_id: UUID,
        event_type: str,
        payload: dict[str, Any],
        *,
        occurred_at: datetime | None = None,
    ) -> int:
        """Allocate gap-free monotonic sequence under video_projects FOR UPDATE row lock."""
        assert_sanitized_event_payload(event_type, payload)
        project = await self._require_project_owner(project_id, for_update=True)
        next_seq = int(project.latest_stream_event_seq) + 1
        project.latest_stream_event_seq = next_seq
        event_record = VideoProjectStreamEventRecord(
            project_id=project_id,
            sequence=next_seq,
            event_type=event_type,
            payload=payload,
            occurred_at=occurred_at or datetime.now(UTC),
        )
        self._session.add(event_record)
        await self._session.flush()
        return next_seq

    async def list_stream_events_after(
        self,
        project_id: UUID,
        *,
        after_sequence: int = 0,
        limit: int = 100,
    ) -> list[VideoProjectStreamEventRecord]:
        await self._require_project_owner(project_id)
        records = await self._session.scalars(
            select(VideoProjectStreamEventRecord)
            .join(
                VideoProjectRecord,
                VideoProjectRecord.id == VideoProjectStreamEventRecord.project_id,
            )
            .where(
                VideoProjectStreamEventRecord.project_id == project_id,
                VideoProjectRecord.tenant_id == self._tenant_id,
                VideoProjectStreamEventRecord.sequence > after_sequence,
            )
            .order_by(VideoProjectStreamEventRecord.sequence.asc())
            .limit(limit)
        )
        return list(records)

    async def latest_stream_event_sequence(self, project_id: UUID) -> int:
        record = await self._require_project_owner(project_id)
        return int(record.latest_stream_event_seq)


def _shot_record(shot: VideoShot) -> VideoProjectShotRecord:
    return VideoProjectShotRecord(
        id=shot.id,
        project_id=shot.project_id,
        position=shot.position,
        source_storyboard_shot_index=shot.source_storyboard_shot_index,
        visual_prompt=shot.visual_prompt,
        voiceover_text=shot.voiceover_text,
        caption_text=shot.caption_text,
        duration_seconds=shot.duration_seconds,
        transition_type=shot.transition_type.value,
        transition_duration_seconds=Decimal(f"{shot.transition_duration_seconds:.2f}"),
        bound_fact_ids=[str(item) for item in shot.bound_fact_ids],
        status=shot.status.value,
        current_version_id=shot.current_version_id,
        current_version_number=shot.current_version_number,
        invalidated_downstream=shot.invalidated_downstream,
        shot_kind=shot.shot_kind.value,
        avatar_asset_id=shot.avatar_asset_id,
        avatar_owner_scope=shot.avatar_owner_scope,
        voice_asset_id=shot.voice_asset_id,
        voice_owner_scope=shot.voice_owner_scope,
        locale=shot.locale,
        target_region=shot.target_region,
        lip_sync_enabled=shot.lip_sync_enabled,
        archived_at=shot.archived_at,
        created_at=shot.created_at,
        updated_at=shot.updated_at,
    )


def _shot_entity(
    record: VideoProjectShotRecord,
    current_version: VideoProjectShotVersionRecord | None = None,
) -> VideoShot:
    return VideoShot(
        id=record.id,
        project_id=record.project_id,
        position=record.position,
        source_storyboard_shot_index=record.source_storyboard_shot_index,
        visual_prompt=record.visual_prompt,
        voiceover_text=record.voiceover_text,
        caption_text=record.caption_text,
        duration_seconds=record.duration_seconds,
        transition_type=TransitionType(record.transition_type),
        transition_duration_seconds=float(record.transition_duration_seconds),
        bound_fact_ids=tuple(UUID(str(item)) for item in (record.bound_fact_ids or ())),
        status=ShotStatus(record.status),
        current_version_id=record.current_version_id,
        current_version_number=record.current_version_number,
        invalidated_downstream=record.invalidated_downstream,
        archived_at=record.archived_at,
        created_at=record.created_at,
        updated_at=record.updated_at,
        keyframe_storage_path=(
            current_version.keyframe_storage_path if current_version is not None else None
        ),
        clip_storage_path=(
            current_version.clip_storage_path if current_version is not None else None
        ),
        tts_storage_path=(
            current_version.tts_storage_path if current_version is not None else None
        ),
        credits_settled=(
            int(current_version.credits_settled) if current_version is not None else 0
        ),
        is_legacy_single_clip=False,
        shot_kind=ShotKind(record.shot_kind or ShotKind.STANDARD_GEN.value),
        avatar_asset_id=record.avatar_asset_id,
        avatar_owner_scope=record.avatar_owner_scope,
        voice_asset_id=record.voice_asset_id,
        voice_owner_scope=record.voice_owner_scope,
        locale=record.locale or "zh-CN",
        target_region=record.target_region,
        lip_sync_enabled=bool(record.lip_sync_enabled),
    )


def _version_record(version: VideoShotVersion) -> VideoProjectShotVersionRecord:
    return VideoProjectShotVersionRecord(
        id=version.id,
        shot_id=version.shot_id,
        project_id=version.project_id,
        version_number=version.version_number,
        status=version.status.value,
        prompt_snapshot=version.prompt_snapshot,
        voiceover_snapshot=version.voiceover_snapshot,
        caption_snapshot=version.caption_snapshot,
        duration_seconds=version.duration_seconds,
        requested_provider_duration_seconds=version.requested_provider_duration_seconds,
        bound_fact_ids_snapshot=[str(item) for item in version.bound_fact_ids_snapshot],
        model=version.model,
        resolution=version.resolution,
        aspect_ratio=version.aspect_ratio,
        seed=version.seed,
        consistency_mode=version.consistency_mode,
        degraded_fields=list(version.degraded_fields),
        input_digest=version.input_digest,
        idempotency_key=version.idempotency_key,
        keyframe_storage_path=version.keyframe_storage_path,
        keyframe_sha256=version.keyframe_sha256,
        clip_storage_path=version.clip_storage_path,
        clip_sha256=version.clip_sha256,
        clip_duration_seconds=version.clip_duration_seconds,
        tts_storage_path=version.tts_storage_path,
        tts_sha256=version.tts_sha256,
        tts_duration_seconds=version.tts_duration_seconds,
        credits_reserved=version.credits_reserved,
        credits_settled=version.credits_settled,
        credits_released=version.credits_released,
        error_code=version.error_code,
        error_detail=version.error_detail,
        regenerate_reason=version.regenerate_reason,
        shared_artifact_id=version.shared_artifact_id,
        is_shared_consumer=version.is_shared_consumer,
        crop_anchor=version.crop_anchor,
        shot_kind=version.shot_kind.value,
        avatar_asset_id=version.avatar_asset_id,
        avatar_owner_scope=version.avatar_owner_scope,
        voice_asset_id=version.voice_asset_id,
        voice_owner_scope=version.voice_owner_scope,
        locale=version.locale,
        target_region=version.target_region,
        lip_sync_enabled=version.lip_sync_enabled,
        lip_sync_storage_path=version.lip_sync_storage_path,
        lip_sync_sha256=version.lip_sync_sha256,
        created_at=version.created_at,
        updated_at=version.updated_at,
        finished_at=version.finished_at,
    )


def _version_entity(record: VideoProjectShotVersionRecord) -> VideoShotVersion:
    return VideoShotVersion(
        id=record.id,
        shot_id=record.shot_id,
        project_id=record.project_id,
        version_number=record.version_number,
        status=ShotStatus(record.status),
        prompt_snapshot=record.prompt_snapshot,
        voiceover_snapshot=record.voiceover_snapshot,
        caption_snapshot=record.caption_snapshot,
        duration_seconds=record.duration_seconds,
        requested_provider_duration_seconds=record.requested_provider_duration_seconds,
        bound_fact_ids_snapshot=tuple(
            UUID(str(item)) for item in (record.bound_fact_ids_snapshot or ())
        ),
        model=record.model,
        resolution=record.resolution,
        aspect_ratio=record.aspect_ratio,
        seed=record.seed,
        consistency_mode=record.consistency_mode,
        degraded_fields=tuple(str(item) for item in (record.degraded_fields or ())),
        input_digest=record.input_digest,
        idempotency_key=record.idempotency_key,
        keyframe_storage_path=record.keyframe_storage_path,
        keyframe_sha256=record.keyframe_sha256,
        clip_storage_path=record.clip_storage_path,
        clip_sha256=record.clip_sha256,
        clip_duration_seconds=record.clip_duration_seconds,
        tts_storage_path=record.tts_storage_path,
        tts_sha256=record.tts_sha256,
        tts_duration_seconds=record.tts_duration_seconds,
        credits_reserved=int(record.credits_reserved),
        credits_settled=int(record.credits_settled),
        credits_released=int(record.credits_released),
        error_code=record.error_code,
        error_detail=record.error_detail,
        regenerate_reason=record.regenerate_reason,
        shared_artifact_id=record.shared_artifact_id,
        is_shared_consumer=bool(record.is_shared_consumer),
        crop_anchor=record.crop_anchor,
        shot_kind=ShotKind(record.shot_kind or ShotKind.STANDARD_GEN.value),
        avatar_asset_id=record.avatar_asset_id,
        avatar_owner_scope=record.avatar_owner_scope,
        voice_asset_id=record.voice_asset_id,
        voice_owner_scope=record.voice_owner_scope,
        locale=record.locale or "zh-CN",
        target_region=record.target_region,
        lip_sync_enabled=bool(record.lip_sync_enabled),
        lip_sync_storage_path=record.lip_sync_storage_path,
        lip_sync_sha256=record.lip_sync_sha256,
        created_at=record.created_at,
        updated_at=record.updated_at,
        finished_at=record.finished_at,
    )
