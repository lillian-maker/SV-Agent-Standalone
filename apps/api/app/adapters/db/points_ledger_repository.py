"""Commit-free repository for tenant points accounts and append-only points ledger entries."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import String, and_, case, func, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.points_ledger_models import (
    CreditWaiverEntryRecord,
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
from app.ports.points_ledger import CreditBalanceSnapshot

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

    async def lock_video_project(self, project_id: UUID) -> bool:
        """Acquire FOR UPDATE row lock on video_projects scoped to this tenant.

        Follows the fixed lock order (tenant_points_accounts -> video_projects -> shots).
        Re-entrant when the caller already holds the lock inside the same transaction.
        """
        locked_id = await self._session.scalar(
            select(VideoProjectRecord.id)
            .where(
                VideoProjectRecord.id == project_id,
                VideoProjectRecord.tenant_id == self._tenant_id,
            )
            .with_for_update()
        )
        return locked_id is not None

    async def get_project_included_cost_cny(
        self,
        project_id: UUID,
        *,
        exclude_reservation_id: UUID | None = None,
    ) -> Decimal:
        """Sum cumulative estimated/settled CNY cost of ':included' sell reserves for one project.

        - Released reservations are excluded (contribute 0).
        - Settled reservations contribute their settled estimated_cost_cny.
        - Open reservations contribute their reserved estimated_cost_cny.
        """
        ple = PointsLedgerEntryRecord.__table__
        ple_term = ple.alias("ple_inc_term")
        effective_cost = case(
            (ple_term.c.entry_type == "release", _ZERO),
            (ple_term.c.entry_type == "settle", ple_term.c.estimated_cost_cny),
            else_=ple.c.estimated_cost_cny,
        )
        conditions = [
            ple.c.tenant_id == self._tenant_id,
            ple.c.project_id == project_id,
            ple.c.entry_type == "reserve",
            ple.c.pricing_kind == "sell",
            ple.c.metadata["spec_key"].astext.like("%:included"),
        ]
        if exclude_reservation_id is not None:
            conditions.append(ple.c.reservation_id != exclude_reservation_id)
        stmt = (
            select(func.coalesce(func.sum(effective_cost), _ZERO))
            .select_from(
                ple.outerjoin(
                    ple_term,
                    and_(
                        ple_term.c.tenant_id == ple.c.tenant_id,
                        ple_term.c.reservation_id == ple.c.reservation_id,
                        ple_term.c.entry_type.in_(("settle", "release")),
                    ),
                )
            )
            .where(*conditions)
        )
        raw = await self._session.scalar(stmt)
        return Decimal(str(raw or 0)).quantize(Decimal("0.000001"))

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
        pricing_kind: str = "cost",
        sell_price_card_version: str | None = None,
        provisional: bool = False,
        external_reservation_id: str | None = None,
        external_sync_status: str = "local_only",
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
            pricing_kind=pricing_kind,
            sell_price_card_version=sell_price_card_version[:64]
            if sell_price_card_version
            else None,
            provisional=provisional,
            external_reservation_id=external_reservation_id[:128]
            if external_reservation_id
            else None,
            external_sync_status=external_sync_status,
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

    async def get_reserve_entry_for_update(
        self, reservation_id: UUID
    ) -> PointsLedgerEntryRecord | None:
        """Lock the reserve row FOR UPDATE so settle and timeout release serialize cleanly."""
        return await self._session.scalar(
            select(PointsLedgerEntryRecord)
            .where(
                PointsLedgerEntryRecord.tenant_id == self._tenant_id,
                PointsLedgerEntryRecord.reservation_id == reservation_id,
                PointsLedgerEntryRecord.entry_type == "reserve",
            )
            .with_for_update()
        )

    async def list_open_standalone_reserves_before(
        self, *, cutoff: datetime
    ) -> list[PointsLedgerEntryRecord]:
        """Return open translation or script_generation/text reserves older than cutoff."""
        terminal_alias = PointsLedgerEntryRecord.__table__.alias("ple_standalone_term")
        return list(
            await self._session.scalars(
                select(PointsLedgerEntryRecord)
                .where(
                    PointsLedgerEntryRecord.tenant_id == self._tenant_id,
                    PointsLedgerEntryRecord.entry_type == "reserve",
                    PointsLedgerEntryRecord.attempt_id.is_(None),
                    PointsLedgerEntryRecord.created_at <= cutoff,
                    or_(
                        PointsLedgerEntryRecord.operation == "translation",
                        and_(
                            PointsLedgerEntryRecord.scope_type == "script_generation",
                            PointsLedgerEntryRecord.operation == "text",
                        ),
                    ),
                    ~select(terminal_alias.c.id)
                    .where(
                        terminal_alias.c.tenant_id == PointsLedgerEntryRecord.tenant_id,
                        terminal_alias.c.reservation_id
                        == PointsLedgerEntryRecord.reservation_id,
                        terminal_alias.c.entry_type.in_(("settle", "release")),
                    )
                    .exists(),
                )
                .order_by(PointsLedgerEntryRecord.created_at.asc(), PointsLedgerEntryRecord.sequence.asc())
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

    async def get_by_idempotency(
        self,
        *,
        idempotency_key: str,
        entry_type: LedgerEntryType,
    ) -> PointsLedgerEntryRecord | None:
        return await self._session.scalar(
            select(PointsLedgerEntryRecord).where(
                PointsLedgerEntryRecord.tenant_id == self._tenant_id,
                PointsLedgerEntryRecord.idempotency_key == idempotency_key[:128],
                PointsLedgerEntryRecord.entry_type == entry_type,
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

    async def get_settled_credits_by_project_ids(
        self,
        project_ids: Sequence[UUID],
    ) -> dict[UUID, int]:
        """Batch-aggregate settled credits per project_id scoped strictly to tenant."""
        unique_ids = list(dict.fromkeys(project_ids))
        if not unique_ids:
            return {}
        rows = (
            await self._session.execute(
                select(
                    PointsLedgerEntryRecord.project_id,
                    func.coalesce(func.sum(PointsLedgerEntryRecord.credits), 0),
                )
                .where(
                    PointsLedgerEntryRecord.tenant_id == self._tenant_id,
                    PointsLedgerEntryRecord.project_id.in_(unique_ids),
                    PointsLedgerEntryRecord.entry_type == "settle",
                )
                .group_by(PointsLedgerEntryRecord.project_id)
            )
        ).all()
        return {
            project_id: int(total or 0)
            for project_id, total in rows
            if project_id is not None
        }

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

    async def append_waiver_entry(
        self,
        *,
        waiver_id: UUID,
        original_reservation_id: UUID,
        credits: int,
        price_card_version: str,
        waiver_status: Literal["waived", "frozen_daily_cap", "reinstated"],
        waiver_reason_code: str,
        billing_account_id: UUID | None = None,
        project_id: UUID | None = None,
        external_sync_status: str = "local_only",
        metadata: dict[str, Any] | None = None,
        created_at: datetime | None = None,
    ) -> CreditWaiverEntryRecord:
        record = CreditWaiverEntryRecord(
            id=waiver_id,
            tenant_id=self._tenant_id,
            billing_account_id=billing_account_id,
            original_reservation_id=original_reservation_id,
            project_id=project_id,
            credits=max(0, int(credits)),
            price_card_version=price_card_version[:64],
            waiver_status=waiver_status,
            waiver_reason_code=waiver_reason_code[:64],
            external_sync_status=external_sync_status,
            entry_metadata=metadata or {},
            created_at=created_at or datetime.now(UTC),
        )
        self._session.add(record)
        await self._session.flush()
        return record

    async def get_waiver_by_id(self, waiver_id: UUID) -> CreditWaiverEntryRecord | None:
        return await self._session.scalar(
            select(CreditWaiverEntryRecord).where(
                CreditWaiverEntryRecord.tenant_id == self._tenant_id,
                CreditWaiverEntryRecord.id == waiver_id,
            )
        )

    async def get_waiver_by_reservation(
        self, original_reservation_id: UUID
    ) -> CreditWaiverEntryRecord | None:
        """Return the latest append-only waiver state row for one reservation."""
        return await self._session.scalar(
            select(CreditWaiverEntryRecord)
            .where(
                CreditWaiverEntryRecord.tenant_id == self._tenant_id,
                CreditWaiverEntryRecord.original_reservation_id == original_reservation_id,
            )
            .order_by(CreditWaiverEntryRecord.sequence.desc())
            .limit(1)
        )

    async def list_latest_waivers_for_tenant(
        self,
        *,
        project_id: UUID | None = None,
    ) -> list[CreditWaiverEntryRecord]:
        """Return the latest waiver row per (tenant_id, original_reservation_id)."""
        rn = (
            func.row_number()
            .over(
                partition_by=(
                    CreditWaiverEntryRecord.tenant_id,
                    CreditWaiverEntryRecord.original_reservation_id,
                ),
                order_by=CreditWaiverEntryRecord.sequence.desc(),
            )
            .label("rn")
        )
        base_stmt = select(CreditWaiverEntryRecord.id.label("wid"), rn).where(
            CreditWaiverEntryRecord.tenant_id == self._tenant_id
        )
        if project_id is not None:
            base_stmt = base_stmt.where(CreditWaiverEntryRecord.project_id == project_id)
        ranked = base_stmt.subquery("cwe_latest_ranked")
        stmt = (
            select(CreditWaiverEntryRecord)
            .join(ranked, CreditWaiverEntryRecord.id == ranked.c.wid)
            .where(ranked.c.rn == 1)
            .order_by(CreditWaiverEntryRecord.sequence)
        )
        return list(await self._session.scalars(stmt))

    async def list_waivers_for_project(
        self, project_id: UUID
    ) -> list[CreditWaiverEntryRecord]:
        return list(
            await self._session.scalars(
                select(CreditWaiverEntryRecord)
                .where(
                    CreditWaiverEntryRecord.tenant_id == self._tenant_id,
                    CreditWaiverEntryRecord.project_id == project_id,
                )
                .order_by(CreditWaiverEntryRecord.sequence)
            )
        )

    async def list_all_waivers_for_tenant(self) -> list[CreditWaiverEntryRecord]:
        """Return every waiver entry for the tenant ordered by append-only sequence."""
        return list(
            await self._session.scalars(
                select(CreditWaiverEntryRecord)
                .where(CreditWaiverEntryRecord.tenant_id == self._tenant_id)
                .order_by(CreditWaiverEntryRecord.sequence)
            )
        )

    async def count_waiver_rounds_on_utc_day(self, day: datetime) -> int:
        """Count distinct technical-review waiver rounds granted on the given UTC day.

        Each waiver round is keyed by metadata->>'waiver_round_id' (falling back to
        row id for legacy rows lacking the key), so repeated rounds on the same
        project consume separate daily quota slots.
        """
        from datetime import timedelta

        utc_day = day.astimezone(UTC) if day.tzinfo is not None else day.replace(tzinfo=UTC)
        day_start = datetime(utc_day.year, utc_day.month, utc_day.day, tzinfo=UTC)
        day_end = day_start + timedelta(days=1)
        round_expr = func.coalesce(
            CreditWaiverEntryRecord.entry_metadata["waiver_round_id"].astext,
            func.cast(CreditWaiverEntryRecord.id, String),
        )
        count = await self._session.scalar(
            select(func.count(func.distinct(round_expr))).where(
                CreditWaiverEntryRecord.tenant_id == self._tenant_id,
                CreditWaiverEntryRecord.waiver_status == "waived",
                CreditWaiverEntryRecord.waiver_reason_code == "WAIVER_TECH_REVIEW_FAILED",
                CreditWaiverEntryRecord.created_at >= day_start,
                CreditWaiverEntryRecord.created_at < day_end,
            )
        )
        return int(count or 0)

    async def count_waived_projects_on_utc_day(self, day: datetime) -> int:
        """Alias forwarding to round-based daily waiver counting (B4 rework #1)."""
        return await self.count_waiver_rounds_on_utc_day(day)

    async def get_tenant_balance_breakdown(
        self,
        *,
        default_limit: int = 0,
    ) -> CreditBalanceSnapshot:
        """Compute exact integer balance using the latest state per reservation."""
        from app.adapters.db.video_project_models import VideoProjectSubmitAttemptRecord

        account = await self.get_tenant_account()
        limit = (
            int(account.synthetic_credit_limit)
            if account is not None and account.synthetic_credit_limit is not None
            else max(0, int(default_limit))
        )
        terminal_alias = PointsLedgerEntryRecord.__table__.alias("ple_bal_term")
        open_reserves = list(
            await self._session.scalars(
                select(PointsLedgerEntryRecord).where(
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
        )
        attempt_ids = [e.attempt_id for e in open_reserves if e.attempt_id is not None]
        unreconciled_attempts: set[UUID] = set()
        if attempt_ids:
            unreconciled_attempts = set(
                (
                    await self._session.scalars(
                        select(VideoProjectSubmitAttemptRecord.id).where(
                            VideoProjectSubmitAttemptRecord.id.in_(attempt_ids),
                            VideoProjectSubmitAttemptRecord.status == "unreconciled",
                        )
                    )
                ).all()
            )
        reserved_credits = 0
        reconciling_credits = 0
        for e in open_reserves:
            if (
                e.external_sync_status == "unknown"
                or (e.attempt_id is not None and e.attempt_id in unreconciled_attempts)
            ):
                reconciling_credits += int(e.credits)
            else:
                reserved_credits += int(e.credits)

        settled_total = int(
            await self._session.scalar(
                select(func.coalesce(func.sum(PointsLedgerEntryRecord.credits), 0)).where(
                    PointsLedgerEntryRecord.tenant_id == self._tenant_id,
                    PointsLedgerEntryRecord.entry_type == "settle",
                )
            )
            or 0
        )
        latest_waivers = await self.list_latest_waivers_for_tenant()
        waived_total = sum(
            int(w.credits) for w in latest_waivers if w.waiver_status == "waived"
        )
        frozen_daily_cap_total = sum(
            int(w.credits) for w in latest_waivers if w.waiver_status == "frozen_daily_cap"
        )
        # Rows whose latest status is 'reinstated' are intentionally excluded from both
        # waived_total and frozen_daily_cap_total, restoring them into net_settled.
        reconciling_credits += frozen_daily_cap_total
        net_settled = max(0, settled_total - waived_total - frozen_daily_cap_total)
        available = max(0, limit - reserved_credits - reconciling_credits - net_settled)
        return CreditBalanceSnapshot(
            available_credits=available,
            reserved_credits=reserved_credits,
            reconciling_credits=reconciling_credits,
            updated_at=account.updated_at if account is not None else datetime.now(UTC),
            source="local",
        )

    async def compute_mcp_in_flight_hold_credits(
        self,
        *,
        pending_project_id: UUID | None = None,
        pending_reserve_credits: int = 0,
    ) -> int:
        """Single authoritative calculation of tenant MCP in-flight ceiling holds.

        Counts queued/running/waiting_user/awaiting_acceptance runs net of credits
        already committed (active reserves + settled) on each run's owned project.
        When ``pending_project_id`` and ``pending_reserve_credits`` are provided, the
        prospective reservation consumes its own MCP run's ceiling so self-reserves
        are never double-counted.
        """
        from app.adapters.mcp.repository import McpQuoteRunRepository

        in_flight = await McpQuoteRunRepository(
            self._session, tenant_id=self._tenant_id
        ).list_in_flight_runs()
        in_flight_hold = 0
        remaining_pending = max(0, int(pending_reserve_credits))
        for r in in_flight:
            ceiling = int(r.credit_ceiling)
            if ceiling <= 0:
                continue
            if r.owned_project_id is None:
                in_flight_hold += ceiling
                continue
            entries = await self.list_project_entries(r.owned_project_id)
            terminal_res = {
                e.reservation_id for e in entries if e.entry_type in {"settle", "release"}
            }
            proj_active_reserved = sum(
                int(e.credits)
                for e in entries
                if e.entry_type == "reserve" and e.reservation_id not in terminal_res
            )
            proj_settled = sum(
                int(e.credits) for e in entries if e.entry_type == "settle"
            )
            proj_committed = proj_settled + proj_active_reserved
            if (
                pending_project_id is not None
                and r.owned_project_id == pending_project_id
                and remaining_pending > 0
            ):
                proj_committed += remaining_pending
                remaining_pending = 0
            in_flight_hold += max(0, ceiling - proj_committed)
        return in_flight_hold

    async def get_effective_balance_breakdown(
        self,
        *,
        default_limit: int = 0,
        pending_project_id: UUID | None = None,
        pending_reserve_credits: int = 0,
    ) -> tuple[CreditBalanceSnapshot, int, int, int | None]:
        """Return (raw_ledger_balance, mcp_in_flight_hold, effective_available, synthetic_limit)."""
        bal = await self.get_tenant_balance_breakdown(default_limit=default_limit)
        account = await self.get_tenant_account()
        synthetic_limit = (
            int(account.synthetic_credit_limit)
            if account is not None and account.synthetic_credit_limit is not None
            else None
        )
        in_flight_hold = await self.compute_mcp_in_flight_hold_credits(
            pending_project_id=pending_project_id,
            pending_reserve_credits=pending_reserve_credits,
        )
        effective_available = max(0, int(bal.available_credits) - in_flight_hold)
        return bal, in_flight_hold, effective_available, synthetic_limit

    async def list_seller_ledger_entries(
        self,
        *,
        project_id: UUID | None = None,
        entry_type: str | None = None,
        after_sequence: int | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        """Return seller-safe ledger items projecting waivers/reinstatements cleanly."""
        proj_map: dict[UUID, str] = {}
        proj_stmt = select(VideoProjectRecord.id, VideoProjectRecord.title).where(
            VideoProjectRecord.tenant_id == self._tenant_id
        )
        if project_id is not None:
            proj_stmt = proj_stmt.where(VideoProjectRecord.id == project_id)
        for pid, ptitle in (await self._session.execute(proj_stmt)).all():
            proj_map[pid] = ptitle

        entries_stmt = select(PointsLedgerEntryRecord).where(
            PointsLedgerEntryRecord.tenant_id == self._tenant_id
        )
        if project_id is not None:
            entries_stmt = entries_stmt.where(PointsLedgerEntryRecord.project_id == project_id)
        entries = list(await self._session.scalars(entries_stmt))

        waivers_stmt = select(CreditWaiverEntryRecord).where(
            CreditWaiverEntryRecord.tenant_id == self._tenant_id
        )
        if project_id is not None:
            waivers_stmt = waivers_stmt.where(CreditWaiverEntryRecord.project_id == project_id)
        waivers = list(await self._session.scalars(waivers_stmt))

        combined: list[dict[str, Any]] = []
        for e in entries:
            seq = int(e.sequence) * 2
            label_map = {
                "reserve": "任务执行中，已预扣点数",
                "settle": "生成完成，已结算点数",
                "release": "未成功或已取消，已退回（未扣点）",
            }
            combined.append(
                {
                    "id": e.id,
                    "sequence": seq,
                    "project_id": e.project_id,
                    "project_title": proj_map.get(e.project_id) if e.project_id else None,
                    "entry_type": e.entry_type,
                    "status_label": label_map.get(e.entry_type, "点数流水记录"),
                    "credits": int(e.credits),
                    "price_card_version": e.sell_price_card_version or e.price_card_version,
                    "provisional": bool(e.provisional),
                    "reason_code": e.reason_code,
                    "created_at": e.created_at,
                }
            )
        for w in waivers:
            seq = int(w.sequence) * 2 + 1
            if w.waiver_status == "reinstated":
                proj_entry_type = "settle"
                status_label = (
                    "人工核查确认，已恢复计费"
                    if w.waiver_reason_code == "WAIVER_MANUAL_CHARGED"
                    else "返工复用历史镜头，已恢复计费"
                )
            elif w.waiver_status == "waived":
                proj_entry_type = "release"
                status_label = (
                    "人工核查通过，已免扣退回（未扣点）"
                    if w.waiver_reason_code == "WAIVER_MANUAL_APPROVED"
                    else "技术评审未通过，已自动免扣退回（未扣点）"
                )
            else:
                proj_entry_type = "release"
                status_label = "已达今日自动免扣上限，保持冻结待人工核查"
            combined.append(
                {
                    "id": w.id,
                    "sequence": seq,
                    "project_id": w.project_id,
                    "project_title": proj_map.get(w.project_id) if w.project_id else None,
                    "entry_type": proj_entry_type,
                    "status_label": status_label,
                    "credits": int(w.credits),
                    "price_card_version": w.price_card_version,
                    "provisional": w.price_card_version.startswith("sell-provisional"),
                    "reason_code": w.waiver_reason_code,
                    "created_at": w.created_at,
                }
            )

        if entry_type is not None:
            combined = [item for item in combined if item["entry_type"] == entry_type]
        combined.sort(key=lambda item: int(item["sequence"]), reverse=True)
        if after_sequence is not None:
            combined = [item for item in combined if int(item["sequence"]) < after_sequence]
        return combined[: max(1, limit) + 1]

    async def list_waivers_for_reconciliation(
        self,
        *,
        since: datetime | None = None,
        until: datetime | None = None,
    ) -> list[CreditWaiverEntryRecord]:
        latest = await self.list_latest_waivers_for_tenant()
        result: list[CreditWaiverEntryRecord] = []
        for w in latest:
            if since is not None and w.created_at < since:
                continue
            if until is not None and w.created_at >= until:
                continue
            result.append(w)
        return result
