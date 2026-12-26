from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.sv_agent_models import (
    SvDecisionEventRecord,
    SvTaskEventRecord,
    SvTaskRecord,
    SvToolRunEventRecord,
)
from app.adapters.db.sv_agent_repository import SvAgentRepository
from app.adapters.db.tenant_guard import resolve_session_tenant
from app.domain.sv_agent.errors import TaskNotFound
from app.domain.sv_agent.replay_adapter import SourceEventMetadata, build_matter_export
from app.domain.sv_agent.runtime_records import ReplayEntry, ReplayQuery


class MatterReplayService:
    """Tenant-scoped read adapter projecting a Task ledger into MatterExport v1.0."""

    def __init__(self, session: AsyncSession, *, tenant_id: UUID | None = None) -> None:
        self._session = session
        self._tenant_id = resolve_session_tenant(session, tenant_id)

    async def export_task(self, task_id: UUID) -> dict[str, object]:
        owner_id = await self._session.scalar(
            select(SvTaskRecord.id).where(
                SvTaskRecord.id == task_id,
                SvTaskRecord.tenant_id == self._tenant_id,
            )
        )
        if owner_id is None:
            raise TaskNotFound(str(task_id))

        repository = SvAgentRepository(self._session, tenant_id=self._tenant_id)
        entries: list[ReplayEntry] = []
        after_seq: int | None = None
        through_seq: int | None = None
        while True:
            page = await repository.read_replay(
                ReplayQuery(
                    task_id=task_id,
                    after_sequence=after_seq,
                    through_sequence=through_seq,
                    limit=200,
                )
            )
            through_seq = page.snapshot_through_sequence
            entries.extend(page.entries)
            if page.next_after_sequence is None:
                break
            after_seq = page.next_after_sequence

        task_rows = (
            await self._session.execute(
                select(
                    SvTaskEventRecord.id,
                    SvTaskEventRecord.created_at,
                    SvTaskEventRecord.initiated_by_ref,
                    SvTaskEventRecord.executed_by_ref,
                ).where(SvTaskEventRecord.task_id == task_id)
            )
        ).all()
        tool_rows = (
            await self._session.execute(
                select(
                    SvToolRunEventRecord.id,
                    SvToolRunEventRecord.created_at,
                    SvToolRunEventRecord.initiated_by_ref,
                    SvToolRunEventRecord.executed_by_ref,
                ).where(SvToolRunEventRecord.task_id == task_id)
            )
        ).all()
        decision_rows = (
            await self._session.execute(
                select(
                    SvDecisionEventRecord.id,
                    SvDecisionEventRecord.created_at,
                    SvDecisionEventRecord.decided_by_ref,
                ).where(SvDecisionEventRecord.task_id == task_id)
            )
        ).all()

        meta_map: dict[UUID, tuple[datetime, str, str]] = {}
        for row in task_rows:
            meta_map[row.id] = (row.created_at, row.initiated_by_ref, row.executed_by_ref)
        for row in tool_rows:
            meta_map[row.id] = (row.created_at, row.initiated_by_ref, row.executed_by_ref)
        for decision_row in decision_rows:
            meta_map[decision_row.id] = (
                decision_row.created_at,
                decision_row.decided_by_ref,
                decision_row.decided_by_ref,
            )

        source_events = [
            SourceEventMetadata(
                entry=entry,
                occurred_at=meta_map[entry.event_id][0],
                initiated_by_ref=meta_map[entry.event_id][1],
                executed_by_ref=meta_map[entry.event_id][2],
            )
            for entry in entries
            if entry.event_id in meta_map
        ]
        return build_matter_export(
            task_id=task_id,
            export_id=uuid4(),
            events=source_events,
            exported_at=datetime.now(UTC),
        )
