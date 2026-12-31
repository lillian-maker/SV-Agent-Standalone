from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.tenant_guard import resolve_session_tenant
from app.adapters.db.video_project_models import (
    VideoProjectAssetRecord,
    VideoProjectEventRecord,
    VideoProjectRecord,
)
from app.domain.video.assets import AssetKind, VideoProjectAsset
from app.domain.video.projects import (
    FactBindingMode,
    VideoProject,
    VideoProjectRevisionConflict,
    VideoProjectStatus,
    VideoProjectStep,
    VideoStepStatus,
)
from app.domain.video.scenes import SceneKey
from app.ports.video_project_journal import PROVIDER_RECEIPT_EVENT_TYPES


class VideoProjectRepository:
    def __init__(self, session: AsyncSession, *, tenant_id: UUID | None = None) -> None:
        self._session = session
        self._tenant_id = resolve_session_tenant(session, tenant_id)

    async def add(self, project: VideoProject) -> None:
        self._session.add(_record(project, tenant_id=self._tenant_id))
        await self._session.flush()

    async def get(self, project_id: UUID) -> VideoProject | None:
        record = await self._session.scalar(
            select(VideoProjectRecord).where(
                VideoProjectRecord.id == project_id,
                VideoProjectRecord.tenant_id == self._tenant_id,
            )
        )
        if record is None:
            return None
        assets = await self.list_assets(project_id)
        return _entity(record, assets)

    async def hydrate_many(self, records: Sequence[VideoProjectRecord]) -> list[VideoProject]:
        """Batch-hydrate VideoProject entities with their assets scoped strictly to tenant."""
        scoped = [rec for rec in records if rec.tenant_id == self._tenant_id]
        if not scoped:
            return []
        project_ids = [rec.id for rec in scoped]
        asset_records = await self._session.scalars(
            select(VideoProjectAssetRecord)
            .join(VideoProjectRecord, VideoProjectRecord.id == VideoProjectAssetRecord.project_id)
            .where(
                VideoProjectAssetRecord.project_id.in_(project_ids),
                VideoProjectRecord.tenant_id == self._tenant_id,
            )
            .order_by(
                VideoProjectAssetRecord.project_id,
                VideoProjectAssetRecord.created_at,
                VideoProjectAssetRecord.id,
            )
        )
        assets_by_project: dict[UUID, list[VideoProjectAsset]] = {}
        for asset_rec in asset_records:
            assets_by_project.setdefault(asset_rec.project_id, []).append(
                _asset_entity(asset_rec)
            )
        return [
            _entity(rec, tuple(assets_by_project.get(rec.id, ())))
            for rec in scoped
        ]

    async def get_for_update(self, project_id: UUID) -> VideoProject | None:
        record = await self._session.scalar(
            select(VideoProjectRecord)
            .where(
                VideoProjectRecord.id == project_id,
                VideoProjectRecord.tenant_id == self._tenant_id,
            )
            .with_for_update()
        )
        if record is None:
            return None
        assets = await self.list_assets(project_id)
        return _entity(record, assets)

    async def add_asset(self, asset: VideoProjectAsset) -> None:
        owner_id = await self._session.scalar(
            select(VideoProjectRecord.id).where(
                VideoProjectRecord.id == asset.project_id,
                VideoProjectRecord.tenant_id == self._tenant_id,
            )
        )
        if owner_id is None:
            raise LookupError(f"video project {asset.project_id} does not exist")
        self._session.add(_asset_record(asset))
        await self._session.flush()

    async def list_assets(self, project_id: UUID) -> tuple[VideoProjectAsset, ...]:
        records = await self._session.scalars(
            select(VideoProjectAssetRecord)
            .join(VideoProjectRecord, VideoProjectRecord.id == VideoProjectAssetRecord.project_id)
            .where(
                VideoProjectAssetRecord.project_id == project_id,
                VideoProjectRecord.tenant_id == self._tenant_id,
            )
            .order_by(VideoProjectAssetRecord.created_at, VideoProjectAssetRecord.id)
        )
        return tuple(_asset_entity(record) for record in records)

    async def get_asset(self, project_id: UUID, asset_id: UUID) -> VideoProjectAsset | None:
        record = await self._session.scalar(
            select(VideoProjectAssetRecord)
            .join(VideoProjectRecord, VideoProjectRecord.id == VideoProjectAssetRecord.project_id)
            .where(
                VideoProjectAssetRecord.project_id == project_id,
                VideoProjectAssetRecord.id == asset_id,
                VideoProjectRecord.tenant_id == self._tenant_id,
            )
        )
        return _asset_entity(record) if record is not None else None

    async def find_asset_by_digest(
        self,
        project_id: UUID,
        kind: AssetKind,
        sha256: str,
    ) -> VideoProjectAsset | None:
        record = await self._session.scalar(
            select(VideoProjectAssetRecord)
            .join(VideoProjectRecord, VideoProjectRecord.id == VideoProjectAssetRecord.project_id)
            .where(
                VideoProjectAssetRecord.project_id == project_id,
                VideoProjectAssetRecord.kind == kind.value,
                VideoProjectAssetRecord.sha256 == sha256,
                VideoProjectRecord.tenant_id == self._tenant_id,
            )
        )
        return _asset_entity(record) if record is not None else None

    async def save(self, project: VideoProject) -> None:
        current_step = project.current_step
        values: dict[str, Any] = {
            "title": project.title,
            "brief": project.brief,
            "status": project.status.value,
            "steps": [step.to_dict() for step in project.steps],
            "current_step_index": project.current_step_index,
            "revision": project.revision,
            "target_duration_seconds": project.target_duration_seconds,
            "cancel_requested_at": project.cancel_requested_at,
            "cancelled_at": project.cancelled_at,
            "assembly_stale": project.assembly_stale,
            "review_stale": project.review_stale,
            "updated_at": project.updated_at,
        }
        if current_step is None or current_step.status is not VideoStepStatus.RUNNING:
            values["execution_lease_token"] = None
            values["execution_lease_expires_at"] = None
        result = await self._session.execute(
            update(VideoProjectRecord)
            .where(
                VideoProjectRecord.id == project.id,
                VideoProjectRecord.tenant_id == self._tenant_id,
                VideoProjectRecord.revision == project.revision - 1,
            )
            .values(**values)
        )
        if getattr(result, "rowcount", 0) != 1:
            raise VideoProjectRevisionConflict(
                f"video project {project.id} was updated concurrently"
            )

    async def acquire_execution_lease(
        self,
        project_id: UUID,
        *,
        lease_token: UUID,
        ttl_seconds: int,
        now: datetime | None = None,
    ) -> tuple[VideoProject | None, bool]:
        record = await self._session.scalar(
            select(VideoProjectRecord)
            .where(
                VideoProjectRecord.id == project_id,
                VideoProjectRecord.tenant_id == self._tenant_id,
            )
            .with_for_update()
        )
        if record is None:
            return None, False
        assets = await self.list_assets(project_id)
        project = _entity(record, assets)
        step = project.current_step
        if (
            project.status is not VideoProjectStatus.RUNNING
            or step is None
            or step.status is not VideoStepStatus.RUNNING
        ):
            return project, False
        current_time = now or datetime.now(UTC)
        if (
            record.execution_lease_token is not None
            and record.execution_lease_expires_at is not None
            and record.execution_lease_expires_at > current_time
        ):
            return project, False
        record.execution_lease_token = lease_token
        record.execution_lease_expires_at = current_time + timedelta(seconds=ttl_seconds)
        record.execution_attempt_no = record.execution_attempt_no + 1
        record.updated_at = current_time
        await self._session.flush()
        return _entity(record, assets), True

    async def save_with_lease(
        self,
        project: VideoProject,
        *,
        lease_token: UUID,
    ) -> bool:
        result = await self._session.execute(
            update(VideoProjectRecord)
            .where(
                VideoProjectRecord.id == project.id,
                VideoProjectRecord.tenant_id == self._tenant_id,
                VideoProjectRecord.revision == project.revision - 1,
                VideoProjectRecord.execution_lease_token == lease_token,
            )
            .values(
                title=project.title,
                brief=project.brief,
                status=project.status.value,
                steps=[step.to_dict() for step in project.steps],
                current_step_index=project.current_step_index,
                revision=project.revision,
                target_duration_seconds=project.target_duration_seconds,
                cancel_requested_at=project.cancel_requested_at,
                cancelled_at=project.cancelled_at,
                assembly_stale=project.assembly_stale,
                review_stale=project.review_stale,
                execution_lease_token=None,
                execution_lease_expires_at=None,
                updated_at=project.updated_at,
            )
        )
        return getattr(result, "rowcount", 0) == 1

    async def release_execution_lease(
        self,
        project_id: UUID,
        *,
        lease_token: UUID,
    ) -> bool:
        result = await self._session.execute(
            update(VideoProjectRecord)
            .where(
                VideoProjectRecord.id == project_id,
                VideoProjectRecord.tenant_id == self._tenant_id,
                VideoProjectRecord.execution_lease_token == lease_token,
            )
            .values(
                execution_lease_token=None,
                execution_lease_expires_at=None,
            )
        )
        return getattr(result, "rowcount", 0) == 1

    async def get_lease_token_for_update(self, project_id: UUID) -> tuple[bool, UUID | None]:
        record = await self._session.scalar(
            select(VideoProjectRecord)
            .where(
                VideoProjectRecord.id == project_id,
                VideoProjectRecord.tenant_id == self._tenant_id,
            )
            .with_for_update()
        )
        if record is None:
            return False, None
        return True, record.execution_lease_token

    async def update_brief_fields(
        self,
        project_id: UUID,
        updates: Mapping[str, Any],
        *,
        remove_keys: Sequence[str] = (),
        updated_at: datetime | None = None,
    ) -> dict[str, Any]:
        """Atomically patch video_projects.brief under FOR UPDATE without bumping revision."""
        record = await self._session.scalar(
            select(VideoProjectRecord)
            .where(
                VideoProjectRecord.id == project_id,
                VideoProjectRecord.tenant_id == self._tenant_id,
            )
            .with_for_update()
        )
        if record is None:
            raise LookupError(f"video project {project_id} does not exist")
        next_brief = dict(record.brief) if isinstance(record.brief, dict) else {}
        for key in remove_keys:
            next_brief.pop(key, None)
        next_brief.update(updates)
        record.brief = next_brief
        record.updated_at = updated_at or datetime.now(UTC)
        await self._session.flush()
        return next_brief

    async def update_stale_flags(
        self,
        project_id: UUID,
        *,
        assembly_stale: bool | None = None,
        review_stale: bool | None = None,
        updated_at: datetime | None = None,
    ) -> None:
        values: dict[str, Any] = {"updated_at": updated_at or datetime.now(UTC)}
        if assembly_stale is not None:
            values["assembly_stale"] = assembly_stale
        if review_stale is not None:
            values["review_stale"] = review_stale
        await self._session.execute(
            update(VideoProjectRecord)
            .where(
                VideoProjectRecord.id == project_id,
                VideoProjectRecord.tenant_id == self._tenant_id,
            )
            .values(**values)
        )

    async def set_cancel_requested(
        self,
        project_id: UUID,
        *,
        requested_at: datetime,
    ) -> None:
        await self._session.execute(
            update(VideoProjectRecord)
            .where(
                VideoProjectRecord.id == project_id,
                VideoProjectRecord.tenant_id == self._tenant_id,
                VideoProjectRecord.cancel_requested_at.is_(None),
            )
            .values(cancel_requested_at=requested_at, updated_at=requested_at)
        )

    async def list_budget_events(
        self,
        project_id: UUID,
    ) -> list[VideoProjectEventRecord]:
        records = await self._session.scalars(
            select(VideoProjectEventRecord)
            .join(VideoProjectRecord, VideoProjectRecord.id == VideoProjectEventRecord.project_id)
            .where(
                VideoProjectEventRecord.project_id == project_id,
                VideoProjectRecord.tenant_id == self._tenant_id,
                VideoProjectEventRecord.event_type.in_(PROVIDER_RECEIPT_EVENT_TYPES),
            )
            .order_by(VideoProjectEventRecord.sequence)
        )
        return list(records)

    async def append_event(
        self,
        project_id: UUID,
        event_type: str,
        payload: dict[str, Any] | None = None,
        *,
        created_at: datetime | None = None,
    ) -> None:
        owner_id = await self._session.scalar(
            select(VideoProjectRecord.id).where(
                VideoProjectRecord.id == project_id,
                VideoProjectRecord.tenant_id == self._tenant_id,
            )
        )
        if owner_id is None:
            raise LookupError(f"video project {project_id} does not exist")
        self._session.add(
            VideoProjectEventRecord(
                project_id=project_id,
                event_type=event_type,
                payload=payload or {},
                created_at=created_at or datetime.now(UTC),
            )
        )
        await self._session.flush()

    async def list_provider_events(
        self,
        project_id: UUID,
        *,
        limit: int = 200,
    ) -> list[VideoProjectEventRecord]:
        records = await self._session.scalars(
            select(VideoProjectEventRecord)
            .join(VideoProjectRecord, VideoProjectRecord.id == VideoProjectEventRecord.project_id)
            .where(
                VideoProjectEventRecord.project_id == project_id,
                VideoProjectRecord.tenant_id == self._tenant_id,
                VideoProjectEventRecord.event_type.in_(PROVIDER_RECEIPT_EVENT_TYPES),
            )
            .order_by(VideoProjectEventRecord.sequence)
            .limit(limit)
        )
        return list(records)

    async def list_events(
        self,
        project_id: UUID,
        *,
        event_types: tuple[str, ...] | None = None,
        limit: int = 200,
    ) -> list[VideoProjectEventRecord]:
        query = (
            select(VideoProjectEventRecord)
            .join(VideoProjectRecord, VideoProjectRecord.id == VideoProjectEventRecord.project_id)
            .where(
                VideoProjectEventRecord.project_id == project_id,
                VideoProjectRecord.tenant_id == self._tenant_id,
            )
        )
        if event_types is not None:
            query = query.where(VideoProjectEventRecord.event_type.in_(event_types))
        records = await self._session.scalars(
            query.order_by(VideoProjectEventRecord.sequence.desc()).limit(limit)
        )
        return list(reversed(list(records)))

    async def list_recent(self, *, limit: int = 50) -> list[VideoProject]:
        records = list(
            await self._session.scalars(
                select(VideoProjectRecord)
                .where(VideoProjectRecord.tenant_id == self._tenant_id)
                .order_by(VideoProjectRecord.created_at.desc())
                .limit(limit)
            )
        )
        if not records:
            return []
        ids = [record.id for record in records]
        asset_records = await self._session.scalars(
            select(VideoProjectAssetRecord)
            .join(VideoProjectRecord, VideoProjectRecord.id == VideoProjectAssetRecord.project_id)
            .where(
                VideoProjectAssetRecord.project_id.in_(ids),
                VideoProjectRecord.tenant_id == self._tenant_id,
            )
            .order_by(
                VideoProjectAssetRecord.created_at,
                VideoProjectAssetRecord.id,
            )
        )
        by_project: dict[UUID, list[VideoProjectAsset]] = {project_id: [] for project_id in ids}
        for asset in asset_records:
            by_project[asset.project_id].append(_asset_entity(asset))
        return [
            _entity(record, tuple(by_project.get(record.id, ())))
            for record in records
        ]


