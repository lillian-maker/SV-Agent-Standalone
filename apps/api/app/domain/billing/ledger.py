"""Domain types and pluggable usage reporter contract for the points ledger."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal, Protocol
from uuid import UUID

from app.domain.billing.price_card import LiveChargeLockedError

LedgerEntryType = Literal["reserve", "settle", "release"]
LedgerScopeType = Literal["video_project", "script_generation", "standalone"]
LedgerOperation = Literal[
    "text",
    "image",
    "video",
    "tts",
    "aspect_reframe",
    "avatar_video",
    "lip_sync",
    "dubbing_tts",
    "translation",
]
ReportingMode = Literal["local_only"]
DiscrepancyKind = Literal[
    "dangling_reservation",
    "event_ledger_mismatch",
    "price_card_recalc_drift",
    "cost_cap_breach_post_hoc",
    "external_ledger_drift",
    "waiver_daily_limit_exceeded",
]


@dataclass(frozen=True, slots=True)
class LedgerReportPayload:
    entry_id: UUID
    reservation_id: UUID
    tenant_id: UUID
    billing_account_id: UUID | None
    entry_type: LedgerEntryType
    scope_type: LedgerScopeType
    operation: LedgerOperation
    model: str
    price_card_version: str
    credits: int
    estimated_cost_cny: Decimal
    outcome: str
    occurred_at: datetime


class PointsUsageReporter(Protocol):
    """Pluggable outbound reporter for future Sage Store authoritative ledger sync."""

    @property
    def reporting_mode(self) -> str: ...

    async def report(self, entry: LedgerReportPayload) -> None: ...


class LocalNoopPointsReporter:
    """Default zero-egress reporter: records locally only with zero network calls."""

    reporting_mode: str = "local_only"

    async def report(self, entry: LedgerReportPayload) -> None:
        return None


@dataclass(frozen=True, slots=True)
class ProjectLedgerSummary:
    entry_count: int
    credits_reserved_active: int
    credits_settled: int
    credits_released: int
    estimated_cost_cny: Decimal
    price_card_versions: tuple[str, ...]
    pricing_mode: Literal["synthetic", "live", "legacy_unpriced"]
    is_legacy_unpriced: bool
    latest_price_card_version: str | None


@dataclass(frozen=True, slots=True)
class TenantProjectUsageSummary:
    project_id: UUID
    project_title: str
    scene_key: str
    credits_reserved_active: int
    credits_settled: int
    credits_released: int
    estimated_cost_cny: Decimal | None
    price_card_versions: tuple[str, ...]
    pricing_mode: Literal["synthetic", "live", "legacy_unpriced"]
    is_legacy_unpriced: bool
    entry_count: int
    last_entry_at: datetime | None


@dataclass(frozen=True, slots=True)
class LedgerDiscrepancy:
    kind: DiscrepancyKind
    reservation_id: UUID | None
    project_id: UUID | None
    job_id: UUID | None
    step_key: str | None
    operation: str | None
    detail: str
    metadata: dict[str, Any]


@dataclass(frozen=True, slots=True)
class DailyReconciliationReport:
    tenant_id: UUID
    report_date: str
    total_entries_checked: int
    total_reservations_checked: int
    discrepancies: tuple[LedgerDiscrepancy, ...]

    @property
    def ok(self) -> bool:
        return not self.discrepancies


def assert_live_charge_disabled_or_approved(
    *,
    live_charge_enabled: bool,
    live_adapter_registered: bool = False,
) -> None:
    """Wave-4 lock: fail closed if live charge is enabled without an approved live adapter."""
    if live_charge_enabled and not live_adapter_registered:
        raise LiveChargeLockedError(
            "REM_STORE_WORKFLOW_LIVE_CHARGE_ENABLED is locked (Wave-4 guard). "
            "Keep it false until formal store-official activation and sign-off."
        )
