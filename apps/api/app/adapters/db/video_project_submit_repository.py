from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.points_ledger_models import PointsLedgerEntryRecord
from app.adapters.db.tenant_guard import resolve_session_tenant
from app.adapters.db.video_project_models import (
    VideoProjectReconciliationRecord,
    VideoProjectRecord,
    VideoProjectSubmitAttemptRecord,
)

ACTIVE_ATTEMPT_STATUSES = ("attempting", "unreconciled")


class VideoProjectSubmitRepository:
    """Commit-free repository for paid submit attempts and immutable reconciliations."""

    def __init__(self, session: AsyncSession, *, tenant_id: UUID | None = None) -> None:
        self._session = session
        self._tenant_id = resolve_session_tenant(session, tenant_id)

    async def _require_project_owner(self, project_id: UUID) -> None:
        owner_id = await self._session.scalar(
            select(VideoProjectRecord.id).where(
                VideoProjectRecord.id == project_id,
                VideoProjectRecord.tenant_id == self._tenant_id,
            )
        )
        if owner_id is None:
            raise LookupError(f"video project {project_id} does not exist")

    async def add_attempt(
        self,
        *,
        attempt_id: UUID,
        project_id: UUID,
        step_key: str,
        operation: str,
        input_digest: str,
        idempotency_key: str,
        provider: str,
        model: str,
        shot_id: UUID | None = None,
        shot_version_id: UUID | None = None,
        status: str = "attempting",
        created_at: datetime | None = None,
    ) -> VideoProjectSubmitAttemptRecord:
        if (shot_id is None) != (shot_version_id is None):
            raise ValueError("shot_id and shot_version_id must be provided together")
        await self._require_project_owner(project_id)
        now = created_at or datetime.now(UTC)
        record = VideoProjectSubmitAttemptRecord(
            id=attempt_id,
            project_id=project_id,
            shot_id=shot_id,
            shot_version_id=shot_version_id,
            step_key=step_key,
            operation=operation,
            input_digest=input_digest,
            idempotency_key=idempotency_key,
            provider=provider,
            model=model,
            status=status,
            created_at=now,
            updated_at=now,
        )
        self._session.add(record)
        await self._session.flush()
        return record

    async def get_attempt(
        self,
        attempt_id: UUID,
        *,
        for_update: bool = False,
    ) -> VideoProjectSubmitAttemptRecord | None:
        query = (
            select(VideoProjectSubmitAttemptRecord)
            .join(
                VideoProjectRecord,
                VideoProjectRecord.id == VideoProjectSubmitAttemptRecord.project_id,
            )
            .where(
                VideoProjectSubmitAttemptRecord.id == attempt_id,
                VideoProjectRecord.tenant_id == self._tenant_id,
            )
        )
        if for_update:
            # Lock only the submit attempt row; VideoProjectRecord is joined solely for tenant
            # scoping and must not be locked FOR UPDATE (avoids deadlocking with FOR KEY SHARE
            # acquired by points_ledger_entries.project_id FK checks).
            query = query.with_for_update(of=VideoProjectSubmitAttemptRecord)
        return await self._session.scalar(query)

    async def find_active_attempt(
        self,
        project_id: UUID,
        step_key: str,
        operation: str,
        *,
        input_digest: str | None = None,
        shot_version_id: UUID | None = None,
    ) -> VideoProjectSubmitAttemptRecord | None:
        query = (
            select(VideoProjectSubmitAttemptRecord)
            .join(
                VideoProjectRecord,
                VideoProjectRecord.id == VideoProjectSubmitAttemptRecord.project_id,
            )
            .where(
                VideoProjectSubmitAttemptRecord.project_id == project_id,
                VideoProjectRecord.tenant_id == self._tenant_id,
                VideoProjectSubmitAttemptRecord.step_key == step_key,
                VideoProjectSubmitAttemptRecord.operation == operation,
                VideoProjectSubmitAttemptRecord.status.in_(ACTIVE_ATTEMPT_STATUSES),
            )
        )
        if shot_version_id is None:
            query = query.where(VideoProjectSubmitAttemptRecord.shot_version_id.is_(None))
        else:
            query = query.where(
                VideoProjectSubmitAttemptRecord.shot_version_id == shot_version_id
            )
        if operation in {"tts", "text"} and input_digest is not None:
            query = query.where(VideoProjectSubmitAttemptRecord.input_digest == input_digest)
        return await self._session.scalar(
            query.order_by(VideoProjectSubmitAttemptRecord.created_at.desc()).limit(1)
        )

    async def find_accepted_attempt(
        self,
        project_id: UUID,
        step_key: str,
        operation: str,
        *,
        shot_version_id: UUID | None = None,
    ) -> VideoProjectSubmitAttemptRecord | None:
        query = (
            select(VideoProjectSubmitAttemptRecord)
            .join(
                VideoProjectRecord,
                VideoProjectRecord.id == VideoProjectSubmitAttemptRecord.project_id,
            )
            .where(
                VideoProjectSubmitAttemptRecord.project_id == project_id,
                VideoProjectRecord.tenant_id == self._tenant_id,
                VideoProjectSubmitAttemptRecord.step_key == step_key,
                VideoProjectSubmitAttemptRecord.operation == operation,
                VideoProjectSubmitAttemptRecord.status.in_(("accepted", "reconciled_attached")),
                VideoProjectSubmitAttemptRecord.external_task_id.is_not(None),
            )
        )
        if shot_version_id is None:
            query = query.where(VideoProjectSubmitAttemptRecord.shot_version_id.is_(None))
        else:
            query = query.where(
                VideoProjectSubmitAttemptRecord.shot_version_id == shot_version_id
            )
        return await self._session.scalar(
            query.order_by(VideoProjectSubmitAttemptRecord.created_at.desc()).limit(1)
        )

    async def list_unreconciled_attempts(
        self,
        project_id: UUID,
    ) -> list[VideoProjectSubmitAttemptRecord]:
        records = await self._session.scalars(
            select(VideoProjectSubmitAttemptRecord)
            .join(
                VideoProjectRecord,
                VideoProjectRecord.id == VideoProjectSubmitAttemptRecord.project_id,
            )
            .where(
                VideoProjectSubmitAttemptRecord.project_id == project_id,
                VideoProjectRecord.tenant_id == self._tenant_id,
                VideoProjectSubmitAttemptRecord.status.in_(ACTIVE_ATTEMPT_STATUSES),
            )
            .order_by(VideoProjectSubmitAttemptRecord.created_at)
        )
        return list(records)

    async def list_open_unsettled_attempts_for_shot_version(
        self,
        project_id: UUID,
        shot_version_id: UUID,
    ) -> list[VideoProjectSubmitAttemptRecord]:
        """Return attempts that block terminal failed/cancelled shot version transition."""
        terminal_alias = PointsLedgerEntryRecord.__table__.alias("ple_vpsa_term")
        has_terminal = (
            select(terminal_alias.c.id)
            .where(
                terminal_alias.c.attempt_id == VideoProjectSubmitAttemptRecord.id,
                terminal_alias.c.entry_type.in_(("settle", "release")),
            )
            .exists()
        )
        records = await self._session.scalars(
            select(VideoProjectSubmitAttemptRecord)
            .join(
                VideoProjectRecord,
                VideoProjectRecord.id == VideoProjectSubmitAttemptRecord.project_id,
            )
            .where(
                VideoProjectSubmitAttemptRecord.project_id == project_id,
                VideoProjectSubmitAttemptRecord.shot_version_id == shot_version_id,
                VideoProjectRecord.tenant_id == self._tenant_id,
                or_(
                    VideoProjectSubmitAttemptRecord.status.in_(ACTIVE_ATTEMPT_STATUSES),
                    and_(
                        VideoProjectSubmitAttemptRecord.status == "accepted",
                        ~has_terminal,
                    ),
                ),
            )
            .order_by(VideoProjectSubmitAttemptRecord.created_at)
        )
        return list(records)

    async def update_attempt(
        self,
        attempt_id: UUID,
        *,
        status: str,
        external_task_id: str | None = None,
        error_code: str | None = None,
        error_detail: str | None = None,
        updated_at: datetime | None = None,
    ) -> VideoProjectSubmitAttemptRecord | None:
        record = await self.get_attempt(attempt_id, for_update=True)
        if record is None:
            return None
        record.status = status
        if external_task_id is not None:
            record.external_task_id = external_task_id
        if error_code is not None:
            record.error_code = error_code[:64]
        if error_detail is not None:
            record.error_detail = error_detail[:2000]
        record.updated_at = updated_at or datetime.now(UTC)
        await self._session.flush()
        return record

    async def add_reconciliation(
        self,
        *,
        reconciliation_id: UUID,
        project_id: UUID,
        step_key: str,
        operation: str,
        attempt_id: UUID | None,
        legacy_attempt_sequence: int | None,
        resolution: str,
        external_task_id: str | None,
        operator: str,
        evidence: str,
        idempotency_key: str | None,
        request_digest: str,
        created_at: datetime | None = None,
    ) -> VideoProjectReconciliationRecord:
        await self._require_project_owner(project_id)
        record = VideoProjectReconciliationRecord(
            id=reconciliation_id,
            project_id=project_id,
            step_key=step_key,
            operation=operation,
            attempt_id=attempt_id,
            legacy_attempt_sequence=legacy_attempt_sequence,
            resolution=resolution,
            external_task_id=external_task_id,
            operator=operator,
            evidence=evidence,
            idempotency_key=idempotency_key,
            request_digest=request_digest,
            created_at=created_at or datetime.now(UTC),
        )
        self._session.add(record)
        await self._session.flush()
        return record

    async def get_reconciliation_by_idempotency(
        self,
        project_id: UUID,
        idempotency_key: str,
    ) -> VideoProjectReconciliationRecord | None:
        return await self._session.scalar(
            select(VideoProjectReconciliationRecord)
            .join(
                VideoProjectRecord,
                VideoProjectRecord.id == VideoProjectReconciliationRecord.project_id,
            )
            .where(
                VideoProjectReconciliationRecord.project_id == project_id,
                VideoProjectRecord.tenant_id == self._tenant_id,
                VideoProjectReconciliationRecord.idempotency_key == idempotency_key,
            )
        )

    async def list_reconciliations(
        self,
        project_id: UUID,
    ) -> list[VideoProjectReconciliationRecord]:
        records = await self._session.scalars(
            select(VideoProjectReconciliationRecord)
            .join(
                VideoProjectRecord,
                VideoProjectRecord.id == VideoProjectReconciliationRecord.project_id,
            )
            .where(
                VideoProjectReconciliationRecord.project_id == project_id,
                VideoProjectRecord.tenant_id == self._tenant_id,
            )
            .order_by(VideoProjectReconciliationRecord.created_at)
        )
        return list(records)
