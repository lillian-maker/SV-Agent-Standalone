"""Standalone, idempotent backfill for 6-dim StoreExecutionScope on sv_task_revisions.

Must be run as a separate operational step AFTER migrating to 0028_scope_canonical_signoff
(never embedded inside an Alembic migration).

Usage:
    uv run --project apps/api python -m tools.ops.backfill_task_operating_scope --dry-run
    uv run --project apps/api python -m tools.ops.backfill_task_operating_scope --execute

Every ``--execute`` run appends an immutable audit row to ``scope_backfill_audit_runs``.
Original scalar columns and ``brief_digest`` are never modified.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

REPO_ROOT = Path(__file__).resolve().parents[2]
API_ROOT = REPO_ROOT / "apps" / "api"
if str(API_ROOT) not in sys.path:
    sys.path.insert(0, str(API_ROOT))

from app.adapters.db.governance_models import ScopeBackfillAuditRunRecord
from app.adapters.db.sv_agent_models import SvTaskRevisionRecord
from app.domain.common.operating_scope import (
    CHANNEL_UNIVERSE_SET,
    MAX_DATE_SPAN_DAYS,
    StoreExecutionPeriodDateRange,
    StoreExecutionScope,
    normalize_legacy_market_code,
    store_execution_scope_digest,
)

LEGACY_PLATFORM_CHANNEL_MAP: dict[str, str] = {
    "tiktok": "tiktok_shop",
    "instagram": "instagram",
    "youtube": "youtube",
}
LEGACY_DEFAULT_BRAND: tuple[str, ...] = ("legacy-unscoped",)


@dataclass(frozen=True, slots=True)
class ScopeBackfillPlanItem:
    task_id: UUID
    revision: int
    status: str  # "backfilled_legacy" | "needs_manual_scope"
    operating_scope: dict[str, Any] | None
    operating_scope_sha256: str | None
    reason: str


@dataclass(frozen=True, slots=True)
class ScopeBackfillReport:
    mode: str
    executed_at: str
    processed_count: int
    mapped_count: int
    needs_manual_count: int
    skipped_count: int
    audit_run_id: str | None
    items: list[dict[str, Any]]

    def to_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "executed_at": self.executed_at,
            "processed_count": self.processed_count,
            "mapped_count": self.mapped_count,
            "needs_manual_count": self.needs_manual_count,
            "skipped_count": self.skipped_count,
            "audit_run_id": self.audit_run_id,
            "items": self.items,
        }


def map_legacy_revision_to_scope(
    *,
    task_id: UUID,
    revision: int,
    market: str,
    platform: str,
    performance_start: date,
    performance_end: date,
) -> ScopeBackfillPlanItem:
    """Deterministically map one legacy revision row or mark it needs_manual_scope."""
    mapped_market = normalize_legacy_market_code(market)
    if mapped_market is None:
        return ScopeBackfillPlanItem(
            task_id=task_id,
            revision=revision,
            status="needs_manual_scope",
            operating_scope=None,
            operating_scope_sha256=None,
            reason=f"unmappable_market:{market}",
        )

    if platform in CHANNEL_UNIVERSE_SET:
        mapped_channel = platform
    else:
        mapped_channel = LEGACY_PLATFORM_CHANNEL_MAP.get(platform, "")
    if not mapped_channel:
        return ScopeBackfillPlanItem(
            task_id=task_id,
            revision=revision,
            status="needs_manual_scope",
            operating_scope=None,
            operating_scope_sha256=None,
            reason=f"unmappable_platform:{platform}",
        )

    span_days = (performance_end - performance_start).days
    if span_days < 0 or span_days > MAX_DATE_SPAN_DAYS:
        return ScopeBackfillPlanItem(
            task_id=task_id,
            revision=revision,
            status="needs_manual_scope",
            operating_scope=None,
            operating_scope_sha256=None,
            reason=f"date_span_exceeds_{MAX_DATE_SPAN_DAYS}d:{span_days}",
        )

    scope = StoreExecutionScope(
        schema_version="1.0",
        brand=LEGACY_DEFAULT_BRAND,
        market=(mapped_market,),
        channel=(mapped_channel,),  # type: ignore[arg-type]
        product="*",
        period=StoreExecutionPeriodDateRange(
            mode="date_range",
            start_date=performance_start.isoformat(),
            end_date=performance_end.isoformat(),
        ),
        campaign="none",
    ).normalized()
    return ScopeBackfillPlanItem(
        task_id=task_id,
        revision=revision,
        status="backfilled_legacy",
        operating_scope=scope.to_contract_dict(),
        operating_scope_sha256=store_execution_scope_digest(scope),
        reason="mapped",
    )


async def plan_scope_backfill(
    session: AsyncSession,
) -> tuple[list[ScopeBackfillPlanItem], int]:
    """Compute idempotent backfill actions without writing to the database."""
    rows = (
        await session.execute(
            select(
                SvTaskRevisionRecord.task_id,
                SvTaskRevisionRecord.revision,
                SvTaskRevisionRecord.market,
                SvTaskRevisionRecord.platform,
                SvTaskRevisionRecord.performance_start,
                SvTaskRevisionRecord.performance_end,
                SvTaskRevisionRecord.operating_scope,
                SvTaskRevisionRecord.scope_migration_status,
            ).order_by(SvTaskRevisionRecord.task_id, SvTaskRevisionRecord.revision)
        )
    ).all()
    items: list[ScopeBackfillPlanItem] = []
    skipped = 0
    for row in rows:
        if row.operating_scope is not None or row.scope_migration_status == "native":
            skipped += 1
            continue
        items.append(
            map_legacy_revision_to_scope(
                task_id=row.task_id,
                revision=row.revision,
                market=row.market,
                platform=row.platform,
                performance_start=row.performance_start,
                performance_end=row.performance_end,
            )
        )
    return items, skipped


async def execute_scope_backfill(
    session: AsyncSession,
    *,
    dry_run: bool = True,
) -> ScopeBackfillReport:
    """Run dry-run or execute backfill (caller owns commit/rollback).

    On execute, temporarily disables ``trg_sv_task_revisions_immutable`` inside the
    current transaction (PostgreSQL 17 SHARE ROW EXCLUSIVE transactional DDL lock),
    updates ONLY the three new scope columns (never modifying scalar columns or
    ``brief_digest``), re-enables the trigger, and appends an immutable row to
    ``scope_backfill_audit_runs``.
    """
    now = datetime.now(UTC)
    items, skipped = await plan_scope_backfill(session)
    mapped_count = sum(1 for item in items if item.status == "backfilled_legacy")
    needs_manual_count = sum(1 for item in items if item.status == "needs_manual_scope")
    serialized_items = [
        {
            "task_id": str(item.task_id),
            "revision": item.revision,
            "status": item.status,
            "reason": item.reason,
        }
        for item in items
    ]
    if dry_run:
        return ScopeBackfillReport(
            mode="dry-run",
            executed_at=now.isoformat(),
            processed_count=len(items),
            mapped_count=mapped_count,
            needs_manual_count=needs_manual_count,
            skipped_count=skipped,
            audit_run_id=None,
            items=serialized_items,
        )

    await session.execute(
        text("ALTER TABLE sv_task_revisions DISABLE TRIGGER trg_sv_task_revisions_immutable")
    )
    try:
        for item in items:
            await session.execute(
                update(SvTaskRevisionRecord)
                .where(
                    SvTaskRevisionRecord.task_id == item.task_id,
                    SvTaskRevisionRecord.revision == item.revision,
                    SvTaskRevisionRecord.operating_scope.is_(None),
                )
                .values(
                    operating_scope=item.operating_scope,
                    operating_scope_sha256=item.operating_scope_sha256,
                    scope_migration_status=item.status,
                )
            )
    finally:
        await session.execute(
            text("ALTER TABLE sv_task_revisions ENABLE TRIGGER trg_sv_task_revisions_immutable")
        )

    audit_id = uuid4()
    reasons: dict[str, int] = {}
    for item in items:
        reasons[item.reason] = reasons.get(item.reason, 0) + 1
    session.add(
        ScopeBackfillAuditRunRecord(
            id=audit_id,
            executed_at=now,
            mode="execute",
            processed_count=len(items),
            mapped_count=mapped_count,
            needs_manual_count=needs_manual_count,
            skipped_count=skipped,
            summary={
                "reason_counts": reasons,
                "legacy_default_brand": list(LEGACY_DEFAULT_BRAND),
                "platform_channel_map": LEGACY_PLATFORM_CHANNEL_MAP,
            },
        )
    )
    await session.flush()
    return ScopeBackfillReport(
        mode="execute",
        executed_at=now.isoformat(),
        processed_count=len(items),
        mapped_count=mapped_count,
        needs_manual_count=needs_manual_count,
        skipped_count=skipped,
        audit_run_id=str(audit_id),
        items=serialized_items,
    )


async def _run_cli(database_url: str, *, dry_run: bool) -> dict[str, Any]:
    engine = create_async_engine(database_url, pool_pre_ping=True)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with session_factory() as session, session.begin():
            report = await execute_scope_backfill(session, dry_run=dry_run)
            if dry_run:
                await session.rollback()
        return report.to_dict()
    finally:
        await engine.dispose()


def main(argv: list[str] | None = None) -> int:
    from app.settings import settings

    parser = argparse.ArgumentParser(
        description="Idempotent standalone backfill for 6-dim StoreExecutionScope."
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true", help="Plan only; write nothing.")
    mode.add_argument(
        "--execute",
        action="store_true",
        help="Execute backfill and append an immutable audit row.",
    )
    parser.add_argument(
        "--database-url",
        default=settings.database_url,
        help="Override REM_DATABASE_URL.",
    )
    args = parser.parse_args(argv)
    result = asyncio.run(_run_cli(args.database_url, dry_run=args.dry_run))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
