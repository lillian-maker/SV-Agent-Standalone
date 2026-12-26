"""Tenant-scoped commit-free repository for media assets, renditions, and events."""

from __future__ import annotations

import base64
import json
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.media_asset_models import (
    AssetRenditionRecord,
    MediaAssetEventRecord,
    MediaAssetRecord,
)
from app.adapters.db.models import ProductSnapshotRecord, ProductSourceRecord
from app.adapters.db.tenant_guard import resolve_session_tenant
from app.domain.video.media_assets import (
    MediaAssetInvalidCursorError,
    MediaAssetKind,
    MediaAssetReviewVerdict,
    MediaAssetRightsStatus,
)


def encode_media_asset_cursor(created_at: datetime, asset_id: UUID) -> str:
    payload = json.dumps(
        {
            "created_at": created_at.astimezone(UTC).isoformat(),
            "id": str(asset_id),
        },
        separators=(",", ":"),
    ).encode("utf-8")
    return base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")


def decode_media_asset_cursor(cursor: str) -> tuple[datetime, UUID]:
    raw = cursor.strip()
    if not raw or len(raw) > 256:
        raise MediaAssetInvalidCursorError("Invalid pagination cursor.")
    padded = raw + "=" * (-len(raw) % 4)
    try:
        decoded = base64.urlsafe_b64decode(padded.encode("ascii"))
        data = json.loads(decoded.decode("utf-8"))
        if not isinstance(data, dict):
            raise TypeError("cursor payload must be an object")
        created_at = datetime.fromisoformat(str(data["created_at"]))
        if created_at.tzinfo is None:
            created_at = created_at.replace(tzinfo=UTC)
        asset_id = UUID(str(data["id"]))
        return created_at, asset_id
    except Exception as exc:
        raise MediaAssetInvalidCursorError("Invalid pagination cursor.") from exc


