"""Commit-free repository for tenant points accounts and append-only points ledger entries."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.points_ledger_models import (
    PointsLedgerEntryRecord,
    TenantPointsAccountRecord,
)
from app.adapters.db.tenant_guard import resolve_session_tenant
from app.adapters.db.video_project_models import VideoProjectRecord
from app.domain.billing.ledger import (
    LedgerEntryType,
    LedgerOperation,
    LedgerScopeType,
    ProjectLedgerSummary,
    TenantProjectUsageSummary,
)

_ZERO = Decimal("0.000000")


class PointsLedgerRepository:
    """Commit-free, tenant-scoped repository for points_ledger_entries."""

    def __init__(self, session: AsyncSession, *, tenant_id: UUID | None = None) -> None:
        self._session = session
        self._tenant_id = resolve_session_tenant(session, tenant_id)

    @property
    def tenant_id(self) -> UUID:
        return self._tenant_id

    async def lock_tenant_account(
        self,
        *,
        billing_account_id: UUID | None = None,
    ) -> TenantPointsAccountRecord:
        """Ensure row exists and lock it FOR UPDATE (fixed lock order before video_projects)."""
        stmt = (
            pg_insert(TenantPointsAccountRecord)
            .values(
                tenant_id=self._tenant_id,
                billing_account_id=billing_account_id,
                updated_at=datetime.now(UTC),
            )
            .on_conflict_do_nothing(index_elements=[TenantPointsAccountRecord.tenant_id])
        )
        await self._session.execute(stmt)
        account = await self._session.scalar(
            select(TenantPointsAccountRecord)
            .where(TenantPointsAccountRecord.tenant_id == self._tenant_id)
            .with_for_update()
        )
        assert account is not None
        if billing_account_id is not None and account.billing_account_id is None:
            account.billing_account_id = billing_account_id
            account.updated_at = datetime.now(UTC)
            await self._session.flush()
        return account

    async def get_tenant_account(self) -> TenantPointsAccountRecord | None:
        return await self._session.scalar(
            select(TenantPointsAccountRecord).where(
                TenantPointsAccountRecord.tenant_id == self._tenant_id
            )
        )

    async def set_tenant_synthetic_credit_limit(
        self,
        limit: int | None,
        *,
        billing_account_id: UUID | None = None,
    ) -> TenantPointsAccountRecord:
        if limit is not None and limit < 0:
            raise ValueError("synthetic_credit_limit must be non-negative or None")
        account = await self.lock_tenant_account(billing_account_id=billing_account_id)
        account.synthetic_credit_limit = limit
        account.updated_at = datetime.now(UTC)
        await self._session.flush()
        return account

    async def append_entry(
        self,
        *,
        entry_id: UUID,
        reservation_id: UUID,
        idempotency_key: str,
        entry_type: LedgerEntryType,
        scope_type: LedgerScopeType,
        operation: LedgerOperation,
        provider: str,
        model: str,
        price_card_version: str,
        pricing_mode: str,
        live_charge_applied: bool,
        credits: int,
        estimated_cost_cny: Decimal,
        cost_per_credit_cny: Decimal,
        units: dict[str, Any],
        outcome: str,
        billing_account_id: UUID | None = None,
        project_id: UUID | None = None,
        job_id: UUID | None = None,
        step_key: str | None = None,
        reason_code: str | None = None,
        attempt_id: UUID | None = None,
        reconciliation_id: UUID | None = None,
        reporting_mode: str = "local_only",
        metadata: dict[str, Any] | None = None,
        created_at: datetime | None = None,
    ) -> PointsLedgerEntryRecord:
        record = PointsLedgerEntryRecord(
            id=entry_id,
            tenant_id=self._tenant_id,
            billing_account_id=billing_account_id,
            reservation_id=reservation_id,
            idempotency_key=idempotency_key[:128],
            entry_type=entry_type,
            scope_type=scope_type,
            project_id=project_id,
            job_id=job_id,
            step_key=step_key,
            operation=operation,
            provider=provider[:64],
            model=model[:128],
            price_card_version=price_card_version[:64],
            pricing_mode=pricing_mode,
            live_charge_applied=live_charge_applied,
            credits=credits,
            estimated_cost_cny=estimated_cost_cny,
            cost_per_credit_cny=cost_per_credit_cny,
            units=units,
            outcome=outcome[:32],
            reason_code=reason_code[:64] if reason_code else None,
            attempt_id=attempt_id,
            reconciliation_id=reconciliation_id,
            reporting_mode=reporting_mode[:24],
            entry_metadata=metadata or {},
            created_at=created_at or datetime.now(UTC),
        )
        self._session.add(record)
        await self._session.flush()
        return record

    async def get_reserve_entry(self, reservation_id: UUID) -> PointsLedgerEntryRecord | None:
        return await self._session.scalar(
            select(PointsLedgerEntryRecord).where(
                PointsLedgerEntryRecord.tenant_id == self._tenant_id,
                PointsLedgerEntryRecord.reservation_id == reservation_id,
                PointsLedgerEntryRecord.entry_type == "reserve",
            )
        )

    async def get_reserve_by_attempt(self, attempt_id: UUID) -> PointsLedgerEntryRecord | None:
        return await self._session.scalar(
            select(PointsLedgerEntryRecord).where(
                PointsLedgerEntryRecord.tenant_id == self._tenant_id,
                PointsLedgerEntryRecord.attempt_id == attempt_id,
                PointsLedgerEntryRecord.entry_type == "reserve",
            )
        )

    async def get_terminal_entry(self, reservation_id: UUID) -> PointsLedgerEntryRecord | None:
        return await self._session.scalar(
            select(PointsLedgerEntryRecord).where(
                PointsLedgerEntryRecord.tenant_id == self._tenant_id,
                PointsLedgerEntryRecord.reservation_id == reservation_id,
                PointsLedgerEntryRecord.entry_type.in_(("settle", "release")),
            )
        )

    async def get_tenant_credit_totals(self) -> tuple[int, int, int]:
        """Return (active_reserved_credits, settled_credits, released_credits) in PostgreSQL."""
        terminal_alias = PointsLedgerEntryRecord.__table__.alias("ple_term")
        active_reserved_stmt = (
            select(func.coalesce(func.sum(PointsLedgerEntryRecord.credits), 0))
            .where(
                PointsLedgerEntryRecord.tenant_id == self._tenant_id,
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
        settled_stmt = select(func.coalesce(func.sum(PointsLedgerEntryRecord.credits), 0)).where(
            PointsLedgerEntryRecord.tenant_id == self._tenant_id,
            PointsLedgerEntryRecord.entry_type == "settle",
        )
        released_stmt = select(func.coalesce(func.sum(PointsLedgerEntryRecord.credits), 0)).where(
            PointsLedgerEntryRecord.tenant_id == self._tenant_id,
            PointsLedgerEntryRecord.entry_type == "release",
        )
        active = int(await self._session.scalar(active_reserved_stmt) or 0)
        settled = int(await self._session.scalar(settled_stmt) or 0)
        released = int(await self._session.scalar(released_stmt) or 0)
        return active, settled, released

    async def get_shot_version_credit_totals(
        self,
        project_id: UUID,
        shot_version_id: UUID,
    ) -> tuple[int, int, int]:
        """Return (active_reserved_frozen, settled, released) credits for one shot version."""
        from app.adapters.db.video_project_models import VideoProjectSubmitAttemptRecord

        terminal_alias = PointsLedgerEntryRecord.__table__.alias("ple_sv_term")
        attempt_ids_subq = select(VideoProjectSubmitAttemptRecord.id).where(
            VideoProjectSubmitAttemptRecord.project_id == project_id,
            VideoProjectSubmitAttemptRecord.shot_version_id == shot_version_id,
        )
        active = int(
            await self._session.scalar(
                select(func.coalesce(func.sum(PointsLedgerEntryRecord.credits), 0)).where(
                    PointsLedgerEntryRecord.tenant_id == self._tenant_id,
                    PointsLedgerEntryRecord.project_id == project_id,
                    PointsLedgerEntryRecord.attempt_id.in_(attempt_ids_subq),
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
                    PointsLedgerEntryRecord.attempt_id.in_(attempt_ids_subq),
                    PointsLedgerEntryRecord.entry_type == "settle",
                )
            )
            or 0
        )
        released = int(
            await self._session.scalar(
                select(func.coalesce(func.sum(PointsLedgerEntryRecord.credits), 0)).where(
                    PointsLedgerEntryRecord.tenant_id == self._tenant_id,
                    PointsLedgerEntryRecord.project_id == project_id,
                    PointsLedgerEntryRecord.attempt_id.in_(attempt_ids_subq),
                    PointsLedgerEntryRecord.entry_type == "release",
                )
            )
            or 0
        )
        return active, settled, released

    async def get_project_summary(self, project_id: UUID) -> ProjectLedgerSummary:
        """Aggregate project ledger summary in PostgreSQL with no row limit."""
        terminal_alias = PointsLedgerEntryRecord.__table__.alias("ple_proj_term")
        entry_count = int(
            await self._session.scalar(
                select(func.count(PointsLedgerEntryRecord.id)).where(
                    PointsLedgerEntryRecord.tenant_id == self._tenant_id,
                    PointsLedgerEntryRecord.project_id == project_id,
                )
            )
            or 0
        )
        if entry_count == 0:
            return ProjectLedgerSummary(
                entry_count=0,
                credits_reserved_active=0,
                credits_settled=0,
                credits_released=0,
                estimated_cost_cny=_ZERO,
                price_card_versions=(),
                pricing_mode="legacy_unpriced",
                is_legacy_unpriced=True,
                latest_price_card_version=None,
            )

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
        settled_row = (
            await self._session.execute(
                select(
                    func.coalesce(func.sum(PointsLedgerEntryRecord.credits), 0),
                    func.coalesce(func.sum(PointsLedgerEntryRecord.estimated_cost_cny), 0),
                ).where(
                    PointsLedgerEntryRecord.tenant_id == self._tenant_id,
                    PointsLedgerEntryRecord.project_id == project_id,
                    PointsLedgerEntryRecord.entry_type == "settle",
                )
            )
        ).one()
        settled = int(settled_row[0] or 0)
        settled_cost = Decimal(str(settled_row[1] or 0)).quantize(Decimal("0.000001"))

        released = int(
            await self._session.scalar(
                select(func.coalesce(func.sum(PointsLedgerEntryRecord.credits), 0)).where(
                    PointsLedgerEntryRecord.tenant_id == self._tenant_id,
                    PointsLedgerEntryRecord.project_id == project_id,
                    PointsLedgerEntryRecord.entry_type == "release",
                )
            )
            or 0
        )
        versions = tuple(
            v
            for v in await self._session.scalars(
                select(PointsLedgerEntryRecord.price_card_version)
                .where(
                    PointsLedgerEntryRecord.tenant_id == self._tenant_id,
                    PointsLedgerEntryRecord.project_id == project_id,
                )
                .distinct()
                .order_by(PointsLedgerEntryRecord.price_card_version)
            )
        )
        latest_row = (
            await self._session.execute(
                select(
                    PointsLedgerEntryRecord.price_card_version,
                    PointsLedgerEntryRecord.pricing_mode,
                )
                .where(
                    PointsLedgerEntryRecord.tenant_id == self._tenant_id,
                    PointsLedgerEntryRecord.project_id == project_id,
                )
                .order_by(PointsLedgerEntryRecord.sequence.desc())
                .limit(1)
            )
        ).one()
        latest_version = str(latest_row[0])
        latest_mode: Literal["synthetic", "live", "legacy_unpriced"] = (
            "live" if latest_row[1] == "live" else "synthetic"
        )
        return ProjectLedgerSummary(
            entry_count=entry_count,
            credits_reserved_active=active,
            credits_settled=settled,
            credits_released=released,
            estimated_cost_cny=settled_cost,
            price_card_versions=versions,
            pricing_mode=latest_mode,
            is_legacy_unpriced=False,
            latest_price_card_version=latest_version,
        )

    async def list_project_entries(
        self,
        project_id: UUID,
    ) -> list[PointsLedgerEntryRecord]:
        rows = await self._session.scalars(
            select(PointsLedgerEntryRecord)
            .where(
                PointsLedgerEntryRecord.tenant_id == self._tenant_id,
                PointsLedgerEntryRecord.project_id == project_id,
            )
            .order_by(PointsLedgerEntryRecord.sequence)
        )
        return list(rows)

    async def list_tenant_project_usage(
        self,
        *,
        month: str | None = None,
    ) -> list[TenantProjectUsageSummary]:
        """List all tenant video projects with ledger cost attribution (supports YYYY-MM filter)."""
        month_start: datetime | None = None
        month_end: datetime | None = None
        if month is not None:
            year_str, mon_str = month.split("-")
            year, mon = int(year_str), int(mon_str)
            month_start = datetime(year, mon, 1, tzinfo=UTC)
            if mon == 12:
                month_end = datetime(year + 1, 1, 1, tzinfo=UTC)
            else:
                month_end = datetime(year, mon + 1, 1, tzinfo=UTC)

        projects = list(
            await self._session.scalars(
                select(VideoProjectRecord)
                .where(VideoProjectRecord.tenant_id == self._tenant_id)
                .order_by(VideoProjectRecord.created_at.desc())
            )
        )
        summaries: list[TenantProjectUsageSummary] = []
        for project in projects:
            entries_query = select(PointsLedgerEntryRecord).where(
                PointsLedgerEntryRecord.tenant_id == self._tenant_id,
                PointsLedgerEntryRecord.project_id == project.id,
            )
            if month_start is not None and month_end is not None:
                entries_query = entries_query.where(
                    PointsLedgerEntryRecord.created_at >= month_start,
                    PointsLedgerEntryRecord.created_at < month_end,
                )
            entries = list(
                await self._session.scalars(
                    entries_query.order_by(PointsLedgerEntryRecord.sequence)
                )
            )
            if month is not None and not entries:
                continue
            if not entries:
                summaries.append(
                    TenantProjectUsageSummary(
                        project_id=project.id,
                        project_title=project.title,
                        scene_key=project.scene_key,
                        credits_reserved_active=0,
                        credits_settled=0,
                        credits_released=0,
                        estimated_cost_cny=None,
                        price_card_versions=(),
                        pricing_mode="legacy_unpriced",
                        is_legacy_unpriced=True,
                        entry_count=0,
                        last_entry_at=None,
                    )
                )
                continue
            terminal_ids = {
                e.reservation_id for e in entries if e.entry_type in {"settle", "release"}
            }
            active = sum(
                e.credits
                for e in entries
                if e.entry_type == "reserve" and e.reservation_id not in terminal_ids
            )
            settled = sum(e.credits for e in entries if e.entry_type == "settle")
            released = sum(e.credits for e in entries if e.entry_type == "release")
            settled_cost = sum(
                (e.estimated_cost_cny for e in entries if e.entry_type == "settle"),
                Decimal(0),
            ).quantize(Decimal("0.000001"))
            versions = tuple(sorted({e.price_card_version for e in entries}))
            entry_mode: Literal["synthetic", "live", "legacy_unpriced"] = (
                "live" if entries[-1].pricing_mode == "live" else "synthetic"
            )
            summaries.append(
                TenantProjectUsageSummary(
                    project_id=project.id,
                    project_title=project.title,
                    scene_key=project.scene_key,
                    credits_reserved_active=active,
                    credits_settled=settled,
                    credits_released=released,
                    estimated_cost_cny=settled_cost,
                    price_card_versions=versions,
                    pricing_mode=entry_mode,
                    is_legacy_unpriced=False,
                    entry_count=len(entries),
                    last_entry_at=entries[-1].created_at,
                )
            )
        return summaries

    async def list_entries_for_reconciliation(
        self,
        *,
        since: datetime | None = None,
        until: datetime | None = None,
    ) -> list[PointsLedgerEntryRecord]:
        query = select(PointsLedgerEntryRecord).where(
            PointsLedgerEntryRecord.tenant_id == self._tenant_id
        )
        if since is not None:
            query = query.where(PointsLedgerEntryRecord.created_at >= since)
        if until is not None:
            query = query.where(PointsLedgerEntryRecord.created_at < until)
        rows = await self._session.scalars(query.order_by(PointsLedgerEntryRecord.sequence))
        return list(rows)
