"""Commit-free tenant-scoped repository for immutable video delivery envelopes."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.delivery_envelope_models import VideoDeliveryEnvelopeRecord
from app.adapters.db.tenant_guard import resolve_session_tenant
from app.domain.video.context_pointers import project_persisted_context_pointers
from app.domain.video.delivery_envelope import AcceptanceStatus, DeliveryEnvelope


def _to_entity(record: VideoDeliveryEnvelopeRecord, *, tenant_id: UUID) -> DeliveryEnvelope:
    ctx = project_persisted_context_pointers(
        record.context_pointers if isinstance(record.context_pointers, dict) else {},
        authenticated_tenant_id=tenant_id,
    )
    return DeliveryEnvelope(
        artifact_id=record.artifact_id,
        source_project_id=record.project_id,
        case_id=ctx.case_id,
        stage_id=record.stage_id,
        producer_role_label=record.producer_role_label,
        schema_ver=record.schema_ver,
        version=record.version,
        supersedes_artifact_id=record.supersedes_artifact_id,
        content_hash=record.content_hash,
        evidence_refs=tuple(str(item) for item in (record.evidence_refs or ())),
        known_unknowns=tuple(str(item) for item in (record.known_unknowns or ())),
        acceptance_status=record.acceptance_status,  # type: ignore[arg-type]
        context_pointers=ctx,
        created_at=record.created_at,
        ai_disclosure=dict(record.ai_disclosure) if isinstance(record.ai_disclosure, dict) else None,
    )


class DeliveryEnvelopeRepository:
    def __init__(self, session: AsyncSession, *, tenant_id: UUID | None = None) -> None:
        self._session = session
        self._tenant_id = resolve_session_tenant(session, tenant_id)

    async def get_latest(self, project_id: UUID) -> tuple[DeliveryEnvelope, str] | None:
        rec = await self._session.scalar(
            select(VideoDeliveryEnvelopeRecord)
            .where(
                VideoDeliveryEnvelopeRecord.tenant_id == self._tenant_id,
                VideoDeliveryEnvelopeRecord.project_id == project_id,
            )
            .order_by(VideoDeliveryEnvelopeRecord.version.desc())
            .limit(1)
        )
        if rec is None:
            return None
        return _to_entity(rec, tenant_id=self._tenant_id), rec.assembly_storage_path

    async def get_by_content_hash(
        self,
        project_id: UUID,
        content_hash: str,
    ) -> tuple[DeliveryEnvelope, str] | None:
        rec = await self._session.scalar(
            select(VideoDeliveryEnvelopeRecord).where(
                VideoDeliveryEnvelopeRecord.tenant_id == self._tenant_id,
                VideoDeliveryEnvelopeRecord.project_id == project_id,
                VideoDeliveryEnvelopeRecord.content_hash == content_hash,
            )
        )
        if rec is None:
            return None
        return _to_entity(rec, tenant_id=self._tenant_id), rec.assembly_storage_path

    async def list_for_project(self, project_id: UUID) -> list[DeliveryEnvelope]:
        records = await self._session.scalars(
            select(VideoDeliveryEnvelopeRecord)
            .where(
                VideoDeliveryEnvelopeRecord.tenant_id == self._tenant_id,
                VideoDeliveryEnvelopeRecord.project_id == project_id,
            )
            .order_by(VideoDeliveryEnvelopeRecord.version.asc())
        )
        return [_to_entity(rec, tenant_id=self._tenant_id) for rec in records]

    async def add(
        self,
        *,
        project_id: UUID,
        artifact_id: str,
        stage_id: str,
        producer_role_label: str,
        schema_ver: str,
        version: int,
        supersedes_artifact_id: str | None,
        content_hash: str,
        evidence_refs: tuple[str, ...],
        known_unknowns: tuple[str, ...],
        acceptance_status: AcceptanceStatus,
        context_pointers: dict[str, Any],
        assembly_storage_path: str,
        created_at: datetime,
        ai_disclosure: dict[str, Any] | None = None,
    ) -> DeliveryEnvelope:
        record = VideoDeliveryEnvelopeRecord(
            id=uuid4(),
            tenant_id=self._tenant_id,
            project_id=project_id,
            artifact_id=artifact_id,
            stage_id=stage_id,
            producer_role_label=producer_role_label,
            schema_ver=schema_ver,
            version=version,
            supersedes_artifact_id=supersedes_artifact_id,
            content_hash=content_hash,
            evidence_refs=list(evidence_refs),
            known_unknowns=list(known_unknowns),
            acceptance_status=acceptance_status,
            context_pointers=dict(context_pointers),
            assembly_storage_path=assembly_storage_path,
            ai_disclosure=dict(ai_disclosure) if ai_disclosure is not None else None,
            created_at=created_at,
        )
        self._session.add(record)
        await self._session.flush()
        return _to_entity(record, tenant_id=self._tenant_id)
