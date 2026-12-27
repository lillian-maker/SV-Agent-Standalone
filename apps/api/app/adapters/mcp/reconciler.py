"""MCP appeal expiration auto-acceptance reconciler and manual adjudication service."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.adapters.db.tenant_guard import tenant_scope
from app.application.points_ledger import PointsLedgerService
from app.settings import Settings

from .models import McpAppealRecord, McpRunRecord
from .repository import (
    McpAppealRepository,
    find_expired_unappealed_runs,
    mark_run_auto_accepted,
)

WAIVER_APPEAL_UPHELD = "WAIVER_APPEAL_UPHELD"
APPEAL_REJECTED_SETTLED = "APPEAL_REJECTED_SETTLED"


class AppealResolutionError(Exception):
    def __init__(self, code: str, status: int, detail: str) -> None:
        super().__init__(detail)
        self.code = code
        self.status = status
        self.detail = detail


@dataclass(frozen=True, slots=True)
class AppealResolutionResult:
    appeal_id: str
    run_id: str
    status: str
    run_status: str
    reason_code: str
    resolved_by: str
    idempotent_replay: bool
    waived_entries: int = 0
    waived_credits: int = 0


async def reconcile_expired_mcp_appeals(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    now: datetime | None = None,
    batch_size: int = 100,
) -> int:
    """Idempotently mark `awaiting_acceptance` runs past appeal deadline as `accepted`."""
    current = now or datetime.now(UTC)
    transitioned = 0
    async with session_factory() as session, session.begin():
        candidates = await find_expired_unappealed_runs(
            session,
            now=current,
            limit=batch_size,
        )
        for run in candidates:
            with tenant_scope(run.tenant_id):
                existing_appeal = await McpAppealRepository(
                    session, tenant_id=run.tenant_id
                ).get_for_run(run.run_id)
                if existing_appeal is not None:
                    continue
                updated = await mark_run_auto_accepted(session, run_id=run.run_id, now=current)
                transitioned += updated
    return transitioned


class AppealResolutionService:
    """Manual operator adjudication for open MCP appeals (unrestricted by daily waiver caps)."""

    def __init__(self, session: AsyncSession, cfg: Settings) -> None:
        self._session = session
        self._cfg = cfg

    async def resolve_appeal(
        self,
        *,
        appeal_id: str,
        decision: Literal["uphold", "reject"],
        operator: str,
        notes: str,
        expected_tenant_id: UUID | None = None,
        now: datetime | None = None,
    ) -> AppealResolutionResult:
        if not operator.strip():
            raise AppealResolutionError("INVALID_REQUEST", 400, "operator is required.")
        if decision not in {"uphold", "reject"}:
            raise AppealResolutionError(
                "INVALID_REQUEST",
                400,
                "decision must be 'uphold' or 'reject'.",
            )

        current = now or datetime.now(UTC)
        from sqlalchemy import select

        from app.adapters.db.tenant_guard import SYSTEM_QUERY_EXECUTION_OPTION

        appeal = await self._session.scalar(
            select(McpAppealRecord)
            .where(McpAppealRecord.appeal_id == appeal_id)
            .execution_options(**{SYSTEM_QUERY_EXECUTION_OPTION: True})
            .with_for_update()
        )
        if appeal is None or (
            expected_tenant_id is not None and appeal.tenant_id != expected_tenant_id
        ):
            raise AppealResolutionError(
                "MCP_APPEAL_NOT_FOUND",
                404,
                f"Appeal {appeal_id!r} was not found.",
            )

        run = await self._session.scalar(
            select(McpRunRecord)
            .where(
                McpRunRecord.tenant_id == appeal.tenant_id,
                McpRunRecord.run_id == appeal.run_id,
            )
            .execution_options(**{SYSTEM_QUERY_EXECUTION_OPTION: True})
            .with_for_update()
        )
        if run is None:
            raise AppealResolutionError(
                "RUN_NOT_FOUND",
                404,
                f"Run {appeal.run_id!r} was not found.",
            )

        target_status = "upheld_waived" if decision == "uphold" else "rejected_settled"
        reason_code = WAIVER_APPEAL_UPHELD if decision == "uphold" else APPEAL_REJECTED_SETTLED
        target_run_status = "waived" if decision == "uphold" else "accepted"

        if appeal.status != "open":
            if appeal.status == target_status:
                return AppealResolutionResult(
                    appeal_id=appeal.appeal_id,
                    run_id=appeal.run_id,
                    status=appeal.status,
                    run_status=run.status,
                    reason_code=appeal.resolution_reason_code or reason_code,
                    resolved_by=appeal.resolved_by or operator.strip(),
                    idempotent_replay=True,
                )
            raise AppealResolutionError(
                "APPEAL_ALREADY_RESOLVED",
                409,
                f"Appeal {appeal_id!r} is already resolved as {appeal.status!r}.",
            )

        waived_entries = 0
        waived_credits = 0
        with tenant_scope(appeal.tenant_id):
            appeal.status = target_status
            appeal.resolution_reason_code = reason_code
            appeal.resolution_note = notes.strip()
            appeal.resolved_by = operator.strip()
            appeal.resolved_at = current
            appeal.updated_at = current

            run.status = target_run_status
            run.updated_at = current
            if target_run_status == "accepted" and run.accepted_at is None:
                run.accepted_at = current
                run.accepted_by_actor_id = f"operator:{operator.strip()}"

            await self._session.flush()
            if decision == "uphold" and run.owned_project_id is not None:
                waivers = await PointsLedgerService(
                    self._session, tenant_id=appeal.tenant_id
                ).waive_on_appeal_upheld(
                    run.owned_project_id,
                    operator=operator.strip(),
                    note=notes.strip(),
                    appeal_id=appeal.appeal_id,
                    now=current,
                )
                waived_entries = len(waivers)
                waived_credits = sum(int(w.credits) for w in waivers)
        return AppealResolutionResult(
            appeal_id=appeal.appeal_id,
            run_id=appeal.run_id,
            status=appeal.status,
            run_status=run.status,
            reason_code=reason_code,
            resolved_by=operator.strip(),
            idempotent_replay=False,
            waived_entries=waived_entries,
            waived_credits=waived_credits,
        )
