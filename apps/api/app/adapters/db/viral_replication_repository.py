"""Commit-free PostgreSQL repository for viral replication jobs, contracts, artifacts, and outbox."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import and_, desc, func, or_, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.tenant_guard import SYSTEM_QUERY_EXECUTION_OPTION
from app.adapters.db.viral_replication_models import (
    ViralReplicationArtifactRecord,
    ViralReplicationContractRecord,
    ViralReplicationJobRecord,
    ViralReplicationOutboxEventRecord,
)


class ViralReplicationRepository:
    """All methods are strictly commit-free; callers manage transaction boundaries."""

    def __init__(self, session: AsyncSession, *, tenant_id: UUID) -> None:
        self._session = session
        self._tenant_id = tenant_id

    @property
    def tenant_id(self) -> UUID:
        return self._tenant_id

    async def add_job(self, record: ViralReplicationJobRecord) -> ViralReplicationJobRecord:
        self._session.add(record)
        await self._session.flush()
        return record

    async def get_job(
        self, job_id: UUID, *, for_update: bool = False
    ) -> ViralReplicationJobRecord | None:
        stmt = (
            select(ViralReplicationJobRecord)
            .where(
                ViralReplicationJobRecord.tenant_id == self._tenant_id,
                ViralReplicationJobRecord.id == job_id,
            )
            .execution_options(populate_existing=True)
        )
        if for_update:
            stmt = stmt.with_for_update()
        return await self._session.scalar(stmt)

    async def get_job_by_idempotency(
        self, idempotency_key: str
    ) -> ViralReplicationJobRecord | None:
        return await self._session.scalar(
            select(ViralReplicationJobRecord).where(
                ViralReplicationJobRecord.tenant_id == self._tenant_id,
                ViralReplicationJobRecord.idempotency_key == idempotency_key,
            )
        )

    async def list_jobs(
        self,
        *,
        limit: int = 20,
        cursor_updated_at: datetime | None = None,
        cursor_id: UUID | None = None,
    ) -> list[ViralReplicationJobRecord]:
        stmt = select(ViralReplicationJobRecord).where(
            ViralReplicationJobRecord.tenant_id == self._tenant_id
        )
        if cursor_updated_at is not None and cursor_id is not None:
            stmt = stmt.where(
                tuple_(ViralReplicationJobRecord.updated_at, ViralReplicationJobRecord.id)
                < (cursor_updated_at, cursor_id)
            )
        stmt = stmt.order_by(
            desc(ViralReplicationJobRecord.updated_at),
            desc(ViralReplicationJobRecord.id),
        ).limit(max(1, min(limit, 100)) + 1)
        return list(await self._session.scalars(stmt))

    async def get_contract(self, job_id: UUID) -> ViralReplicationContractRecord | None:
        return await self._session.scalar(
            select(ViralReplicationContractRecord)
            .join(
                ViralReplicationJobRecord,
                ViralReplicationContractRecord.job_id == ViralReplicationJobRecord.id,
            )
            .where(
                ViralReplicationJobRecord.tenant_id == self._tenant_id,
                ViralReplicationContractRecord.job_id == job_id,
            )
            .execution_options(populate_existing=True)
        )

    async def add_contract(
        self, record: ViralReplicationContractRecord
    ) -> ViralReplicationContractRecord:
        self._session.add(record)
        await self._session.flush()
        return record

    async def add_artifact(
        self,
        *,
        job_id: UUID,
        artifact_type: str,
        schema_version: str,
        content_digest: str,
        payload: dict[str, Any],
        version: int = 1,
        now: datetime | None = None,
    ) -> ViralReplicationArtifactRecord:
        record = ViralReplicationArtifactRecord(
            id=uuid4(),
            job_id=job_id,
            artifact_type=artifact_type,
            version=version,
            schema_version=schema_version,
            content_digest=content_digest,
            payload=payload,
            created_at=now or datetime.now(UTC),
        )
        self._session.add(record)
        await self._session.flush()
        return record

    async def list_artifacts(self, job_id: UUID) -> list[ViralReplicationArtifactRecord]:
        return list(
            await self._session.scalars(
                select(ViralReplicationArtifactRecord)
                .join(
                    ViralReplicationJobRecord,
                    ViralReplicationArtifactRecord.job_id == ViralReplicationJobRecord.id,
                )
                .where(
                    ViralReplicationJobRecord.tenant_id == self._tenant_id,
                    ViralReplicationArtifactRecord.job_id == job_id,
                )
                .order_by(
                    ViralReplicationArtifactRecord.created_at.asc(),
                    ViralReplicationArtifactRecord.version.asc(),
                )
            )
        )

    async def get_latest_artifact(
        self, job_id: UUID, artifact_type: str
    ) -> ViralReplicationArtifactRecord | None:
        return await self._session.scalar(
            select(ViralReplicationArtifactRecord)
            .join(
                ViralReplicationJobRecord,
                ViralReplicationArtifactRecord.job_id == ViralReplicationJobRecord.id,
            )
            .where(
                ViralReplicationJobRecord.tenant_id == self._tenant_id,
                ViralReplicationArtifactRecord.job_id == job_id,
                ViralReplicationArtifactRecord.artifact_type == artifact_type,
            )
            .order_by(desc(ViralReplicationArtifactRecord.version))
            .limit(1)
        )

    async def enqueue_outbox_event(
        self,
        *,
        job_id: UUID,
        event_type: str,
        task_name: str,
        now: datetime | None = None,
    ) -> ViralReplicationOutboxEventRecord:
        existing = await self._session.scalar(
            select(ViralReplicationOutboxEventRecord).where(
                ViralReplicationOutboxEventRecord.job_id == job_id,
                ViralReplicationOutboxEventRecord.event_type == event_type,
            )
        )
        if existing is not None:
            return existing
        current = now or datetime.now(UTC)
        rec = ViralReplicationOutboxEventRecord(
            id=uuid4(),
            tenant_id=self._tenant_id,
            job_id=job_id,
            event_type=event_type,
            task_name=task_name,
            delivery_state="pending",
            delivery_attempt_count=0,
            next_attempt_at=current,
            created_at=current,
            updated_at=current,
        )
        self._session.add(rec)
        await self._session.flush()
        return rec


class ViralReplicationOutboxRepository:
    """System- or tenant-scoped durable outbox claim/publish/retry repository."""

    def __init__(
        self,
        session: AsyncSession,
        *,
        tenant_id: UUID | None = None,
        system_mode: bool = False,
    ) -> None:
        self._session = session
        self._tenant_id = tenant_id
        self._system_mode = system_mode

    def _base_stmt(self) -> Any:
        stmt = select(ViralReplicationOutboxEventRecord)
        if self._system_mode:
            return stmt.execution_options(**{SYSTEM_QUERY_EXECUTION_OPTION: True})
        if self._tenant_id is not None:
            return stmt.where(ViralReplicationOutboxEventRecord.tenant_id == self._tenant_id)
        return stmt

    async def _database_now(self) -> datetime:
        current = await self._session.scalar(select(func.now()))
        assert isinstance(current, datetime)
        return current

    async def claim_due(
        self,
        *,
        lease_seconds: int = 30,
        job_id: UUID | None = None,
        now: datetime | None = None,
    ) -> ViralReplicationOutboxEventRecord | None:
        current = await self._database_now() if now is None else now
        stmt = self._base_stmt().where(
            or_(
                and_(
                    ViralReplicationOutboxEventRecord.delivery_state == "pending",
                    ViralReplicationOutboxEventRecord.next_attempt_at <= current,
                ),
                and_(
                    ViralReplicationOutboxEventRecord.delivery_state == "leased",
                    ViralReplicationOutboxEventRecord.lease_expires_at <= current,
                ),
            )
        )
        if job_id is not None:
            stmt = stmt.where(ViralReplicationOutboxEventRecord.job_id == job_id)
        stmt = (
            stmt.order_by(ViralReplicationOutboxEventRecord.next_attempt_at.asc())
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        event = await self._session.scalar(stmt)
        if event is None:
            return None
        event.delivery_state = "leased"
        event.delivery_attempt_count += 1
        event.lease_token = uuid4().hex
        event.lease_expires_at = current + timedelta(seconds=max(1, lease_seconds))
        event.updated_at = current
        await self._session.flush()
        return event

    async def mark_published(
        self, *, event_id: UUID, lease_token: str, now: datetime | None = None
    ) -> bool:
        current = await self._database_now() if now is None else now
        event = await self._session.scalar(
            self._base_stmt()
            .where(
                ViralReplicationOutboxEventRecord.id == event_id,
                ViralReplicationOutboxEventRecord.lease_token == lease_token,
            )
            .with_for_update()
        )
        if event is None:
            return False
        event.delivery_state = "published"
        event.lease_token = None
        event.lease_expires_at = None
        event.published_at = current
        event.updated_at = current
        await self._session.flush()
        return True

    async def release(
        self,
        *,
        event_id: UUID,
        lease_token: str,
        error_code: str,
        error_detail: str,
        backoff_seconds: int = 5,
        now: datetime | None = None,
    ) -> bool:
        current = await self._database_now() if now is None else now
        event = await self._session.scalar(
            self._base_stmt()
            .where(
                ViralReplicationOutboxEventRecord.id == event_id,
                ViralReplicationOutboxEventRecord.lease_token == lease_token,
            )
            .with_for_update()
        )
        if event is None:
            return False
        event.delivery_state = "pending"
        event.lease_token = None
        event.lease_expires_at = None
        event.next_attempt_at = current + timedelta(seconds=max(1, backoff_seconds))
        event.last_error_code = error_code[:64]
        event.last_error_detail = error_detail[:500]
        event.updated_at = current
        await self._session.flush()
        return True

    async def dead_letter_due(
        self,
        *,
        max_delivery_attempts: int,
        max_delivery_age_seconds: int,
        job_id: UUID | None = None,
        now: datetime | None = None,
    ) -> ViralReplicationOutboxEventRecord | None:
        current = await self._database_now() if now is None else now
        age_cutoff = current - timedelta(seconds=max(1, max_delivery_age_seconds))
        eligible = or_(
            ViralReplicationOutboxEventRecord.delivery_state == "pending",
            and_(
                ViralReplicationOutboxEventRecord.delivery_state == "leased",
                ViralReplicationOutboxEventRecord.lease_expires_at <= current,
            ),
        )
        stmt = self._base_stmt().where(
            eligible,
            or_(
                ViralReplicationOutboxEventRecord.delivery_attempt_count >= max_delivery_attempts,
                ViralReplicationOutboxEventRecord.created_at <= age_cutoff,
            ),
        )
        if job_id is not None:
            stmt = stmt.where(ViralReplicationOutboxEventRecord.job_id == job_id)
        stmt = (
            stmt.order_by(ViralReplicationOutboxEventRecord.created_at.asc())
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        event = await self._session.scalar(stmt)
        if event is None:
            return None
        code = (
            "OUTBOX_MAX_DELIVERY_ATTEMPTS"
            if event.delivery_attempt_count >= max_delivery_attempts
            else "OUTBOX_MAX_DELIVERY_AGE"
        )
        event.delivery_state = "dead"
        event.lease_token = None
        event.lease_expires_at = None
        event.dead_letter_code = code
        event.dead_lettered_at = current
        event.updated_at = current
        await self._session.flush()
        return event
