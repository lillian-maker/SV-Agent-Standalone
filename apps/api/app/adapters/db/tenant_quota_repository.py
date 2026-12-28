"""PostgreSQL repository for tenant quota policy overrides, audit trail, and usage queries (B8)."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.batch_quota_models import (
    TenantQuotaAuditEventRecord,
    TenantQuotaPolicyRecord,
)
from app.adapters.db.points_ledger_models import PointsLedgerEntryRecord
from app.adapters.db.tenant_guard import resolve_session_tenant
from app.adapters.db.video_project_models import VideoProjectRecord
from app.adapters.db.video_shot_models import VideoProjectShotVersionRecord
from app.adapters.mcp.models import McpKeyMonthlyUsageRecord, McpRunRecord
from app.domain.video.projects import VideoProjectStatus


class TenantQuotaRepository:
    def __init__(self, session: AsyncSession, *, tenant_id: UUID | None = None) -> None:
        self._session = session
        self._tenant_id = resolve_session_tenant(session, tenant_id)

    @property
    def tenant_id(self) -> UUID:
        return self._tenant_id

    async def get_latest_policy(self) -> TenantQuotaPolicyRecord | None:
        return await self._session.scalar(
            select(TenantQuotaPolicyRecord)
            .where(TenantQuotaPolicyRecord.tenant_id == self._tenant_id)
            .order_by(TenantQuotaPolicyRecord.sequence.desc())
            .limit(1)
        )

    async def append_policy(self, record: TenantQuotaPolicyRecord) -> TenantQuotaPolicyRecord:
        self._session.add(record)
        await self._session.flush()
        return record

    async def append_audit_event(
        self, event: TenantQuotaAuditEventRecord
    ) -> TenantQuotaAuditEventRecord:
        self._session.add(event)
        await self._session.flush()
        return event

    async def list_policy_history(self, *, limit: int = 50) -> list[TenantQuotaPolicyRecord]:
        return list(
            (
                await self._session.scalars(
                    select(TenantQuotaPolicyRecord)
                    .where(TenantQuotaPolicyRecord.tenant_id == self._tenant_id)
                    .order_by(TenantQuotaPolicyRecord.sequence.desc())
                    .limit(max(1, min(limit, 200)))
                )
            ).all()
        )

    async def list_audit_events(self, *, limit: int = 50) -> list[TenantQuotaAuditEventRecord]:
        return list(
            (
                await self._session.scalars(
                    select(TenantQuotaAuditEventRecord)
                    .where(TenantQuotaAuditEventRecord.tenant_id == self._tenant_id)
                    .order_by(TenantQuotaAuditEventRecord.created_at.desc())
                    .limit(max(1, min(limit, 200)))
                )
            ).all()
        )

    async def get_window_credit_usage(
        self,
        *,
        window_start: datetime,
        window_end: datetime,
        pricing_kind: str | None = None,
    ) -> tuple[int, int]:
        """Return (active_reserved_credits, settled_credits) inside [window_start, window_end).

        Released reservations are excluded (only unsettled reserves + settled entries count).
        """
        terminal_alias = PointsLedgerEntryRecord.__table__.alias("ple_quota_term")
        active_conditions = [
            PointsLedgerEntryRecord.tenant_id == self._tenant_id,
            PointsLedgerEntryRecord.entry_type == "reserve",
            PointsLedgerEntryRecord.created_at >= window_start,
            PointsLedgerEntryRecord.created_at < window_end,
            ~select(terminal_alias.c.id)
            .where(
                terminal_alias.c.tenant_id == PointsLedgerEntryRecord.tenant_id,
                terminal_alias.c.reservation_id == PointsLedgerEntryRecord.reservation_id,
                terminal_alias.c.entry_type.in_(("settle", "release")),
            )
            .exists(),
        ]
        settled_conditions = [
            PointsLedgerEntryRecord.tenant_id == self._tenant_id,
            PointsLedgerEntryRecord.entry_type == "settle",
            PointsLedgerEntryRecord.created_at >= window_start,
            PointsLedgerEntryRecord.created_at < window_end,
        ]
        if pricing_kind is not None:
            active_conditions.append(PointsLedgerEntryRecord.pricing_kind == pricing_kind)
            settled_conditions.append(PointsLedgerEntryRecord.pricing_kind == pricing_kind)

        active = int(
            await self._session.scalar(
                select(func.coalesce(func.sum(PointsLedgerEntryRecord.credits), 0)).where(
                    *active_conditions
                )
            )
            or 0
        )
        settled = int(
            await self._session.scalar(
                select(func.coalesce(func.sum(PointsLedgerEntryRecord.credits), 0)).where(
                    *settled_conditions
                )
            )
            or 0
        )
        return active, settled

    async def get_project_credit_usage(self, project_id: UUID) -> int:
        """Return active_reserved + settled credits for a single project (released excluded)."""
        terminal_alias = PointsLedgerEntryRecord.__table__.alias("ple_proj_quota_term")
        active = int(
            await self._session.scalar(
                select(func.coalesce(func.sum(PointsLedgerEntryRecord.credits), 0)).where(
                    PointsLedgerEntryRecord.tenant_id == self._tenant_id,
                    PointsLedgerEntryRecord.project_id == project_id,
                    PointsLedgerEntryRecord.entry_type == "reserve",
                    ~select(terminal_alias.c.id)
                    .where(
                        terminal_alias.c.tenant_id == PointsLedgerEntryRecord.tenant_id,
                        terminal_alias.c.reservation_id == PointsLedgerEntryRecord.reservation_id,
                        terminal_alias.c.entry_type.in_(("settle", "release")),
                    )
                    .exists(),
                )
            )
            or 0
        )
        settled = int(
            await self._session.scalar(
                select(func.coalesce(func.sum(PointsLedgerEntryRecord.credits), 0)).where(
                    PointsLedgerEntryRecord.tenant_id == self._tenant_id,
                    PointsLedgerEntryRecord.project_id == project_id,
                    PointsLedgerEntryRecord.entry_type == "settle",
                )
            )
            or 0
        )
        return active + settled

    async def get_mcp_channel_monthly_usage(
        self,
        *,
        window_start: datetime,
        window_end: datetime,
        utc_month: str,
    ) -> int:
        """Return MCP-channel monthly credit usage (never includes Web/Studio spend)."""
        key_monthly_total = int(
            await self._session.scalar(
                select(
                    func.coalesce(
                        func.sum(
                            McpKeyMonthlyUsageRecord.reserved_credits
                            + McpKeyMonthlyUsageRecord.settled_credits
                        ),
                        0,
                    )
                ).where(
                    McpKeyMonthlyUsageRecord.tenant_id == self._tenant_id,
                    McpKeyMonthlyUsageRecord.utc_month == utc_month,
                )
            )
            or 0
        )

        mcp_projects = select(McpRunRecord.owned_project_id).where(
            McpRunRecord.tenant_id == self._tenant_id,
            McpRunRecord.owned_project_id.is_not(None),
        )
        terminal_alias = PointsLedgerEntryRecord.__table__.alias("ple_mcp_quota_term")
        mcp_active_reserved = int(
            await self._session.scalar(
                select(func.coalesce(func.sum(PointsLedgerEntryRecord.credits), 0)).where(
                    PointsLedgerEntryRecord.tenant_id == self._tenant_id,
                    PointsLedgerEntryRecord.entry_type == "reserve",
                    PointsLedgerEntryRecord.project_id.in_(mcp_projects),
                    PointsLedgerEntryRecord.created_at >= window_start,
                    PointsLedgerEntryRecord.created_at < window_end,
                    ~select(terminal_alias.c.id)
                    .where(
                        terminal_alias.c.tenant_id == PointsLedgerEntryRecord.tenant_id,
                        terminal_alias.c.reservation_id
                        == PointsLedgerEntryRecord.reservation_id,
                        terminal_alias.c.entry_type.in_(("settle", "release")),
                    )
                    .exists(),
                )
            )
            or 0
        )
        mcp_settled = int(
            await self._session.scalar(
                select(func.coalesce(func.sum(PointsLedgerEntryRecord.credits), 0)).where(
                    PointsLedgerEntryRecord.tenant_id == self._tenant_id,
                    PointsLedgerEntryRecord.entry_type == "settle",
                    PointsLedgerEntryRecord.project_id.in_(mcp_projects),
                    PointsLedgerEntryRecord.created_at >= window_start,
                    PointsLedgerEntryRecord.created_at < window_end,
                )
            )
            or 0
        )
        in_flight_runs = list(
            (
                await self._session.scalars(
                    select(McpRunRecord).where(
                        McpRunRecord.tenant_id == self._tenant_id,
                        McpRunRecord.key_id.is_(None),
                        McpRunRecord.created_at >= window_start,
                        McpRunRecord.created_at < window_end,
                        McpRunRecord.status.in_(
                            ("queued", "running", "waiting_user", "awaiting_acceptance")
                        ),
                    )
                )
            ).all()
        )
        unreserved_hold = 0
        for run in in_flight_runs:
            ceiling = int(run.credit_ceiling or 0)
            if ceiling <= 0:
                continue
            if run.owned_project_id is None:
                unreserved_hold += ceiling
            else:
                proj_committed = await self.get_project_credit_usage(run.owned_project_id)
                unreserved_hold += max(0, ceiling - proj_committed)

        mcp_ledger_and_hold_total = mcp_active_reserved + mcp_settled + unreserved_hold
        return max(key_monthly_total, mcp_ledger_and_hold_total)

    async def count_active_projects(self, *, exclude_project_id: UUID | None = None) -> int:
        """Count concurrently active projects (excludes queued batch DRAFT variants)."""
        active_shot_projects = (
            select(VideoProjectShotVersionRecord.project_id)
            .join(
                VideoProjectRecord,
                VideoProjectRecord.id == VideoProjectShotVersionRecord.project_id,
            )
            .where(
                VideoProjectRecord.tenant_id == self._tenant_id,
                or_(
                    VideoProjectShotVersionRecord.status == "generating",
                    and_(
                        VideoProjectShotVersionRecord.status == "pending",
                        VideoProjectRecord.batch_id.is_(None),
                    ),
                ),
            )
            .distinct()
        )
        conditions = [
            VideoProjectRecord.tenant_id == self._tenant_id,
            VideoProjectRecord.archived_at.is_(None),
            VideoProjectRecord.cancelled_at.is_(None),
            (
                (VideoProjectRecord.status == VideoProjectStatus.RUNNING.value)
                | VideoProjectRecord.id.in_(active_shot_projects)
            ),
        ]
        if exclude_project_id is not None:
            conditions.append(VideoProjectRecord.id != exclude_project_id)
        return int(
            await self._session.scalar(
                select(func.count(func.distinct(VideoProjectRecord.id))).where(*conditions)
            )
            or 0
        )

    async def count_active_shots(self, *, exclude_shot_version_id: UUID | None = None) -> int:
        """Count shot versions currently occupying execution slots ('generating' only).

        Queued/deferred/waiting-for-owner/paused shots in 'pending' and terminal states
        ('succeeded', 'failed', 'cancelled', 'reconciling') do NOT consume shot slots.
        """
        conditions = [
            VideoProjectRecord.tenant_id == self._tenant_id,
            VideoProjectRecord.cancelled_at.is_(None),
            VideoProjectRecord.archived_at.is_(None),
            VideoProjectShotVersionRecord.status == "generating",
        ]
        if exclude_shot_version_id is not None:
            conditions.append(VideoProjectShotVersionRecord.id != exclude_shot_version_id)
        return int(
            await self._session.scalar(
                select(func.count(VideoProjectShotVersionRecord.id))
                .join(
                    VideoProjectRecord,
                    VideoProjectRecord.id == VideoProjectShotVersionRecord.project_id,
                )
                .where(*conditions)
            )
            or 0
        )