def _record(project: VideoProject, *, tenant_id: UUID) -> VideoProjectRecord:
    return VideoProjectRecord(
        id=project.id,
        tenant_id=tenant_id,
        product_id=project.product_id,
        fact_snapshot_id=project.fact_snapshot_id,
        fact_binding_mode=project.fact_binding_mode.value,
        selected_fact_ids=[str(item) for item in project.selected_fact_ids],
        excluded_fact_ids=[str(item) for item in project.excluded_fact_ids],
        scene_key=project.scene.value,
        title=project.title,
        brief=project.brief,
        status=project.status.value,
        steps=[step.to_dict() for step in project.steps],
        current_step_index=project.current_step_index,
        revision=project.revision,
        created_by_user_id=project.created_by_user_id,
        source_storyboard_version_id=project.source_storyboard_version_id,
        source_script_version_id=project.source_script_version_id,
        target_duration_seconds=project.target_duration_seconds,
        latest_stream_event_seq=project.latest_stream_event_seq,
        cancel_requested_at=project.cancel_requested_at,
        cancelled_at=project.cancelled_at,
        assembly_stale=project.assembly_stale,
        review_stale=project.review_stale,
        archived_at=project.archived_at,
        context_pointers=dict(project.context_pointers or {}),
        sell_price_card_version=project.sell_price_card_version,
        batch_id=project.batch_id,
        parent_project_id=project.parent_project_id,
        derivation_kind=project.derivation_kind,
        derivation_mode=project.derivation_mode,
        crop_anchor=project.crop_anchor,
        variant_label=project.variant_label,
        variant_spec=dict(project.variant_spec or {}),
        created_at=project.created_at,
        updated_at=project.updated_at,
    )