class MediaAssetRepository:
    def __init__(self, session: AsyncSession, *, tenant_id: UUID | None = None) -> None:
        self._session = session
        self._tenant_id = resolve_session_tenant(session, tenant_id)

    @property
    def tenant_id(self) -> UUID:
        return self._tenant_id

    async def get(self, asset_id: UUID) -> MediaAssetRecord | None:
        return await self._session.scalar(
            select(MediaAssetRecord).where(
                MediaAssetRecord.id == asset_id,
                MediaAssetRecord.tenant_id == self._tenant_id,
            )
        )

    async def get_for_update(self, asset_id: UUID) -> MediaAssetRecord | None:
        return await self._session.scalar(
            select(MediaAssetRecord)
            .where(
                MediaAssetRecord.id == asset_id,
                MediaAssetRecord.tenant_id == self._tenant_id,
            )
            .with_for_update()
        )

    async def find_by_slot(
        self,
        *,
        source_project_id: UUID,
        step_key: str,
        step_revision: int,
        asset_kind: str,
        artifact_index: int,
    ) -> MediaAssetRecord | None:
        return await self._session.scalar(
            select(MediaAssetRecord).where(
                MediaAssetRecord.tenant_id == self._tenant_id,
                MediaAssetRecord.source_project_id == source_project_id,
                MediaAssetRecord.step_key == step_key,
                MediaAssetRecord.step_revision == step_revision,
                MediaAssetRecord.asset_kind == asset_kind,
                MediaAssetRecord.artifact_index == artifact_index,
            )
        )

    async def find_canonical_by_sha256(self, sha256: str) -> MediaAssetRecord | None:
        return await self._session.scalar(
            select(MediaAssetRecord)
            .where(
                MediaAssetRecord.tenant_id == self._tenant_id,
                MediaAssetRecord.sha256 == sha256,
            )
            .order_by(MediaAssetRecord.created_at.asc(), MediaAssetRecord.id.asc())
            .limit(1)
        )

    async def add_asset(self, record: MediaAssetRecord) -> None:
        record.tenant_id = self._tenant_id
        self._session.add(record)
        await self._session.flush()

    async def add_rendition(self, record: AssetRenditionRecord) -> None:
        self._session.add(record)
        await self._session.flush()

    async def append_event(
        self,
        asset_id: UUID,
        event_type: str,
        *,
        actor_id: str | None = None,
        payload: dict[str, Any] | None = None,
        created_at: datetime | None = None,
    ) -> None:
        owner = await self._session.scalar(
            select(MediaAssetRecord.id).where(
                MediaAssetRecord.id == asset_id,
                MediaAssetRecord.tenant_id == self._tenant_id,
            )
        )
        if owner is None:
            raise LookupError(f"media asset {asset_id} does not exist")
        self._session.add(
            MediaAssetEventRecord(
                asset_id=asset_id,
                event_type=event_type,
                actor_id=actor_id,
                payload=payload or {},
                created_at=created_at or datetime.now(UTC),
            )
        )
        await self._session.flush()

    async def list_renditions(self, asset_id: UUID) -> list[AssetRenditionRecord]:
        rows = await self._session.scalars(
            select(AssetRenditionRecord)
            .join(MediaAssetRecord, MediaAssetRecord.id == AssetRenditionRecord.asset_id)
            .where(
                AssetRenditionRecord.asset_id == asset_id,
                MediaAssetRecord.tenant_id == self._tenant_id,
            )
            .order_by(AssetRenditionRecord.is_primary.desc(), AssetRenditionRecord.created_at.asc())
        )
        return list(rows)

    async def get_rendition(
        self,
        asset_id: UUID,
        rendition_role: str,
    ) -> AssetRenditionRecord | None:
        return await self._session.scalar(
            select(AssetRenditionRecord)
            .join(MediaAssetRecord, MediaAssetRecord.id == AssetRenditionRecord.asset_id)
            .where(
                AssetRenditionRecord.asset_id == asset_id,
                AssetRenditionRecord.rendition_role == rendition_role,
                MediaAssetRecord.tenant_id == self._tenant_id,
            )
        )

    async def list_events(
        self,
        asset_id: UUID,
        *,
        limit: int = 50,
    ) -> list[MediaAssetEventRecord]:
        rows = await self._session.scalars(
            select(MediaAssetEventRecord)
            .join(MediaAssetRecord, MediaAssetRecord.id == MediaAssetEventRecord.asset_id)
            .where(
                MediaAssetEventRecord.asset_id == asset_id,
                MediaAssetRecord.tenant_id == self._tenant_id,
            )
            .order_by(MediaAssetEventRecord.sequence.desc())
            .limit(limit)
        )
        return list(rows)

    async def list_for_project(
        self,
        project_id: UUID,
        *,
        asset_kinds: tuple[str, ...] | None = None,
        for_update: bool = False,
    ) -> list[MediaAssetRecord]:
        stmt = select(MediaAssetRecord).where(
            MediaAssetRecord.tenant_id == self._tenant_id,
            MediaAssetRecord.source_project_id == project_id,
        )
        if asset_kinds is not None:
            stmt = stmt.where(MediaAssetRecord.asset_kind.in_(asset_kinds))
        stmt = stmt.order_by(MediaAssetRecord.created_at.asc(), MediaAssetRecord.id.asc())
        if for_update:
            stmt = stmt.with_for_update()
        return list(await self._session.scalars(stmt))

    async def search(
        self,
        *,
        product_id: UUID | None = None,
        scene_key: str | None = None,
        review_verdict: MediaAssetReviewVerdict | None = None,
        rights_status: MediaAssetRightsStatus | None = None,
        asset_kind: MediaAssetKind | None = None,
        tags: tuple[str, ...] = (),
        created_from: datetime | None = None,
        created_to: datetime | None = None,
        include_archived: bool = False,
        deduplicate: bool = False,
        query_text: str | None = None,
        cursor: str | None = None,
        limit: int = 24,
        now: datetime | None = None,
    ) -> tuple[list[MediaAssetRecord], str | None, bool]:
        current = now or datetime.now(UTC)
        stmt = select(MediaAssetRecord).where(MediaAssetRecord.tenant_id == self._tenant_id)
        if product_id is not None:
            stmt = stmt.where(MediaAssetRecord.product_id == product_id)
        if scene_key is not None:
            stmt = stmt.where(MediaAssetRecord.scene_key == scene_key)
        if review_verdict is not None:
            stmt = stmt.where(MediaAssetRecord.review_verdict == review_verdict.value)
        if asset_kind is not None:
            stmt = stmt.where(MediaAssetRecord.asset_kind == asset_kind.value)
        if rights_status is not None:
            if rights_status is MediaAssetRightsStatus.AUTHORIZED:
                stmt = stmt.where(
                    MediaAssetRecord.rights_status == MediaAssetRightsStatus.AUTHORIZED.value,
                    or_(
                        MediaAssetRecord.rights_expires_at.is_(None),
                        MediaAssetRecord.rights_expires_at > current,
                    ),
                )
            elif rights_status is MediaAssetRightsStatus.EXPIRED:
                stmt = stmt.where(
                    or_(
                        MediaAssetRecord.rights_status == MediaAssetRightsStatus.EXPIRED.value,
                        and_(
                            MediaAssetRecord.rights_status
                            == MediaAssetRightsStatus.AUTHORIZED.value,
                            MediaAssetRecord.rights_expires_at.is_not(None),
                            MediaAssetRecord.rights_expires_at <= current,
                        ),
                    )
                )
            else:
                stmt = stmt.where(MediaAssetRecord.rights_status == rights_status.value)
        if tags:
            stmt = stmt.where(MediaAssetRecord.tags.contains(list(tags)))
        if created_from is not None:
            stmt = stmt.where(MediaAssetRecord.created_at >= created_from)
        if created_to is not None:
            stmt = stmt.where(MediaAssetRecord.created_at <= created_to)
        if not include_archived:
            stmt = stmt.where(MediaAssetRecord.archived_at.is_(None))
        if deduplicate:
            stmt = stmt.where(MediaAssetRecord.content_duplicate_of_id.is_(None))
        if query_text and query_text.strip():
            needle = f"%{query_text.strip()}%"
            stmt = stmt.where(MediaAssetRecord.title.ilike(needle))
        if cursor is not None:
            cursor_created_at, cursor_id = decode_media_asset_cursor(cursor)
            stmt = stmt.where(
                or_(
                    MediaAssetRecord.created_at < cursor_created_at,
                    and_(
                        MediaAssetRecord.created_at == cursor_created_at,
                        MediaAssetRecord.id < cursor_id,
                    ),
                )
            )
        bounded_limit = max(1, min(limit, 100))
        stmt = stmt.order_by(
            MediaAssetRecord.created_at.desc(),
            MediaAssetRecord.id.desc(),
        ).limit(bounded_limit + 1)
        rows = list(await self._session.scalars(stmt))
        has_more = len(rows) > bounded_limit
        page = rows[:bounded_limit]
        next_cursor = (
            encode_media_asset_cursor(page[-1].created_at, page[-1].id)
            if has_more and page
            else None
        )
        return page, next_cursor, has_more

    async def list_filter_products(self) -> list[tuple[UUID, str]]:
        """Return distinct (product_id, title) referenced by this tenant's media assets."""
        product_ids_subq = (
            select(MediaAssetRecord.product_id)
            .where(
                MediaAssetRecord.tenant_id == self._tenant_id,
                MediaAssetRecord.product_id.is_not(None),
            )
            .distinct()
            .subquery()
        )
        latest_snap = (
            select(
                ProductSnapshotRecord.source_id,
                ProductSnapshotRecord.title,
            )
            .distinct(ProductSnapshotRecord.source_id)
            .order_by(
                ProductSnapshotRecord.source_id,
                ProductSnapshotRecord.created_at.desc(),
            )
            .subquery()
        )
        rows = await self._session.execute(
            select(ProductSourceRecord.id, latest_snap.c.title)
            .join(product_ids_subq, product_ids_subq.c.product_id == ProductSourceRecord.id)
            .outerjoin(latest_snap, latest_snap.c.source_id == ProductSourceRecord.id)
            .where(ProductSourceRecord.tenant_id == self._tenant_id)
            .order_by(ProductSourceRecord.retrieved_at.desc())
        )
        return [(pid, str(title or pid)) for pid, title in rows.all()]
