"""Daily points ledger reconciliation against event logs, price cards, and D-75 cost cap."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.adapters.db.points_ledger_models import PointsLedgerEntryRecord
from app.adapters.db.points_ledger_repository import PointsLedgerRepository
from app.adapters.db.tenant_guard import (
    SYSTEM_QUERY_EXECUTION_OPTION,
    resolve_session_tenant,
    tenant_scope,
)
from app.adapters.db.video_project_models import (
    VideoProjectEventRecord,
    VideoProjectRecord,
)
from app.application.points_ledger import PointsLedgerService
from app.domain.billing.ledger import DailyReconciliationReport, LedgerDiscrepancy
from app.domain.billing.price_card import (
    PriceCardError,
    PriceCardRegistry,
    get_default_price_card_registry,
)
from app.settings import settings

STANDALONE_RESERVATION_TIMEOUT_REASON = "STANDALONE_RESERVATION_TIMEOUT"


@dataclass(frozen=True, slots=True)
class StandaloneReconciliationResult:
    scanned: int
    released_count: int
    already_terminal_count: int
    released_reservation_ids: tuple[UUID, ...]
    estimated_cost_cny_total: Decimal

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

    async def reconcile_timed_out_standalone_reservations(
        self,
        *,
        timeout_seconds: int | None = None,
        now: datetime | None = None,
    ) -> StandaloneReconciliationResult:
        """Release timed-out standalone translation/script_generation reserves safely (commit-free).

        Uses row-level locking on the reserve row (shared with settle/release) so a late settle
        and timeout release can NEVER both succeed for the same reservation. Preserves the
        estimated provider cost on the release entry flagged for manual cost review.
        """
        current = now or datetime.now(UTC)
        threshold = (
            settings.standalone_reservation_timeout_seconds
            if timeout_seconds is None
            else int(timeout_seconds)
        )
        cutoff = current - timedelta(seconds=threshold)
        candidates = await self._repo.list_open_standalone_reserves_before(cutoff=cutoff)
        ledger = PointsLedgerService(
            self._session,
            tenant_id=self._tenant_id,
            registry=self._registry,
        )
        released_ids: list[UUID] = []
        already_terminal = 0
        cost_total = Decimal("0.000000")
        for cand in candidates:
            locked = await self._repo.get_reserve_entry_for_update(cand.reservation_id)
            if locked is None:
                continue
            existing_terminal = await self._repo.get_terminal_entry(cand.reservation_id)
            if existing_terminal is not None:
                already_terminal += 1
                continue
            age_seconds = max(0, int((current - locked.created_at).total_seconds()))
            term = await ledger.release(
                reservation_id=locked.reservation_id,
                outcome="failed_after_accept",
                reason_code=STANDALONE_RESERVATION_TIMEOUT_REASON,
                metadata={
                    "manual_cost_review_required": True,
                    "cost_review_status": "pending_manual_review",
                    "estimated_cost_cny": str(locked.estimated_cost_cny),
                    "reconciled_by": "standalone_reservation_timeout",
                    "timeout_seconds": threshold,
                    "age_seconds": age_seconds,
                },
            )
            if term is None:
                continue
            if (
                term.entry_type == "release"
                and term.reason_code == STANDALONE_RESERVATION_TIMEOUT_REASON
            ):
                released_ids.append(locked.reservation_id)
                cost_total += Decimal(str(term.estimated_cost_cny)).quantize(Decimal("0.000001"))
            else:
                already_terminal += 1
        return StandaloneReconciliationResult(
            scanned=len(candidates),
            released_count=len(released_ids),
            already_terminal_count=already_terminal,
            released_reservation_ids=tuple(released_ids),
            estimated_cost_cny_total=cost_total.quantize(Decimal("0.000001")),
        )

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
                    if terminal.pricing_kind == "sell" and terminal.sell_price_card_version:
                        from app.domain.billing.sell_price_card import (
                            get_default_sell_price_card_registry,
                        )

                        sell_reg = get_default_sell_price_card_registry(
                            version_override=terminal.sell_price_card_version
                        )
                        if terminal.operation == "video":
                            secs = max(1, int(Decimal(str((terminal.units or {}).get("seconds", 1)))))
                            tier = sell_reg.quality_tier_for_resolution(
                                resolution if isinstance(resolution, str) else None
                            )
                            expected_credits = sell_reg.quote_shot_video(
                                provider_duration_seconds=secs,
                                quality_tier=tier,
                                aspect_ratio="9:16",
                                version=terminal.sell_price_card_version,
                            ).credits
                        elif terminal.operation == "tts":
                            expected_credits = sell_reg.quote_shot_tts_assembly(
                                version=terminal.sell_price_card_version
                            ).credits
                        elif terminal.operation == "translation":
                            expected_credits = sell_reg.quote_translation(
                                version=terminal.sell_price_card_version
                            ).credits
                        else:
                            expected_credits = 0
                        if expected_credits != terminal.credits:
                            discrepancies.append(
                                LedgerDiscrepancy(
                                    kind="price_card_recalc_drift",
                                    reservation_id=reservation_id,
                                    project_id=terminal.project_id,
                                    job_id=terminal.job_id,
                                    step_key=terminal.step_key,
                                    operation=terminal.operation,
                                    detail=(
                                        f"Recorded sell ({terminal.credits} credits) differs from "
                                        f"recomputed ({expected_credits} credits) under "
                                        f"{terminal.sell_price_card_version}."
                                    ),
                                    metadata={
                                        "sell_price_card_version": terminal.sell_price_card_version,
                                        "recorded_credits": terminal.credits,
                                        "recomputed_credits": expected_credits,
                                    },
                                )
                            )
                    else:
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
                    spec_key = terminal.entry_metadata.get("spec_key")
                    if isinstance(spec_key, str) and spec_key.endswith(":included"):
                        cap_str = str(terminal.entry_metadata.get("included_cost_cap_cny", ""))
                        cum_str = str(
                            terminal.entry_metadata.get("project_included_cost_after_cny", "")
                        )
                        detail = (
                            f"Post-hoc cumulative included cost ¥{cum_str} exceeded "
                            f"per-project D-75 cap ¥{cap_str}."
                        )
                        meta = {
                            "spec_key": spec_key,
                            "estimated_cost_cny": str(terminal.estimated_cost_cny),
                            "project_included_cost_after_cny": cum_str,
                            "included_cost_cap_cny": cap_str,
                            "credits": terminal.credits,
                        }
                    else:
                        detail = (
                            f"Post-hoc cost per credit ¥{terminal.cost_per_credit_cny} "
                            "exceeded D-75 ¥0.025 cap."
                        )
                        meta = {
                            "cost_per_credit_cny": str(terminal.cost_per_credit_cny),
                            "estimated_cost_cny": str(terminal.estimated_cost_cny),
                            "credits": terminal.credits,
                        }
                    discrepancies.append(
                        LedgerDiscrepancy(
                            kind="cost_cap_breach_post_hoc",
                            reservation_id=reservation_id,
                            project_id=terminal.project_id,
                            job_id=terminal.job_id,
                            step_key=terminal.step_key,
                            operation=terminal.operation,
                            detail=detail,
                            metadata=meta,
                        )
                    )
            if (
                terminal is not None
                and terminal.entry_type == "release"
                and isinstance(terminal.entry_metadata, dict)
                and terminal.entry_metadata.get("manual_cost_review_required") is True
                and terminal.entry_metadata.get("cost_review_status") == "pending_manual_review"
            ):
                discrepancies.append(
                    LedgerDiscrepancy(
                        kind="dangling_reservation",
                        reservation_id=reservation_id,
                        project_id=terminal.project_id,
                        job_id=terminal.job_id,
                        step_key=terminal.step_key,
                        operation=terminal.operation,
                        detail=(
                            f"Standalone reservation {reservation_id} timed out and was released "
                            f"to seller (estimated cost ¥{terminal.estimated_cost_cny} pending "
                            "manual review)."
                        ),
                        metadata={
                            "manual_cost_review_required": True,
                            "cost_review_status": "pending_manual_review",
                            "estimated_cost_cny": str(terminal.estimated_cost_cny),
                            "credits_released": int(terminal.credits),
                            "reason_code": terminal.reason_code,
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

        # 5. B4: Check external ledger sync drift & daily waiver cap freezes
        for entry in entries:
            if entry.external_sync_status in {"pending_sync", "unknown", "sync_failed"}:
                discrepancies.append(
                    LedgerDiscrepancy(
                        kind="external_ledger_drift",
                        reservation_id=entry.reservation_id,
                        project_id=entry.project_id,
                        job_id=entry.job_id,
                        step_key=entry.step_key,
                        operation=entry.operation,
                        detail=(
                            f"External ledger sync status is {entry.external_sync_status} "
                            f"for entry {entry.id}."
                        ),
                        metadata={
                            "external_sync_status": entry.external_sync_status,
                            "external_reservation_id": entry.external_reservation_id,
                        },
                    )
                )
        waivers = await self._repo.list_waivers_for_reconciliation(since=since, until=until)
        for waiver in waivers:
            if waiver.waiver_status == "frozen_daily_cap":
                discrepancies.append(
                    LedgerDiscrepancy(
                        kind="waiver_daily_limit_exceeded",
                        reservation_id=waiver.original_reservation_id,
                        project_id=waiver.project_id,
                        job_id=None,
                        step_key=None,
                        operation=None,
                        detail=(
                            f"Waiver for project {waiver.project_id} hit daily cap "
                            "and remains frozen pending manual review."
                        ),
                        metadata={
                            "credits": int(waiver.credits),
                            "price_card_version": waiver.price_card_version,
                            "waiver_reason_code": waiver.waiver_reason_code,
                        },
                    )
                )

        return DailyReconciliationReport(
            tenant_id=self._tenant_id,
            report_date=date_str,
            total_entries_checked=len(entries),
            total_reservations_checked=len(by_reservation),
            discrepancies=tuple(discrepancies),
        )


async def reconcile_timed_out_standalone_reservations(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    timeout_seconds: int | None = None,
    now: datetime | None = None,
) -> StandaloneReconciliationResult:
    """Cross-tenant scan releasing timed-out standalone translation/script_generation reserves."""
    current = now or datetime.now(UTC)
    threshold = (
        settings.standalone_reservation_timeout_seconds
        if timeout_seconds is None
        else int(timeout_seconds)
    )
    cutoff = current - timedelta(seconds=threshold)
    terminal_alias = PointsLedgerEntryRecord.__table__.alias("ple_standalone_scan_term")

    async with session_factory() as s_scan:
        tenant_ids = list(
            (
                await s_scan.scalars(
                    select(PointsLedgerEntryRecord.tenant_id)
                    .distinct()
                    .where(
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
                    .execution_options(**{SYSTEM_QUERY_EXECUTION_OPTION: True})
                )
            ).all()
        )

    scanned_total = 0
    released_total = 0
    already_terminal_total = 0
    released_ids: list[UUID] = []
    cost_total = Decimal("0.000000")
    for tid in tenant_ids:
        with tenant_scope(tid):
            async with session_factory() as session, session.begin():
                res = await PointsLedgerReconciliationService(
                    session, tenant_id=tid
                ).reconcile_timed_out_standalone_reservations(
                    timeout_seconds=threshold,
                    now=current,
                )
                scanned_total += res.scanned
                released_total += res.released_count
                already_terminal_total += res.already_terminal_count
                released_ids.extend(res.released_reservation_ids)
                cost_total += res.estimated_cost_cny_total
    return StandaloneReconciliationResult(
        scanned=scanned_total,
        released_count=released_total,
        already_terminal_count=already_terminal_total,
        released_reservation_ids=tuple(released_ids),
        estimated_cost_cny_total=cost_total.quantize(Decimal("0.000001")),
    )