def _entity(
    record: VideoProjectRecord,
    assets: tuple[VideoProjectAsset, ...] = (),
) -> VideoProject:
    return VideoProject(
        id=record.id,
        scene=SceneKey(record.scene_key),
        title=record.title,
        brief=record.brief,
        status=VideoProjectStatus(record.status),
        steps=tuple(VideoProjectStep.from_dict(step) for step in record.steps),
        current_step_index=record.current_step_index,
        revision=record.revision,
        created_at=record.created_at,
        updated_at=record.updated_at,
        assets=assets,
        product_id=record.product_id,
        fact_snapshot_id=record.fact_snapshot_id,
        fact_binding_mode=FactBindingMode(record.fact_binding_mode),
        selected_fact_ids=tuple(UUID(str(item)) for item in (record.selected_fact_ids or ())),
        excluded_fact_ids=tuple(UUID(str(item)) for item in (record.excluded_fact_ids or ())),
        created_by_user_id=record.created_by_user_id,
        source_storyboard_version_id=record.source_storyboard_version_id,
        source_script_version_id=record.source_script_version_id,
        target_duration_seconds=record.target_duration_seconds,
        latest_stream_event_seq=record.latest_stream_event_seq,
        cancel_requested_at=record.cancel_requested_at,
        cancelled_at=record.cancelled_at,
        assembly_stale=record.assembly_stale,
        review_stale=record.review_stale,
        archived_at=record.archived_at,
        context_pointers=dict(record.context_pointers) if isinstance(record.context_pointers, dict) else {},
        sell_price_card_version=record.sell_price_card_version,
        batch_id=record.batch_id,
        parent_project_id=record.parent_project_id,
        derivation_kind=record.derivation_kind,
        derivation_mode=record.derivation_mode,
        crop_anchor=record.crop_anchor,
        variant_label=record.variant_label,
        variant_spec=dict(record.variant_spec) if isinstance(record.variant_spec, dict) else {},
    )


def _asset_record(asset: VideoProjectAsset) -> VideoProjectAssetRecord:
    return VideoProjectAssetRecord(
        id=asset.id,
        project_id=asset.project_id,
        kind=asset.kind.value,
        storage_path=asset.storage_path,
        sha256=asset.sha256,
        mime_type=asset.mime_type,
        size_bytes=asset.size_bytes,
        duration_seconds=asset.duration_seconds,
        width=asset.width,
        height=asset.height,
        video_codec=asset.video_codec,
        has_audio=asset.has_audio,
        created_at=asset.created_at,
    )


def _asset_entity(record: VideoProjectAssetRecord) -> VideoProjectAsset:
    return VideoProjectAsset(
        id=record.id,
        project_id=record.project_id,
        kind=AssetKind(record.kind),
        storage_path=record.storage_path,
        sha256=record.sha256,
        mime_type=record.mime_type,
        size_bytes=record.size_bytes,
        duration_seconds=record.duration_seconds,
        width=record.width,
        height=record.height,
        video_codec=record.video_codec,
        has_audio=record.has_audio,
        created_at=record.created_at,
    )
