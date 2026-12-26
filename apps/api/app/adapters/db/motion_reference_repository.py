from __future__ import annotations

from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.motion_reference_models import MotionReferencePresetRecord
from app.adapters.db.tenant_guard import resolve_session_tenant


class MotionPresetConflictError(Exception):
    """Raised when a tenant tries to register a duplicate preset_key."""


class MotionReferencePresetRepository:
    """Commit-free repository for tenant-scoped motion reference presets."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def list_active(
        self,
        *,
        tenant_id: UUID | None = None,
    ) -> list[MotionReferencePresetRecord]:
        tid = resolve_session_tenant(self.session, tenant_id)
        stmt = (
            select(MotionReferencePresetRecord)
            .where(
                MotionReferencePresetRecord.tenant_id == tid,
                MotionReferencePresetRecord.is_active.is_(True),
            )
            .order_by(
                MotionReferencePresetRecord.created_at.asc(),
                MotionReferencePresetRecord.preset_key.asc(),
            )
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def get_active_by_key(
        self,
        preset_key: str,
        *,
        tenant_id: UUID | None = None,
    ) -> MotionReferencePresetRecord | None:
        tid = resolve_session_tenant(self.session, tenant_id)
        stmt = select(MotionReferencePresetRecord).where(
            MotionReferencePresetRecord.tenant_id == tid,
            MotionReferencePresetRecord.preset_key == preset_key,
            MotionReferencePresetRecord.is_active.is_(True),
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_active_by_object_key(
        self,
        object_key: str,
        *,
        tenant_id: UUID | None = None,
    ) -> MotionReferencePresetRecord | None:
        tid = resolve_session_tenant(self.session, tenant_id)
        stmt = select(MotionReferencePresetRecord).where(
            MotionReferencePresetRecord.tenant_id == tid,
            MotionReferencePresetRecord.object_key == object_key,
            MotionReferencePresetRecord.is_active.is_(True),
        )
        result = await self.session.execute(stmt)
        return result.scalars().first()

    async def create(
        self,
        *,
        preset_key: str,
        label: str,
        description: str,
        object_key: str,
        storage_scope: str,
        duration_seconds: float,
        tenant_id: UUID | None = None,
    ) -> MotionReferencePresetRecord:
        tid = resolve_session_tenant(self.session, tenant_id)
        record = MotionReferencePresetRecord(
            tenant_id=tid,
            preset_key=preset_key,
            label=label,
            description=description,
            object_key=object_key,
            storage_scope=storage_scope,
            duration_seconds=duration_seconds,
            is_active=True,
        )
        self.session.add(record)
        try:
            await self.session.flush()
        except IntegrityError as exc:
            raise MotionPresetConflictError(
                f"Motion reference preset key {preset_key!r} already exists for this tenant."
            ) from exc
        return record

    async def soft_delete(
        self,
        preset_key: str,
        *,
        tenant_id: UUID | None = None,
    ) -> bool:
        tid = resolve_session_tenant(self.session, tenant_id)
        stmt = (
            update(MotionReferencePresetRecord)
            .where(
                MotionReferencePresetRecord.tenant_id == tid,
                MotionReferencePresetRecord.preset_key == preset_key,
                MotionReferencePresetRecord.is_active.is_(True),
            )
            .values(is_active=False, updated_at=func.now())
        )
        result = await self.session.execute(stmt)
        return bool(getattr(result, "rowcount", 0))
