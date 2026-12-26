"""Daily points ledger reconciliation against event logs, price cards, and D-75 cost cap."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.points_ledger_models import PointsLedgerEntryRecord
from app.adapters.db.points_ledger_repository import PointsLedgerRepository
from app.adapters.db.tenant_guard import resolve_session_tenant
from app.adapters.db.video_project_models import (
    VideoProjectEventRecord,
    VideoProjectRecord,
)
from app.domain.billing.ledger import DailyReconciliationReport, LedgerDiscrepancy
from app.domain.billing.price_card import (
    PriceCardError,
    PriceCardRegistry,
    get_default_price_card_registry,
)

_ATTEMPT_EVENT_TYPES = (
    "video.project.video_submit_attempted",
    "video.project.image_submit_attempted",
    "video.project.tts_submit_attempted",
    "video.project.text_submit_attempted",
)


class PointsLedgerReconciliationService:
    """Commit-free daily reconciliation service detecting 4 classes of discrepancies."""

    def __init__(
        self,
        session: AsyncSession,
        *,
        tenant_id: UUID | None = None,
        registry: PriceCardRegistry | None = None,
        dangling_threshold_seconds: int = 3600,
    ) -> None:
        self._session = session
        self._tenant_id = resolve_session_tenant(session, tenant_id)
        self._repo = PointsLedgerRepository(session, tenant_id=self._tenant_id)
        self._registry = registry or get_default_price_card_registry()
        self._dangling_threshold_seconds = dangling_threshold_seconds

    async def run(
        self,
        *,
        report_date: str | None = None,
        now: datetime | None = None,
    ) -> DailyReconciliationReport:
        current = now or datetime.now(UTC)
        date_str = report_date or current.date().isoformat()
        since: datetime | None = None
        until: datetime | None = None
        if report_date is not None:
            parsed_day = datetime.fromisoformat(report_date).replace(tzinfo=UTC)
            since = parsed_day
            until = parsed_day + timedelta(days=1)

        entries = await self._repo.list_entries_for_reconciliation(since=since, until=until)
        discrepancies: list[LedgerDiscrepancy] = []

        by_reservation: dict[UUID, list[PointsLedgerEntryRecord]] = {}
        for entry in entries:
            by_reservation.setdefault(entry.reservation_id, []).append(entry)

        # 1. Dangling reservations & 3. Price-card recalculation drift & 4. Post-hoc cost cap breach
        for reservation_id, group in by_reservation.items():
            reserve = next((e for e in group if e.entry_type == "reserve"), None)
            terminal = next((e for e in group if e.entry_type in {"settle", "release"}), None)
            if reserve is not None and terminal is None:
                age_seconds = (current - reserve.created_at).total_seconds()
                if age_seconds >= self._dangling_threshold_seconds:
                    discrepancies.append(
                        LedgerDiscrepancy(
                            kind="dangling_reservation",
                            reservation_id=reservation_id,
                            project_id=reserve.project_id,
                            job_id=reserve.job_id,
                            step_key=reserve.step_key,
                            operation=reserve.operation,
                            detail=(
                                f"Reservation {reservation_id} has remained open for "
                                f"{int(age_seconds)}s without settle/release."
                            ),
                            metadata={
                                "credits": reserve.credits,
                                "age_seconds": int(age_seconds),
                                "price_card_version": reserve.price_card_version,
                            },
                        )
                    )
            if terminal is not None and terminal.entry_type == "settle":
                resolution = (
                    terminal.entry_metadata.get("resolution")
                    if isinstance(terminal.entry_metadata, dict)
                    else None
                )
                try:
                    recomputed = self._registry.recompute_from_receipt(
                        version=terminal.price_card_version,
                        operation=terminal.operation,  # type: ignore[arg-type]
                        model=terminal.model,
                        units=dict(terminal.units or {}),
                        resolution=resolution if isinstance(resolution, str) else None,
                    )
                    recorded_cost = Decimal(str(terminal.estimated_cost_cny)).quantize(
                        Decimal("0.000001")
                    )
                    if (
                        recomputed.credits != terminal.credits
                        or recomputed.estimated_cost_cny != recorded_cost
                    ):
                        discrepancies.append(
                            LedgerDiscrepancy(
                                kind="price_card_recalc_drift",
                                reservation_id=reservation_id,
                                project_id=terminal.project_id,
                                job_id=terminal.job_id,
                                step_key=terminal.step_key,
                                operation=terminal.operation,
                                detail=(
                                    f"Recorded ({terminal.credits} credits, "
                                    f"¥{recorded_cost}) differs from recomputed "
                                    f"({recomputed.credits} credits, "
                                    f"¥{recomputed.estimated_cost_cny}) under "
                                    f"{terminal.price_card_version}."
                                ),
                                metadata={
                                    "price_card_version": terminal.price_card_version,
                                    "recorded_credits": terminal.credits,
                                    "recomputed_credits": recomputed.credits,
                                    "recorded_cost_cny": str(recorded_cost),
                                    "recomputed_cost_cny": str(recomputed.estimated_cost_cny),
                                },
                            )
                        )
                except PriceCardError as exc:
                    discrepancies.append(
                        LedgerDiscrepancy(
                            kind="price_card_recalc_drift",
                            reservation_id=reservation_id,
                            project_id=terminal.project_id,
                            job_id=terminal.job_id,
                            step_key=terminal.step_key,
                            operation=terminal.operation,
                            detail=f"Unable to recompute price card entry: {exc}",
                            metadata={"price_card_version": terminal.price_card_version},
                        )
                    )

                if (
                    isinstance(terminal.entry_metadata, dict)
                    and terminal.entry_metadata.get("cost_cap_breach_post_hoc") is True
                ):
                    discrepancies.append(
                        LedgerDiscrepancy(
                            kind="cost_cap_breach_post_hoc",
                            reservation_id=reservation_id,
                            project_id=terminal.project_id,
                            job_id=terminal.job_id,
                            step_key=terminal.step_key,
                            operation=terminal.operation,
                            detail=(
                                f"Post-hoc cost per credit ¥{terminal.cost_per_credit_cny} "
                                "exceeded D-75 ¥0.025 cap."
                            ),
                            metadata={
                                "cost_per_credit_cny": str(terminal.cost_per_credit_cny),
                                "estimated_cost_cny": str(terminal.estimated_cost_cny),
                                "credits": terminal.credits,
                            },
                        )
                    )

        # 2. Event stream <-> ledger mismatch for video_project reserve entries
        attempt_events_query = (
            select(
                VideoProjectEventRecord.project_id,
                VideoProjectEventRecord.event_type,
                VideoProjectEventRecord.payload,
                VideoProjectEventRecord.created_at,
            )
            .join(
                VideoProjectRecord,
                VideoProjectRecord.id == VideoProjectEventRecord.project_id,
            )
            .where(
                VideoProjectRecord.tenant_id == self._tenant_id,
                VideoProjectEventRecord.event_type.in_(_ATTEMPT_EVENT_TYPES),
            )
        )
        if since is not None and until is not None:
            attempt_events_query = attempt_events_query.where(
                VideoProjectEventRecord.created_at >= since,
                VideoProjectEventRecord.created_at < until,
            )
        event_rows = (await self._session.execute(attempt_events_query)).all()
        reserve_attempt_ids = {
            e.attempt_id for e in entries if e.entry_type == "reserve" and e.attempt_id is not None
        }
        for project_id, event_type, payload, _created_at in event_rows:
            raw_attempt_id = payload.get("attempt_id") if isinstance(payload, dict) else None
            if not isinstance(raw_attempt_id, str) or not raw_attempt_id:
                # Pre-ledger legacy event: do not fabricate errors for pre-M3-1 history.
                continue
            try:
                attempt_uuid = UUID(raw_attempt_id)
            except ValueError:
                continue
            if attempt_uuid not in reserve_attempt_ids:
                discrepancies.append(
                    LedgerDiscrepancy(
                        kind="event_ledger_mismatch",
                        reservation_id=attempt_uuid,
                        project_id=project_id,
                        job_id=None,
                        step_key=(
                            payload.get("step")
                            if isinstance(payload, dict) and isinstance(payload.get("step"), str)
                            else None
                        ),
                        operation=event_type.removeprefix("video.project.").removesuffix(
                            "_submit_attempted"
                        ),
                        detail=(
                            f"Event {event_type} (attempt_id={attempt_uuid}) has no matching "
                            "reserve entry in points_ledger_entries."
                        ),
                        metadata={"event_type": event_type},
                    )
                )

        return DailyReconciliationReport(
            tenant_id=self._tenant_id,
            report_date=date_str,
            total_entries_checked=len(entries),
            total_reservations_checked=len(by_reservation),
            discrepancies=tuple(discrepancies),
        )
