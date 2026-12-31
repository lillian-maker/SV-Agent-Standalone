"""Commit-free application service for append-only points ledger operations."""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.points_ledger_models import (
    CreditWaiverEntryRecord,
    PointsLedgerEntryRecord,
)
from app.adapters.db.points_ledger_repository import PointsLedgerRepository
from app.adapters.db.tenant_repository import TenantRepository
from app.adapters.db.video_project_models import VideoProjectSubmitAttemptRecord
from app.domain.billing.ledger import (
    LedgerOperation,
    LedgerReportPayload,
    LedgerScopeType,
    LocalNoopPointsReporter,
    PointsUsageReporter,
    assert_live_charge_disabled_or_approved,
)
from app.domain.billing.price_card import (
    CostCapExceeded,
    PriceCardRegistry,
    PricingQuote,
    get_default_price_card_registry,
)
from app.domain.billing.sell_price_card import (
    SellPriceCardRegistry,
    SellQuote,
    get_default_sell_price_card_registry,
)
from app.domain.video.budget import BudgetExceeded
from app.ports.points_ledger import InsufficientCreditsError
from app.settings import settings

LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class ProjectWaiverResult:
    waived_count: int
    frozen_daily_cap_count: int
    skipped_unreconciled_count: int
    waived_credits: int
    frozen_credits: int


@dataclass(frozen=True, slots=True)
class FrozenWaiverResolutionResult:
    waiver: CreditWaiverEntryRecord
    replayed: bool
    decision: Literal["waive", "charge"]


class ArtifactWaivedNotDeliverableError(Exception):
    code = "ARTIFACT_WAIVED_NOT_DELIVERABLE"


class FrozenWaiverNotFoundError(Exception):
    code = "WAIVER_NOT_FOUND"


class FrozenWaiverStateError(Exception):
    code = "WAIVER_NOT_FROZEN"


class FrozenWaiverConflictError(Exception):
    code = "WAIVER_ALREADY_RESOLVED"


class LedgerIdempotencyConflictError(Exception):
    """Raised when reserve_sell sees an existing reserve with the same idempotency key and a different reservation_id."""

    code = "IDEMPOTENCY_CONFLICT"

    def __init__(
        self,
        message: str,
        *,
        existing_reservation_id: UUID,
        existing_entry_id: UUID,
    ) -> None:
        super().__init__(message)
        self.existing_reservation_id = existing_reservation_id
        self.existing_entry_id = existing_entry_id


_MAX_ASSET_LINEAGE_DEPTH = 16


def _is_sha256_hex(value: object) -> bool:
    return (
        isinstance(value, str)
        and len(value) == 64
        and all(ch in "0123456789abcdefABCDEF" for ch in value)
    )


def _compute_file_sha256(file_path: Path) -> str:
    digest = hashlib.sha256()
    with file_path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


_BLOCKING_WAIVER_REASONS: frozenset[str] = frozenset(
    {
        "WAIVER_TECH_REVIEW_FAILED",
        "WAIVER_DAILY_LIMIT_EXCEEDED",
        "WAIVER_MANUAL_APPROVED",
        "WAIVER_APPEAL_UPHELD",
    }
)


def _latest_waivers_map(
    waivers: Sequence[CreditWaiverEntryRecord],
) -> dict[UUID, CreditWaiverEntryRecord]:
    latest: dict[UUID, CreditWaiverEntryRecord] = {}
    for w in sorted(waivers, key=lambda row: int(row.sequence)):
        latest[w.original_reservation_id] = w
    return latest


def _is_blocking_waiver_row(w: CreditWaiverEntryRecord) -> bool:
    return w.waiver_status in {"waived", "frozen_daily_cap"} and (
        w.waiver_reason_code in _BLOCKING_WAIVER_REASONS
        or (w.entry_metadata or {}).get("trigger_reason") == "WAIVER_TECH_REVIEW_FAILED"
    )


def _compute_waiver_block_sets(
    waivers: Sequence[CreditWaiverEntryRecord],
) -> tuple[set[str], set[UUID], list[CreditWaiverEntryRecord]]:
    """Compute (blocked_assembled_sha256s, active_blocked_shot_version_ids, legacy_unscoped_active)."""
    latest_by_res = _latest_waivers_map(waivers)
    reservations_by_sha: dict[str, set[UUID]] = {}
    for w in waivers:
        if w.waiver_reason_code not in {
            "WAIVER_TECH_REVIEW_FAILED",
            "WAIVER_DAILY_LIMIT_EXCEEDED",
            "WAIVER_APPEAL_UPHELD",
        }:
            continue
        sha = (w.entry_metadata or {}).get("assembled_sha256")
        if isinstance(sha, str) and len(sha) == 64:
            reservations_by_sha.setdefault(sha, set()).add(w.original_reservation_id)

    blocked_shas: set[str] = set()
    for sha, res_ids in reservations_by_sha.items():
        # An assembled artifact sha256 stays blocked unless EVERY reservation attached
        # to that failed assembly has been manually confirmed charged by ops.
        all_manual_charged = all(
            (lat := latest_by_res.get(rid)) is not None
            and lat.waiver_status == "reinstated"
            and lat.waiver_reason_code == "WAIVER_MANUAL_CHARGED"
            for rid in res_ids
        )
        if not all_manual_charged:
            blocked_shas.add(sha)

    active_blocked_sv_ids: set[UUID] = set()
    legacy_unscoped_active: list[CreditWaiverEntryRecord] = []
    for w in latest_by_res.values():
        if not _is_blocking_waiver_row(w):
            continue
        meta = w.entry_metadata or {}
        raw_sv = meta.get("shot_version_id")
        raw_sha = meta.get("assembled_sha256")
        has_sv = False
        if isinstance(raw_sv, str) and raw_sv:
            try:
                active_blocked_sv_ids.add(UUID(raw_sv))
                has_sv = True
            except ValueError:
                pass
        has_sha = isinstance(raw_sha, str) and len(raw_sha) == 64
        if not has_sv and not has_sha:
            legacy_unscoped_active.append(w)
    return blocked_shas, active_blocked_sv_ids, legacy_unscoped_active


class PointsLedgerService:
    """Commit-free service managing reserve / settle / release entries in PostgreSQL."""

    def __init__(
        self,
        session: AsyncSession,
        *,
        tenant_id: UUID | None = None,
        registry: PriceCardRegistry | None = None,
        reporter: PointsUsageReporter | None = None,
        live_charge_enabled: bool | None = None,
        price_card_version: str | None = None,
        sell_registry: SellPriceCardRegistry | None = None,
        sell_price_card_version: str | None = None,
    ) -> None:
        self._session = session
        self._repo = PointsLedgerRepository(session, tenant_id=tenant_id)
        self._price_card_version = price_card_version or settings.price_card_version
        self._registry = registry or get_default_price_card_registry(self._price_card_version)
        self._sell_price_card_version = (
            sell_price_card_version or settings.sell_price_card_version
        )
        self._sell_registry = sell_registry or get_default_sell_price_card_registry(
            version_override=self._sell_price_card_version
        )
        self._reporter: PointsUsageReporter = reporter or LocalNoopPointsReporter()
        self._live_charge_enabled = (
            settings.store_workflow_live_charge_enabled
            if live_charge_enabled is None
            else live_charge_enabled
        )

    @property
    def repository(self) -> PointsLedgerRepository:
        return self._repo

    @property
    def registry(self) -> PriceCardRegistry:
        return self._registry

    async def reserve(
        self,
        *,
        reservation_id: UUID,
        idempotency_key: str,
        scope_type: LedgerScopeType,
        operation: LedgerOperation,
        provider: str,
        model: str,
        units: Mapping[str, Any],
        resolution: str | None = None,
        project_id: UUID | None = None,
        job_id: UUID | None = None,
        step_key: str | None = None,
        attempt_id: UUID | None = None,
        project_credit_limit: int | None = None,
        project_credit_used: int = 0,
        lock_tenant: bool = True,
        metadata: dict[str, Any] | None = None,
    ) -> tuple[PointsLedgerEntryRecord, PricingQuote]:
        assert_live_charge_disabled_or_approved(
            live_charge_enabled=self._live_charge_enabled,
            live_adapter_registered=False,
        )
        if operation == "aspect_reframe":
            raise ValueError("Use reserve_sell() for seller-side aspect_reframe operations.")
        quote = self._registry.quote(
            operation=operation,
            model=model,
            units=units,
            resolution=resolution,
            version=self._price_card_version,
            enforce_cost_cap=True,
        )
        billing_account_id = await self._resolve_billing_account_id()
        if lock_tenant:
            account = await self._repo.lock_tenant_account(
                billing_account_id=billing_account_id
            )
            tenant_limit = account.synthetic_credit_limit
        else:
            existing_account = await self._repo.get_tenant_account()
            tenant_limit = (
                existing_account.synthetic_credit_limit if existing_account is not None else None
            )

        # Check project credit hard cap (safety circuit breaker; 0 strictly blocks).
        if project_credit_limit is not None and quote.credits > 0:
            if project_credit_used + quote.credits > project_credit_limit:
                raise BudgetExceeded(
                    "BUDGET_CREDITS_LIMIT",
                    f"Project credits {project_credit_used + quote.credits} exceed "
                    f"limit {project_credit_limit}.",
                )
        elif project_credit_limit == 0 and quote.credits > 0:
            raise BudgetExceeded(
                "BUDGET_CREDITS_LIMIT",
                "Project credit limit is 0; paid calls are blocked.",
            )

        # Check tenant-level synthetic credit pool limit if configured.
        if tenant_limit is not None and quote.credits > 0:
            active_reserved, settled, _released = await self._repo.get_tenant_credit_totals()
            projected_tenant = active_reserved + settled + quote.credits
            if projected_tenant > tenant_limit:
                raise BudgetExceeded(
                    "BUDGET_CREDITS_LIMIT",
                    f"Tenant credits {projected_tenant} exceed synthetic limit {tenant_limit}.",
                )

        # B8 / AD-11: unified tenant quota check. lock_tenant=False only means the
        # caller already holds the tenant account row lock, NOT skip quota checks.
        if quote.credits > 0:
            from app.application.tenant_quotas import TenantQuotaService

            await TenantQuotaService(
                self._session, tenant_id=self._repo.tenant_id
            ).enforce_credit_quotas(
                required_credits=quote.credits,
                project_id=project_id,
                channel="ledger",
            )

        record = await self._repo.append_entry(
            entry_id=uuid4(),
            reservation_id=reservation_id,
            idempotency_key=idempotency_key,
            entry_type="reserve",
            scope_type=scope_type,
            operation=operation,
            provider=provider,
            model=model,
            price_card_version=quote.price_card_version,
            pricing_mode=quote.pricing_mode,
            live_charge_applied=False,
            credits=quote.credits,
            estimated_cost_cny=quote.estimated_cost_cny,
            cost_per_credit_cny=quote.cost_per_credit_cny,
            units=dict(units),
            outcome="reserved",
            billing_account_id=billing_account_id,
            project_id=project_id,
            job_id=job_id,
            step_key=step_key,
            attempt_id=attempt_id,
            reporting_mode=self._reporter.reporting_mode,
            metadata={
                "resolution": quote.resolution,
                "cost_basis": quote.cost_basis,
                **(metadata or {}),
            },
        )
        await self._report_safe(record)
        return record, quote

    def _terminal_to_quote(self, existing_terminal: PointsLedgerEntryRecord) -> PricingQuote:
        return PricingQuote(
            price_card_version=existing_terminal.price_card_version,
            pricing_mode=("live" if existing_terminal.pricing_mode == "live" else "synthetic"),
            cost_basis="synthetic_price_card",
            operation=existing_terminal.operation,  # type: ignore[arg-type]
            model=existing_terminal.model,
            resolution=(
                existing_terminal.entry_metadata.get("resolution")
                if isinstance(existing_terminal.entry_metadata, dict)
                else None
            ),
            units=dict(existing_terminal.units or {}),
            credits=existing_terminal.credits,
            estimated_cost_cny=Decimal(str(existing_terminal.estimated_cost_cny)),
            cost_per_credit_cny=Decimal(str(existing_terminal.cost_per_credit_cny)),
            usage_estimated=bool(
                isinstance(existing_terminal.entry_metadata, dict)
                and existing_terminal.entry_metadata.get("usage_estimated")
            ),
            cost_cap_breach_post_hoc=bool(
                isinstance(existing_terminal.entry_metadata, dict)
                and existing_terminal.entry_metadata.get("cost_cap_breach_post_hoc")
            ),
        )

    def _existing_reserve_sell_result(
        self,
        existing: PointsLedgerEntryRecord,
        *,
        reservation_id: UUID,
        sell_quote: SellQuote,
    ) -> tuple[PointsLedgerEntryRecord, PricingQuote, SellQuote]:
        if existing.reservation_id != reservation_id:
            raise LedgerIdempotencyConflictError(
                "A ledger reservation with this Idempotency-Key already exists.",
                existing_reservation_id=existing.reservation_id,
                existing_entry_id=existing.id,
            )
        raw_basis = (
            existing.entry_metadata.get("cost_basis")
            if isinstance(existing.entry_metadata, dict)
            else None
        )
        cost_basis: Literal["synthetic_price_card", "deterministic_exempt"] = (
            "deterministic_exempt"
            if raw_basis == "deterministic_exempt"
            else "synthetic_price_card"
        )
        wrapped_quote = PricingQuote(
            price_card_version=existing.price_card_version,
            pricing_mode=("live" if existing.pricing_mode == "live" else "synthetic"),
            cost_basis=cost_basis,
            operation=existing.operation,  # type: ignore[arg-type]
            model=existing.model,
            resolution=(
                existing.entry_metadata.get("resolution")
                if isinstance(existing.entry_metadata, dict)
                else None
            ),
            units=dict(existing.units or {}),
            credits=existing.credits,
            estimated_cost_cny=Decimal(str(existing.estimated_cost_cny)),
            cost_per_credit_cny=Decimal(str(existing.cost_per_credit_cny)),
            currency="CNY",
            cost_cap_breach_post_hoc=False,
            usage_estimated=False,
        )
        return existing, wrapped_quote, sell_quote

    async def settle(
        self,
        *,
        reservation_id: UUID,
        actual_units: Mapping[str, Any] | None = None,
        resolution: str | None = None,
        outcome: str = "succeeded",
        reason_code: str | None = None,
        reconciliation_id: UUID | None = None,
        usage_estimated: bool = False,
        metadata: dict[str, Any] | None = None,
    ) -> tuple[PointsLedgerEntryRecord, PricingQuote] | None:
        peek_reserve = await self._repo.get_reserve_entry(reservation_id)
        if peek_reserve is None:
            return None
        # Fixed lock order: video_projects (when :included cost cap will lock it)
        # MUST be acquired BEFORE locking the points_ledger_entries reserve row.
        if (
            peek_reserve.pricing_kind == "sell"
            and peek_reserve.sell_price_card_version
            and peek_reserve.project_id is not None
            and isinstance(peek_reserve.entry_metadata, dict)
            and str(peek_reserve.entry_metadata.get("spec_key", "")).endswith(":included")
        ):
            await self._repo.lock_video_project(peek_reserve.project_id)
        reserve_entry = await self._repo.get_reserve_entry_for_update(reservation_id)
        if reserve_entry is None:
            return None
        existing_terminal = await self._repo.get_terminal_entry(reservation_id)
        if existing_terminal is not None:
            return existing_terminal, self._terminal_to_quote(existing_terminal)

        effective_units = dict(actual_units) if actual_units is not None else dict(reserve_entry.units or {})
        effective_resolution = resolution
        if effective_resolution is None and isinstance(reserve_entry.entry_metadata, dict):
            raw_res = reserve_entry.entry_metadata.get("resolution")
            if isinstance(raw_res, str):
                effective_resolution = raw_res

        # Always settle using the reserve's locked price_card_version; never block
        # post-hoc accounting of an already-executed provider call.
        extra_settle_meta: dict[str, Any] = {}
        if reserve_entry.pricing_kind == "sell" and reserve_entry.step_key in {
            "viral_replication_decompose",
            "viral_replication_adapt",
        }:
            quote = PricingQuote(
                price_card_version=reserve_entry.price_card_version,
                pricing_mode="synthetic",
                cost_basis="synthetic_price_card",
                operation=reserve_entry.operation,  # type: ignore[arg-type]
                model=reserve_entry.model,
                resolution=effective_resolution,
                units=effective_units,
                credits=reserve_entry.credits,
                estimated_cost_cny=Decimal(str(reserve_entry.estimated_cost_cny)),
                cost_per_credit_cny=Decimal(str(reserve_entry.cost_per_credit_cny)),
                currency="CNY",
                cost_cap_breach_post_hoc=False,
                usage_estimated=usage_estimated,
            )
        elif reserve_entry.pricing_kind == "sell" and reserve_entry.sell_price_card_version:
            if reserve_entry.operation == "aspect_reframe":
                cost_quote = PricingQuote(
                    price_card_version=reserve_entry.price_card_version,
                    pricing_mode="synthetic",
                    cost_basis="deterministic_exempt",
                    operation="video",
                    model=reserve_entry.model,
                    resolution=effective_resolution,
                    units=effective_units,
                    credits=0,
                    estimated_cost_cny=Decimal("0.000000"),
                    cost_per_credit_cny=Decimal("0.000000"),
                )
            else:
                cost_quote = self._registry.quote(
                    operation=reserve_entry.operation,  # type: ignore[arg-type]
                    model=reserve_entry.model,
                    units=effective_units,
                    resolution=effective_resolution,
                    version=reserve_entry.price_card_version,
                    enforce_cost_cap=False,
                    usage_estimated=usage_estimated,
                )
            sell_quote = self._quote_sell_for_operation(
                operation=reserve_entry.operation,  # type: ignore[arg-type]
                units=effective_units,
                resolution=effective_resolution,
                version=reserve_entry.sell_price_card_version,
            )
            settle_credits = sell_quote.credits
            cost_per_credit = (
                (cost_quote.estimated_cost_cny / Decimal(settle_credits)).quantize(
                    Decimal("0.000001")
                )
                if settle_credits > 0
                else Decimal("0.000000")
            )
            card_obj = self._sell_registry.get_card(reserve_entry.sell_price_card_version)
            is_included = sell_quote.spec_key.endswith(":included")
            extra_settle_meta = {"spec_key": sell_quote.spec_key}
            if is_included:
                settle_credits = 0
                cost_per_credit = Decimal("0.000000")
                if reserve_entry.project_id is not None:
                    await self._repo.lock_video_project(reserve_entry.project_id)
                    other_included = await self._repo.get_project_included_cost_cny(
                        reserve_entry.project_id,
                        exclude_reservation_id=reservation_id,
                    )
                    cumulative_included = (
                        other_included + cost_quote.estimated_cost_cny
                    ).quantize(Decimal("0.000001"))
                else:
                    cumulative_included = cost_quote.estimated_cost_cny
                included_cap = card_obj.included_operation_max_cost_cny_per_project
                breach = cumulative_included > included_cap
                extra_settle_meta["included_cost_cap_cny"] = str(included_cap)
                extra_settle_meta["project_included_cost_after_cny"] = str(cumulative_included)
            else:
                breach = (
                    settle_credits > 0
                    and cost_per_credit > card_obj.max_variable_cost_per_credit_cny
                )
            quote = PricingQuote(
                price_card_version=reserve_entry.price_card_version,
                pricing_mode=cost_quote.pricing_mode,
                cost_basis=cost_quote.cost_basis,
                operation=cost_quote.operation,
                model=cost_quote.model,
                resolution=effective_resolution,
                units=effective_units,
                credits=settle_credits,
                estimated_cost_cny=cost_quote.estimated_cost_cny,
                cost_per_credit_cny=cost_per_credit,
                currency="CNY",
                cost_cap_breach_post_hoc=breach,
                usage_estimated=usage_estimated,
            )
        else:
            quote = self._registry.quote(
                operation=reserve_entry.operation,  # type: ignore[arg-type]
                model=reserve_entry.model,
                units=effective_units,
                resolution=effective_resolution,
                version=reserve_entry.price_card_version,
                enforce_cost_cap=False,
                usage_estimated=usage_estimated,
            )
        if quote.cost_cap_breach_post_hoc:
            LOGGER.warning(
                "post-hoc cost cap breach recorded reservation_id=%s model=%s "
                "cost_per_credit_cny=%s",
                reservation_id,
                reserve_entry.model,
                quote.cost_per_credit_cny,
            )

        try:
            async with self._session.begin_nested():
                record = await self._repo.append_entry(
                    entry_id=uuid4(),
                    reservation_id=reservation_id,
                    idempotency_key=reserve_entry.idempotency_key,
                    entry_type="settle",
                    scope_type=reserve_entry.scope_type,  # type: ignore[arg-type]
                    operation=reserve_entry.operation,  # type: ignore[arg-type]
                    provider=reserve_entry.provider,
                    model=reserve_entry.model,
                    price_card_version=quote.price_card_version,
                    pricing_mode=quote.pricing_mode,
                    live_charge_applied=False,
                    credits=quote.credits,
                    estimated_cost_cny=quote.estimated_cost_cny,
                    cost_per_credit_cny=quote.cost_per_credit_cny,
                    units=effective_units,
                    outcome=outcome,
                    reason_code=reason_code,
                    billing_account_id=reserve_entry.billing_account_id,
                    project_id=reserve_entry.project_id,
                    job_id=reserve_entry.job_id,
                    step_key=reserve_entry.step_key,
                    attempt_id=reserve_entry.attempt_id,
                    reconciliation_id=reconciliation_id,
                    reporting_mode=self._reporter.reporting_mode,
                    metadata={
                        "resolution": quote.resolution,
                        "cost_basis": quote.cost_basis,
                        "usage_estimated": quote.usage_estimated,
                        "cost_cap_breach_post_hoc": quote.cost_cap_breach_post_hoc,
                        **extra_settle_meta,
                        **(metadata or {}),
                    },
                    pricing_kind=reserve_entry.pricing_kind,
                    sell_price_card_version=reserve_entry.sell_price_card_version,
                    provisional=bool(reserve_entry.provisional),
                    external_reservation_id=reserve_entry.external_reservation_id,
                    external_sync_status=reserve_entry.external_sync_status,
                )
        except IntegrityError:
            existing_terminal = await self._repo.get_terminal_entry(reservation_id)
            if existing_terminal is not None:
                return existing_terminal, self._terminal_to_quote(existing_terminal)
            raise
        await self._report_safe(record)
        return record, quote

    async def release(
        self,
        *,
        reservation_id: UUID,
        outcome: str,
        reason_code: str | None = None,
        reconciliation_id: UUID | None = None,
        actual_units: Mapping[str, Any] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> PointsLedgerEntryRecord | None:
        reserve_entry = await self._repo.get_reserve_entry_for_update(reservation_id)
        if reserve_entry is None:
            return None
        existing_terminal = await self._repo.get_terminal_entry(reservation_id)
        if existing_terminal is not None:
            return existing_terminal

        effective_units = (
            dict(actual_units)
            if actual_units is not None
            else dict(reserve_entry.units or {})
        )
        effective_cost_cny = Decimal(str(reserve_entry.estimated_cost_cny))
        effective_cost_per_credit = Decimal(str(reserve_entry.cost_per_credit_cny))
        if actual_units is not None:
            effective_resolution = (
                reserve_entry.entry_metadata.get("resolution")
                if isinstance(reserve_entry.entry_metadata, dict)
                and isinstance(reserve_entry.entry_metadata.get("resolution"), str)
                else None
            )
            cost_quote = self._registry.quote(
                operation=reserve_entry.operation,  # type: ignore[arg-type]
                model=reserve_entry.model,
                units=effective_units,
                resolution=effective_resolution,
                version=reserve_entry.price_card_version,
                enforce_cost_cap=False,
            )
            effective_cost_cny = cost_quote.estimated_cost_cny
            effective_cost_per_credit = (
                (effective_cost_cny / Decimal(reserve_entry.credits)).quantize(
                    Decimal("0.000001")
                )
                if reserve_entry.credits > 0
                else Decimal("0.000000")
            )

        try:
            async with self._session.begin_nested():
                record = await self._repo.append_entry(
                    entry_id=uuid4(),
                    reservation_id=reservation_id,
                    idempotency_key=reserve_entry.idempotency_key,
                    entry_type="release",
                    scope_type=reserve_entry.scope_type,  # type: ignore[arg-type]
                    operation=reserve_entry.operation,  # type: ignore[arg-type]
                    provider=reserve_entry.provider,
                    model=reserve_entry.model,
                    price_card_version=reserve_entry.price_card_version,
                    pricing_mode=reserve_entry.pricing_mode,
                    live_charge_applied=False,
                    credits=reserve_entry.credits,
                    estimated_cost_cny=effective_cost_cny,
                    cost_per_credit_cny=effective_cost_per_credit,
                    units=effective_units,
                    outcome=outcome,
                    reason_code=reason_code,
                    billing_account_id=reserve_entry.billing_account_id,
                    project_id=reserve_entry.project_id,
                    job_id=reserve_entry.job_id,
                    step_key=reserve_entry.step_key,
                    attempt_id=reserve_entry.attempt_id,
                    reconciliation_id=reconciliation_id,
                    reporting_mode=self._reporter.reporting_mode,
                    metadata={
                        **(reserve_entry.entry_metadata or {}),
                        **(metadata or {}),
                    },
                    pricing_kind=reserve_entry.pricing_kind,
                    sell_price_card_version=reserve_entry.sell_price_card_version,
                    provisional=bool(reserve_entry.provisional),
                    external_reservation_id=reserve_entry.external_reservation_id,
                    external_sync_status=reserve_entry.external_sync_status,
                )
        except IntegrityError:
            existing_terminal = await self._repo.get_terminal_entry(reservation_id)
            if existing_terminal is not None:
                return existing_terminal
            raise
        await self._report_safe(record)
        return record

    async def reserve_sell(
        self,
        *,
        reservation_id: UUID,
        idempotency_key: str,
        scope_type: LedgerScopeType,
        operation: LedgerOperation,
        provider: str,
        model: str,
        units: Mapping[str, Any],
        resolution: str | None = None,
        project_id: UUID | None = None,
        job_id: UUID | None = None,
        step_key: str | None = None,
        attempt_id: UUID | None = None,
        project_credit_limit: int | None = None,
        project_credit_used: int = 0,
        lock_tenant: bool = True,
        metadata: dict[str, Any] | None = None,
        credential_source: str | None = None,
        aspect_ratio: str = "9:16",
    ) -> tuple[PointsLedgerEntryRecord, PricingQuote, SellQuote]:
        """Reserve using seller-facing sell price card while enforcing D-75 cost cap."""
        assert_live_charge_disabled_or_approved(
            live_charge_enabled=self._live_charge_enabled,
            live_adapter_registered=False,
        )
        # 1. Sell spec pricing (raises PRICE_SPEC_NOT_FOUND if unknown spec).
        sell_quote = self._quote_sell_for_operation(
            operation=operation,
            units=units,
            resolution=resolution,
            version=self._sell_price_card_version,
            aspect_ratio=aspect_ratio,
        )
        # 2. Internal cost estimation (no cost-per-cost-credit cap; enforce against SELL credits!).
        if operation == "aspect_reframe":
            # Local ffmpeg reframe/re-compose incurs zero external provider cost.
            cost_quote = PricingQuote(
                price_card_version=self._price_card_version or self._registry.default_version,
                pricing_mode="synthetic",
                cost_basis="deterministic_exempt",
                operation="video",
                model=model,
                resolution=resolution,
                units=dict(units),
                credits=0,
                estimated_cost_cny=Decimal("0.000000"),
                cost_per_credit_cny=Decimal("0.000000"),
            )
        else:
            cost_quote = self._registry.quote(
                operation=operation,
                model=model,
                units=units,
                resolution=resolution,
                version=self._price_card_version,
                enforce_cost_cap=False,
            )
        # 3. Enforce D-75 cost cap (fails closed, never raises seller price).
        # Included operations (text/image covered by project price) use a per-project
        # cumulative CNY cap serialized under the video_projects FOR UPDATE row lock;
        # non-included sell operations keep the per-credit variable cost cap.
        is_included = sell_quote.spec_key.endswith(":included")
        if is_included:
            if project_id is None:
                raise CostCapExceeded(
                    "Included sell operations require a project_id to enforce the "
                    "per-project D-75 cost cap."
                )
        else:
            self._sell_registry.assert_cost_within_cap(
                sell_credits=sell_quote.credits,
                estimated_cost_cny=cost_quote.estimated_cost_cny,
                version=sell_quote.version,
            )

        billing_account_id = await self._resolve_billing_account_id()
        if lock_tenant:
            await self._repo.lock_tenant_account(billing_account_id=billing_account_id)

        existing_reserve = await self._repo.get_by_idempotency(
            idempotency_key=idempotency_key,
            entry_type="reserve",
        )
        if existing_reserve is not None:
            return self._existing_reserve_sell_result(
                existing_reserve,
                reservation_id=reservation_id,
                sell_quote=sell_quote,
            )

        included_cap_cny: Decimal | None = None
        projected_included_cost: Decimal | None = None
        if is_included:
            assert project_id is not None
            if not await self._repo.lock_video_project(project_id):
                raise CostCapExceeded(
                    f"Project {project_id} was not found in tenant for included cost cap check."
                )
            existing_included = await self._repo.get_project_included_cost_cny(project_id)
            projected_included_cost = (
                existing_included + cost_quote.estimated_cost_cny
            ).quantize(Decimal("0.000001"))
            included_cap_cny = self._sell_registry.assert_included_cost_within_cap(
                projected_project_included_cost_cny=projected_included_cost,
                version=sell_quote.version,
            )

        # 4. Project-level credit cap (0 strictly blocks).
        if project_credit_limit == 0 and sell_quote.credits > 0:
            raise BudgetExceeded(
                "BUDGET_CREDITS_LIMIT",
                "Project credit limit is 0; paid calls are blocked.",
            )
        if (
            project_credit_limit is not None
            and sell_quote.credits > 0
            and project_credit_used + sell_quote.credits > project_credit_limit
        ):
            raise BudgetExceeded(
                "BUDGET_CREDITS_LIMIT",
                f"Project credits {project_credit_used + sell_quote.credits} exceed "
                f"limit {project_credit_limit}.",
            )

        # 5. Tenant balance check accounting for active reserves, freezes, waivers & MCP in-flight holds.
        if sell_quote.credits > 0:
            balance, in_flight_hold_after, _effective, _limit = (
                await self._repo.get_effective_balance_breakdown(
                    default_limit=settings.local_ledger_default_available_credits,
                    pending_project_id=project_id,
                    pending_reserve_credits=sell_quote.credits,
                )
            )
            effective_after = balance.available_credits - sell_quote.credits - in_flight_hold_after
            if effective_after < 0:
                raise InsufficientCreditsError(
                    f"Available credits {max(0, balance.available_credits - in_flight_hold_after)} "
                    f"are insufficient for required {sell_quote.credits} credits."
                )

        # B8 / AD-11: unified tenant quota check. lock_tenant=False only means the
        # caller already holds the tenant account row lock, NOT skip quota checks.
        if sell_quote.credits > 0:
            from app.application.tenant_quotas import TenantQuotaService

            await TenantQuotaService(
                self._session, tenant_id=self._repo.tenant_id
            ).enforce_credit_quotas(
                required_credits=sell_quote.credits,
                project_id=project_id,
                channel="studio",
            )
        elif is_included:
            from app.application.tenant_quotas import TenantQuotaService

            await TenantQuotaService(
                self._session, tenant_id=self._repo.tenant_id
            ).enforce_included_operation_quota(
                project_id=project_id,
                channel="studio",
            )

        cost_per_credit = (
            (cost_quote.estimated_cost_cny / Decimal(sell_quote.credits)).quantize(
                Decimal("0.000001")
            )
            if sell_quote.credits > 0
            else Decimal("0.000000")
        )
        entry_meta: dict[str, Any] = {
            "resolution": cost_quote.resolution,
            "cost_basis": cost_quote.cost_basis,
            "spec_key": sell_quote.spec_key,
            **(metadata or {}),
        }
        if is_included:
            entry_meta["estimated_cost_cny"] = str(cost_quote.estimated_cost_cny)
            if included_cap_cny is not None:
                entry_meta["included_cost_cap_cny"] = str(included_cap_cny)
            if projected_included_cost is not None:
                entry_meta["project_included_cost_after_cny"] = str(projected_included_cost)
        if credential_source:
            entry_meta["credential_source"] = credential_source

        try:
            async with self._session.begin_nested():
                record = await self._repo.append_entry(
                    entry_id=uuid4(),
                    reservation_id=reservation_id,
                    idempotency_key=idempotency_key,
                    entry_type="reserve",
                    scope_type=scope_type,
                    operation=operation,
                    provider=provider,
                    model=model,
                    price_card_version=cost_quote.price_card_version,
                    pricing_mode=cost_quote.pricing_mode,
                    live_charge_applied=False,
                    credits=sell_quote.credits,
                    estimated_cost_cny=cost_quote.estimated_cost_cny,
                    cost_per_credit_cny=cost_per_credit,
                    units=dict(units),
                    outcome="reserved",
                    billing_account_id=billing_account_id,
                    project_id=project_id,
                    job_id=job_id,
                    step_key=step_key,
                    attempt_id=attempt_id,
                    reporting_mode=self._reporter.reporting_mode,
                    metadata=entry_meta,
                    pricing_kind="sell",
                    sell_price_card_version=sell_quote.version,
                    provisional=sell_quote.provisional,
                    external_sync_status="local_only",
                )
        except IntegrityError:
            existing_reserve = await self._repo.get_by_idempotency(
                idempotency_key=idempotency_key,
                entry_type="reserve",
            )
            if existing_reserve is not None:
                return self._existing_reserve_sell_result(
                    existing_reserve,
                    reservation_id=reservation_id,
                    sell_quote=sell_quote,
                )
            raise
        await self._report_safe(record)
        wrapped_quote = PricingQuote(
            price_card_version=cost_quote.price_card_version,
            pricing_mode=cost_quote.pricing_mode,
            cost_basis=cost_quote.cost_basis,
            operation=cost_quote.operation,
            model=cost_quote.model,
            resolution=cost_quote.resolution,
            units=dict(units),
            credits=sell_quote.credits,
            estimated_cost_cny=cost_quote.estimated_cost_cny,
            cost_per_credit_cny=cost_per_credit,
            currency="CNY",
            cost_cap_breach_post_hoc=False,
            usage_estimated=False,
        )
        return record, wrapped_quote, sell_quote

    async def waive_single_reservation(
        self,
        reservation_id: UUID,
        *,
        reason_code: str,
        metadata: dict[str, Any] | None = None,
    ) -> CreditWaiverEntryRecord | None:
        """Append a seller-side waiver for a settled reservation (keeps cost record intact)."""
        await self._repo.lock_tenant_account()
        settled = await self._session.scalar(
            select(PointsLedgerEntryRecord).where(
                PointsLedgerEntryRecord.tenant_id == self._repo.tenant_id,
                PointsLedgerEntryRecord.reservation_id == reservation_id,
                PointsLedgerEntryRecord.entry_type == "settle",
            )
        )
        if settled is None or settled.credits <= 0:
            return None
        existing_latest = await self._repo.get_waiver_by_reservation(reservation_id)
        if existing_latest is not None and existing_latest.waiver_status in {
            "waived",
            "frozen_daily_cap",
        }:
            return existing_latest
        sv_id: UUID | None = None
        if settled.attempt_id is not None:
            sv_id = await self._session.scalar(
                select(VideoProjectSubmitAttemptRecord.shot_version_id).where(
                    VideoProjectSubmitAttemptRecord.id == settled.attempt_id
                )
            )
        merged_meta: dict[str, Any] = {
            "assembled_sha256": None,
            "shot_version_id": str(sv_id) if sv_id is not None else None,
            **(metadata or {}),
        }
        return await self._repo.append_waiver_entry(
            waiver_id=uuid4(),
            original_reservation_id=reservation_id,
            credits=int(settled.credits),
            price_card_version=settled.sell_price_card_version or settled.price_card_version,
            waiver_status="waived",
            waiver_reason_code=reason_code,
            billing_account_id=settled.billing_account_id,
            project_id=settled.project_id,
            metadata=merged_meta,
        )

    async def waive_unqualified_project_charges(
        self,
        project_id: UUID,
        *,
        reason_code: str = "WAIVER_TECH_REVIEW_FAILED",
        assembled_sha256: str | None = None,
        now: datetime | None = None,
    ) -> ProjectWaiverResult:
        """Waive settled project charges on tech review failure with per-round daily cap.

        - NEVER waives unreconciled (outcome-unknown) reservations.
        - Enforces REM_CREDITS_DAILY_WAIVER_PROJECT_LIMIT as max technical-review waiver
          rounds per tenant per UTC day (same project's repeated rounds consume quota!).
        - Over-cap rounds are recorded as 'frozen_daily_cap' (not waived, not net settled)
          for manual operator resolution.
        - Records assembled_sha256 and shot_version_id in metadata so delivery gates
          block only the waived artifact/shots instead of locking reworked paid outputs.
        """
        from app.adapters.db.video_project_repository import VideoProjectRepository
        from app.domain.video.scenes import StepKey

        current = now or datetime.now(UTC)
        # Lock tenant row so concurrent waiver triggers cannot exceed the daily cap.
        await self._repo.lock_tenant_account()
        entries = await self._repo.list_project_entries(project_id)
        if not entries:
            return ProjectWaiverResult(0, 0, 0, 0, 0)

        # Resolve assembled artifact sha256 when caller did not pass it explicitly.
        eff_sha256 = assembled_sha256
        if eff_sha256 is None:
            proj = await VideoProjectRepository(
                self._session, tenant_id=self._repo.tenant_id
            ).get(project_id)
            if proj is not None:
                for step in reversed(proj.steps):
                    if step.key is StepKey.ASSEMBLE_FINAL and isinstance(step.output, dict):
                        data = step.output.get("data")
                        if isinstance(data, dict) and isinstance(data.get("sha256"), str):
                            eff_sha256 = data["sha256"]
                            break

        existing_waivers = await self._repo.list_waivers_for_project(project_id)
        latest_by_res = _latest_waivers_map(existing_waivers)

        # Map submit attempt_id -> (status, shot_version_id).
        attempt_ids = [e.attempt_id for e in entries if e.attempt_id is not None]
        unreconciled_attempts: set[UUID] = set()
        attempt_sv_map: dict[UUID, UUID | None] = {}
        if attempt_ids:
            rows = (
                await self._session.execute(
                    select(
                        VideoProjectSubmitAttemptRecord.id,
                        VideoProjectSubmitAttemptRecord.status,
                        VideoProjectSubmitAttemptRecord.shot_version_id,
                    ).where(VideoProjectSubmitAttemptRecord.id.in_(attempt_ids))
                )
            ).all()
            for aid, astatus, sv_id in rows:
                attempt_sv_map[aid] = sv_id
                if astatus == "unreconciled":
                    unreconciled_attempts.add(aid)

        terminal_ids = {
            e.reservation_id for e in entries if e.entry_type in {"settle", "release"}
        }
        skipped_unreconciled = sum(
            1
            for e in entries
            if e.entry_type == "reserve"
            and e.reservation_id not in terminal_ids
            and (
                e.external_sync_status == "unknown"
                or (e.attempt_id is not None and e.attempt_id in unreconciled_attempts)
            )
        )

        # A settled reservation is eligible if never waived, or previously reinstated.
        settled_to_waive = [
            e
            for e in entries
            if e.entry_type == "settle"
            and e.credits > 0
            and e.external_sync_status != "unknown"
            and (
                (lat := latest_by_res.get(e.reservation_id)) is None
                or lat.waiver_status == "reinstated"
            )
        ]
        if not settled_to_waive:
            return ProjectWaiverResult(0, 0, skipped_unreconciled, 0, 0)

        daily_limit = settings.credits_daily_waiver_project_limit
        used_rounds_today = await self._repo.count_waiver_rounds_on_utc_day(current)
        over_cap = (daily_limit <= 0) or (used_rounds_today >= daily_limit)
        waiver_round_id = str(uuid4())

        waived_count = 0
        frozen_count = 0
        waived_credits = 0
        frozen_credits = 0
        status_val: Literal["waived", "frozen_daily_cap"] = (
            "frozen_daily_cap" if over_cap else "waived"
        )
        eff_reason = "WAIVER_DAILY_LIMIT_EXCEEDED" if over_cap else reason_code
        for e in settled_to_waive:
            sv_id = attempt_sv_map.get(e.attempt_id) if e.attempt_id is not None else None
            await self._repo.append_waiver_entry(
                waiver_id=uuid4(),
                original_reservation_id=e.reservation_id,
                credits=int(e.credits),
                price_card_version=e.sell_price_card_version or e.price_card_version,
                waiver_status=status_val,
                waiver_reason_code=eff_reason,
                billing_account_id=e.billing_account_id,
                project_id=project_id,
                metadata={
                    "trigger_reason": reason_code,
                    "waiver_round_id": waiver_round_id,
                    "daily_limit": daily_limit,
                    "used_today": used_rounds_today,
                    "waiver_status": status_val,
                    "assembled_sha256": eff_sha256,
                    "shot_version_id": str(sv_id) if sv_id is not None else None,
                },
                created_at=current,
            )
            if over_cap:
                frozen_count += 1
                frozen_credits += int(e.credits)
            else:
                waived_count += 1
                waived_credits += int(e.credits)
        return ProjectWaiverResult(
            waived_count=waived_count,
            frozen_daily_cap_count=frozen_count,
            skipped_unreconciled_count=skipped_unreconciled,
            waived_credits=waived_credits,
            frozen_credits=frozen_credits,
        )

    async def reinstate_waived_shots_for_assembly(
        self,
        project_id: UUID,
        shot_version_ids: Sequence[UUID],
        *,
        require_non_waived_change: bool = True,
        now: datetime | None = None,
    ) -> list[CreditWaiverEntryRecord]:
        """Reinstate waived/frozen charges for reused shot versions before assembly.

        - If ALL shot_version_ids are currently waived/frozen and require_non_waived_change
          is True, returns [] without reinstating (so unchanged failed outputs cannot
          silently self-clear by calling assemble again).
        - Holds tenant lock during balance check + append-only 'reinstated' inserts.
        - Raises InsufficientCreditsError if available balance cannot cover waived shots.
        """
        if not shot_version_ids:
            return []
        current = now or datetime.now(UTC)
        await self._repo.lock_tenant_account()
        waivers = await self._repo.list_waivers_for_project(project_id)
        if not waivers:
            return []
        latest_by_res = _latest_waivers_map(waivers)
        target_sv_strs = {str(sv) for sv in shot_version_ids}

        waived_sv_strs: set[str] = set()
        to_reinstate: list[CreditWaiverEntryRecord] = []
        for w in latest_by_res.values():
            if not _is_blocking_waiver_row(w):
                continue
            raw_sv = (w.entry_metadata or {}).get("shot_version_id")
            if isinstance(raw_sv, str) and raw_sv in target_sv_strs:
                waived_sv_strs.add(raw_sv)
                to_reinstate.append(w)

        if not to_reinstate:
            return []
        # Require at least one newly paid / non-waived shot version for automatic rework reinstatement.
        if require_non_waived_change and target_sv_strs <= waived_sv_strs:
            return []

        # Credits that were already refunded as 'waived' must be re-validated against balance.
        # 'frozen_daily_cap' credits are still held in reconciling_credits (not in available_credits).
        needed_credits = sum(
            int(w.credits) for w in to_reinstate if w.waiver_status == "waived"
        )
        if needed_credits > 0:
            balance, in_flight_hold_after, _effective, _limit = (
                await self._repo.get_effective_balance_breakdown(
                    default_limit=settings.local_ledger_default_available_credits,
                    pending_project_id=project_id,
                    pending_reserve_credits=needed_credits,
                )
            )
            if balance.available_credits - needed_credits - in_flight_hold_after < 0:
                raise InsufficientCreditsError(
                    f"Available credits {max(0, balance.available_credits - in_flight_hold_after)} "
                    f"are insufficient to reinstate {needed_credits} credits for reused shots."
                )

        appended: list[CreditWaiverEntryRecord] = []
        for w in to_reinstate:
            meta = dict(w.entry_metadata or {})
            meta["reinstated_from_waiver_id"] = str(w.id)
            meta["reinstated_from_status"] = w.waiver_status
            rec = await self._repo.append_waiver_entry(
                waiver_id=uuid4(),
                original_reservation_id=w.original_reservation_id,
                credits=int(w.credits),
                price_card_version=w.price_card_version,
                waiver_status="reinstated",
                waiver_reason_code="WAIVER_REINSTATED_ON_REUSE",
                billing_account_id=w.billing_account_id,
                project_id=project_id,
                metadata=meta,
                created_at=current,
            )
            appended.append(rec)
        return appended

    async def resolve_frozen_waiver(
        self,
        waiver_id: UUID,
        *,
        decision: Literal["waive", "charge"],
        operator: str,
        note: str,
        now: datetime | None = None,
    ) -> FrozenWaiverResolutionResult:
        """Manually resolve one 'frozen_daily_cap' waiver row via append-only audit entry."""
        clean_op = operator.strip()
        clean_note = note.strip()
        if not clean_op:
            raise ValueError("operator is required")
        if not clean_note:
            raise ValueError("note is required")
        if decision not in ("waive", "charge"):
            raise ValueError(f"Unsupported decision: {decision!r}")

        current = now or datetime.now(UTC)
        await self._repo.lock_tenant_account()
        target = await self._repo.get_waiver_by_id(waiver_id)
        if target is None:
            raise FrozenWaiverNotFoundError(f"Waiver entry {waiver_id} not found.")
        if target.waiver_status != "frozen_daily_cap":
            raise FrozenWaiverStateError(
                f"Waiver entry {waiver_id} has status '{target.waiver_status}', not 'frozen_daily_cap'."
            )

        target_status: Literal["waived", "reinstated"] = (
            "waived" if decision == "waive" else "reinstated"
        )
        target_reason = (
            "WAIVER_MANUAL_APPROVED" if decision == "waive" else "WAIVER_MANUAL_CHARGED"
        )
        latest = await self._repo.get_waiver_by_reservation(target.original_reservation_id)
        assert latest is not None
        if (
            latest.waiver_status == target_status
            and (latest.entry_metadata or {}).get("resolved_from_waiver_id") == str(waiver_id)
        ):
            return FrozenWaiverResolutionResult(
                waiver=latest,
                replayed=True,
                decision=decision,
            )
        if latest.waiver_status != "frozen_daily_cap":
            raise FrozenWaiverConflictError(
                f"Reservation {target.original_reservation_id} was already resolved as "
                f"'{latest.waiver_status}' ({latest.waiver_reason_code})."
            )

        meta = dict(target.entry_metadata or {})
        meta.update(
            {
                "resolved_from_waiver_id": str(waiver_id),
                "operator": clean_op,
                "note": clean_note,
                "resolution": decision,
            }
        )
        new_row = await self._repo.append_waiver_entry(
            waiver_id=uuid4(),
            original_reservation_id=target.original_reservation_id,
            credits=int(target.credits),
            price_card_version=target.price_card_version,
            waiver_status=target_status,
            waiver_reason_code=target_reason,
            billing_account_id=target.billing_account_id,
            project_id=target.project_id,
            metadata=meta,
            created_at=current,
        )
        return FrozenWaiverResolutionResult(
            waiver=new_row,
            replayed=False,
            decision=decision,
        )

    async def waive_on_appeal_upheld(
        self,
        project_id: UUID,
        *,
        reservation_id: UUID | None = None,
        operator: str,
        note: str,
        appeal_id: str | None = None,
        assembled_sha256: str | None = None,
        now: datetime | None = None,
    ) -> list[CreditWaiverEntryRecord]:
        """Append operational appeal-upheld waivers (exempt from daily tech-review caps).

        - Acquires tenant account row lock first via ``self._repo.lock_tenant_account()``.
        - Appends one `'waived'` row per eligible settled reservation (`WAIVER_APPEAL_UPHELD`).
        - Idempotent per reservation: returns the existing row when already `'waived'`.
        - Records `assembled_sha256` & `shot_version_id` in metadata matching B4.
        - Does NOT count toward UTC daily `WAIVER_TECH_REVIEW_FAILED` round cap.
        """
        from app.adapters.db.video_project_repository import VideoProjectRepository
        from app.domain.video.scenes import StepKey

        clean_op = operator.strip()
        clean_note = note.strip()
        if not clean_op:
            raise ValueError("operator is required")
        if not clean_note:
            raise ValueError("note is required")

        current = now or datetime.now(UTC)
        await self._repo.lock_tenant_account()
        entries = await self._repo.list_project_entries(project_id)
        if reservation_id is not None:
            entries = [e for e in entries if e.reservation_id == reservation_id]
        if not entries:
            return []

        eff_sha256 = assembled_sha256
        if eff_sha256 is None:
            proj = await VideoProjectRepository(
                self._session, tenant_id=self._repo.tenant_id
            ).get(project_id)
            if proj is not None:
                for step in reversed(proj.steps):
                    if step.key is StepKey.ASSEMBLE_FINAL and isinstance(step.output, dict):
                        data = step.output.get("data")
                        if isinstance(data, dict) and isinstance(data.get("sha256"), str):
                            eff_sha256 = data["sha256"]
                            break

        existing_waivers = await self._repo.list_waivers_for_project(project_id)
        latest_by_res = _latest_waivers_map(existing_waivers)

        attempt_ids = [e.attempt_id for e in entries if e.attempt_id is not None]
        attempt_sv_map: dict[UUID, UUID | None] = {}
        if attempt_ids:
            rows = (
                await self._session.execute(
                    select(
                        VideoProjectSubmitAttemptRecord.id,
                        VideoProjectSubmitAttemptRecord.shot_version_id,
                    ).where(VideoProjectSubmitAttemptRecord.id.in_(attempt_ids))
                )
            ).all()
            for aid, sv_id in rows:
                attempt_sv_map[aid] = sv_id

        settled_entries = [
            e
            for e in entries
            if e.entry_type == "settle"
            and e.credits > 0
            and e.external_sync_status != "unknown"
        ]
        results: list[CreditWaiverEntryRecord] = []
        for e in settled_entries:
            lat = latest_by_res.get(e.reservation_id)
            if lat is not None and lat.waiver_status == "waived":
                results.append(lat)
                continue
            sv_id = attempt_sv_map.get(e.attempt_id) if e.attempt_id is not None else None
            meta: dict[str, Any] = {
                "trigger_reason": "WAIVER_APPEAL_UPHELD",
                "operator": clean_op,
                "note": clean_note,
                "assembled_sha256": eff_sha256,
                "shot_version_id": str(sv_id) if sv_id is not None else None,
            }
            if appeal_id:
                meta["appeal_id"] = appeal_id
            if lat is not None and lat.waiver_status == "frozen_daily_cap":
                meta["resolved_from_waiver_id"] = str(lat.id)
            row = await self._repo.append_waiver_entry(
                waiver_id=uuid4(),
                original_reservation_id=e.reservation_id,
                credits=int(e.credits),
                price_card_version=e.sell_price_card_version or e.price_card_version,
                waiver_status="waived",
                waiver_reason_code="WAIVER_APPEAL_UPHELD",
                billing_account_id=e.billing_account_id,
                project_id=project_id,
                metadata=meta,
                created_at=current,
            )
            latest_by_res[e.reservation_id] = row
            results.append(row)
        return results

    async def _is_single_project_waiver_blocked(
        self,
        project_id: UUID,
        *,
        candidate_file_path: Path | None = None,
    ) -> bool:
        """Check direct waivers, shot versions, legacy waivers, and tenant-wide SHA-256 fallback.

        F-ACC-008: fail closed when output.data.sha256 is missing on a project with
        active waivers/freezes by hashing the target artifact file on disk (rejecting
        if the file cannot be located or hashed).
        """
        from app.adapters.db.video_project_repository import VideoProjectRepository
        from app.adapters.db.video_shot_repository import VideoShotRepository
        from app.domain.video.scenes import StepKey

        waivers = await self._repo.list_waivers_for_project(project_id)
        blocked_shas: set[str] = set()
        active_blocked_sv_ids: set[UUID] = set()
        legacy_unscoped_active: list[Any] = []
        if waivers:
            blocked_shas, active_blocked_sv_ids, legacy_unscoped_active = (
                _compute_waiver_block_sets(waivers)
            )

        project = await VideoProjectRepository(
            self._session, tenant_id=self._repo.tenant_id
        ).get(project_id)
        current_sha256: str | None = None
        current_storage_path: str | None = None
        assembled_sv_ids: set[UUID] | None = None
        assemble_finished_at: datetime | None = None
        if project is not None:
            for step in reversed(project.steps):
                if step.key is StepKey.ASSEMBLE_FINAL and isinstance(step.output, dict):
                    data = step.output.get("data")
                    if isinstance(data, dict):
                        if _is_sha256_hex(data.get("sha256")):
                            current_sha256 = str(data["sha256"])
                        if isinstance(data.get("storage_path"), str) and data["storage_path"].strip():
                            current_storage_path = data["storage_path"].strip()
                        raw_sv_list = data.get("shot_version_ids")
                        if isinstance(raw_sv_list, list):
                            parsed: set[UUID] = set()
                            for item in raw_sv_list:
                                if isinstance(item, str):
                                    try:
                                        parsed.add(UUID(item))
                                    except ValueError:
                                        pass
                            assembled_sv_ids = parsed
                    assemble_finished_at = step.finished_at or project.updated_at
                    break

        tenant_blocked_shas: set[str] | None = None
        # F-ACC-008 fail-closed live-hash fallback when output.data.sha256 is missing.
        if current_sha256 is None:
            tenant_blocked_shas = await self._collect_tenant_blocked_sha256s()
            has_any_waiver_risk = bool(blocked_shas or tenant_blocked_shas)
            if has_any_waiver_risk:
                target_path = candidate_file_path
                if target_path is None and current_storage_path is not None:
                    from app.adapters.storage.tenant_paths import (
                        resolve_within_subdir,
                        validate_project_storage_path,
                    )
                    from app.settings import settings

                    safe_rel = validate_project_storage_path(
                        current_storage_path,
                        tenant_id=self._repo.tenant_id,
                        project_id=project_id,
                    )
                    if safe_rel is not None:
                        output_root = Path(settings.video_project_output_dir).resolve()
                        expected_subdir = (
                            f"tenants/{self._repo.tenant_id}/{project_id}"
                            if safe_rel.startswith("tenants/")
                            else f"{project_id}"
                        )
                        local = (output_root / safe_rel).resolve()
                        target_path = resolve_within_subdir(output_root, expected_subdir, local)
                if target_path is not None:
                    try:
                        current_sha256 = _compute_file_sha256(target_path)
                    except OSError:
                        if blocked_shas:
                            return True
                elif blocked_shas:
                    # Active project waiver/freeze exists and output sha256 + file cannot be verified.
                    return True

        # 1. Exact artifact sha256 matches a waived/frozen failed assembly (own or tenant-wide fallback).
        if current_sha256 is not None:
            if current_sha256 in blocked_shas:
                return True
            if tenant_blocked_shas is None:
                tenant_blocked_shas = await self._collect_tenant_blocked_sha256s()
            if current_sha256 in tenant_blocked_shas:
                return True

        # 2. Any shot version used in the current assembly is still waived/frozen.
        if active_blocked_sv_ids:
            if assembled_sv_ids is not None:
                used_sv_ids = assembled_sv_ids
            else:
                shots = await VideoShotRepository(
                    self._session, tenant_id=self._repo.tenant_id
                ).list_shots(project_id)
                used_sv_ids = {s.current_version_id for s in shots if s.current_version_id is not None}
            if used_sv_ids & active_blocked_sv_ids:
                return True

        # 3. Fallback for legacy unscoped waivers (no sha256 and no shot_version_id recorded).
        if legacy_unscoped_active:
            if current_sha256 is None:
                return True
            latest_legacy_at = max(w.created_at for w in legacy_unscoped_active)
            if assemble_finished_at is None or assemble_finished_at <= latest_legacy_at:
                return True

        return False

    async def is_project_artifact_blocked(
        self,
        project_id: UUID,
        *,
        file_path: Path | None = None,
    ) -> bool:
        """Single authoritative predicate for whether a project's CURRENT artifact is blocked.

        Traces:
        1. Direct waivers/freezes on `project_id` + W2-FIX tenant-wide SHA-256 fallback.
        2. Derived aspect-ratio lineage via `parent_project_id` (depth <= 16, cycle-safe).
        3. Shared-artifact owners via `batch_shared_artifacts.owner_project_id` (depth <= 16).
        """
        from app.adapters.db.batch_quota_models import BatchSharedArtifactRecord
        from app.adapters.db.video_project_models import VideoProjectRecord
        from app.adapters.db.video_shot_models import VideoProjectShotVersionRecord

        visited: set[UUID] = set()
        queue: list[tuple[UUID, int]] = [(project_id, 0)]
        while queue:
            cur_pid, depth = queue.pop(0)
            if cur_pid in visited or depth > _MAX_ASSET_LINEAGE_DEPTH:
                continue
            visited.add(cur_pid)
            if await self._is_single_project_waiver_blocked(
                cur_pid,
                candidate_file_path=file_path if cur_pid == project_id else None,
            ):
                return True
            if depth >= _MAX_ASSET_LINEAGE_DEPTH:
                continue

            parent_pid = await self._session.scalar(
                select(VideoProjectRecord.parent_project_id).where(
                    VideoProjectRecord.id == cur_pid,
                    VideoProjectRecord.tenant_id == self._repo.tenant_id,
                )
            )
            if parent_pid is not None and parent_pid not in visited:
                queue.append((parent_pid, depth + 1))

            # Check shared-artifact owners referenced by this project's shot versions.
            owner_rows = (
                await self._session.scalars(
                    select(BatchSharedArtifactRecord.owner_project_id)
                    .join(
                        VideoProjectShotVersionRecord,
                        VideoProjectShotVersionRecord.shared_artifact_id
                        == BatchSharedArtifactRecord.id,
                    )
                    .where(
                        VideoProjectShotVersionRecord.project_id == cur_pid,
                        BatchSharedArtifactRecord.tenant_id == self._repo.tenant_id,
                    )
                )
            ).all()
            for owner_pid in owner_rows:
                if owner_pid not in visited:
                    queue.append((owner_pid, depth + 1))

            # Also check shared artifacts where cur_pid is recorded in consumer_project_ids.
            consumer_owner_rows = (
                await self._session.scalars(
                    select(BatchSharedArtifactRecord.owner_project_id).where(
                        BatchSharedArtifactRecord.tenant_id == self._repo.tenant_id,
                        BatchSharedArtifactRecord.consumer_project_ids.contains([str(cur_pid)]),
                    )
                )
            ).all()
            for owner_pid in consumer_owner_rows:
                if owner_pid not in visited:
                    queue.append((owner_pid, depth + 1))

        return False

    async def assert_project_artifact_deliverable(
        self,
        project_id: UUID,
        *,
        file_path: Path | None = None,
    ) -> None:
        """SINGLE AUTHORITATIVE ARTIFACT DELIVERY GATE (B4 rework / AD-6).

        All seller/desktop/MCP artifact delivery endpoints MUST call this single
        function (or ``is_project_artifact_blocked``) before returning artifact bytes,
        issuing delivery envelopes, or building `.sagepack` bundles.
        """
        if await self.is_project_artifact_blocked(project_id, file_path=file_path):
            raise ArtifactWaivedNotDeliverableError(
                "This artifact failed technical review and was waived or frozen; "
                "delivery and download are blocked."
            )

    async def _collect_tenant_blocked_sha256s(self) -> set[str]:
        """Collect all SHA-256 digests currently blocked by waivers/freezes across the tenant."""
        waivers = await self._repo.list_all_waivers_for_tenant()
        if not waivers:
            return set()
        blocked_shas, active_blocked_sv_ids, _ = _compute_waiver_block_sets(waivers)
        result = set(blocked_shas)
        if active_blocked_sv_ids:
            from app.adapters.db.video_project_models import VideoProjectRecord
            from app.adapters.db.video_shot_models import VideoProjectShotVersionRecord

            sv_rows = (
                await self._session.execute(
                    select(
                        VideoProjectShotVersionRecord.clip_sha256,
                        VideoProjectShotVersionRecord.tts_sha256,
                    )
                    .join(
                        VideoProjectRecord,
                        VideoProjectRecord.id == VideoProjectShotVersionRecord.project_id,
                    )
                    .where(
                        VideoProjectRecord.tenant_id == self._repo.tenant_id,
                        VideoProjectShotVersionRecord.id.in_(active_blocked_sv_ids),
                    )
                )
            ).all()
            for clip_sha, tts_sha in sv_rows:
                if _is_sha256_hex(clip_sha):
                    result.add(clip_sha)
                if _is_sha256_hex(tts_sha):
                    result.add(tts_sha)
        return result

    async def assert_sha256_not_tenant_waiver_blocked(self, *sha256s: str | None) -> None:
        """Layer 2 fallback: block any byte digest matching a tenant blocking waiver artifact/shot."""
        candidates = {s for s in sha256s if _is_sha256_hex(s)}
        if not candidates:
            return
        blocked = await self._collect_tenant_blocked_sha256s()
        if candidates & blocked:
            raise ArtifactWaivedNotDeliverableError(
                "These media bytes match a waived or frozen artifact in this tenant; "
                "delivery and download are blocked."
            )

    async def assert_file_not_tenant_waiver_blocked(self, file_path: Path) -> None:
        """Layer 2 fallback for file routes lacking stored SHA-256; fails closed on read error."""
        blocked = await self._collect_tenant_blocked_sha256s()
        if not blocked:
            return
        try:
            digest = _compute_file_sha256(file_path)
        except OSError as exc:
            raise ArtifactWaivedNotDeliverableError(
                "Unable to verify media bytes against active waivers or freezes; "
                "delivery and download are blocked."
            ) from exc
        if digest in blocked:
            raise ArtifactWaivedNotDeliverableError(
                "These media bytes match a waived or frozen artifact in this tenant; "
                "delivery and download are blocked."
            )

    async def assert_shot_version_media_deliverable(
        self,
        project_id: UUID,
        *,
        shot_version_id: UUID,
        file_path: Path,
        stored_sha256: str | None = None,
    ) -> None:
        """Single authoritative waiver gate for shot/version media downloads (F-ACC-009 / F-ACC-008)."""
        waivers = await self._repo.list_waivers_for_project(project_id)
        blocked_shas: set[str] = set()
        active_blocked_sv_ids: set[UUID] = set()
        legacy_unscoped_active: list[Any] = []
        if waivers:
            blocked_shas, active_blocked_sv_ids, legacy_unscoped_active = (
                _compute_waiver_block_sets(waivers)
            )
        if shot_version_id in active_blocked_sv_ids or legacy_unscoped_active:
            raise ArtifactWaivedNotDeliverableError(
                "This shot version was waived or frozen; media preview and download are blocked."
            )
        effective_sha = stored_sha256 if _is_sha256_hex(stored_sha256) else None
        tenant_blocked = await self._collect_tenant_blocked_sha256s()
        if blocked_shas or tenant_blocked:
            if effective_sha is None:
                try:
                    effective_sha = _compute_file_sha256(file_path)
                except OSError as exc:
                    raise ArtifactWaivedNotDeliverableError(
                        "Unable to verify shot media against active waivers; access blocked."
                    ) from exc
            if effective_sha in blocked_shas or effective_sha in tenant_blocked:
                raise ArtifactWaivedNotDeliverableError(
                    "These shot media bytes match a waived or frozen artifact; access blocked."
                )

    async def _assert_project_media_sha_deliverable(
        self,
        project_id: UUID,
        *,
        asset_sha256: str | None,
    ) -> None:
        waivers = await self._repo.list_waivers_for_project(project_id)
        if not waivers:
            return
        blocked_shas, active_blocked_sv_ids, legacy_unscoped_active = (
            _compute_waiver_block_sets(waivers)
        )
        if asset_sha256 and asset_sha256 in blocked_shas:
            raise ArtifactWaivedNotDeliverableError(
                "This media asset matches a waived or frozen artifact; download is blocked."
            )
        if asset_sha256 and active_blocked_sv_ids:
            from app.adapters.db.video_shot_models import VideoProjectShotVersionRecord

            sv_rows = (
                await self._session.execute(
                    select(
                        VideoProjectShotVersionRecord.clip_sha256,
                        VideoProjectShotVersionRecord.tts_sha256,
                    ).where(
                        VideoProjectShotVersionRecord.project_id == project_id,
                        VideoProjectShotVersionRecord.id.in_(active_blocked_sv_ids),
                    )
                )
            ).all()
            for clip_sha, tts_sha in sv_rows:
                if asset_sha256 in {clip_sha, tts_sha}:
                    raise ArtifactWaivedNotDeliverableError(
                        "This media asset belongs to a waived or frozen shot version; download is blocked."
                    )
        if legacy_unscoped_active:
            raise ArtifactWaivedNotDeliverableError(
                "This project has an active unscoped waiver; media asset download is blocked."
            )

    async def _collect_media_asset_lineage(
        self,
        start_asset_id: UUID,
        *,
        visited: set[UUID] | None = None,
    ) -> list[Any]:
        """Trace media_assets.source_asset_id (and content_duplicate_of_id) ancestors with cycle/depth guards."""
        from app.adapters.db.media_asset_repository import MediaAssetRepository

        repo = MediaAssetRepository(self._session, tenant_id=self._repo.tenant_id)
        seen = visited if visited is not None else set()
        ancestors: list[Any] = []
        queue: list[tuple[UUID, int]] = [(start_asset_id, 0)]
        while queue:
            cur_id, depth = queue.pop(0)
            if cur_id in seen or depth > _MAX_ASSET_LINEAGE_DEPTH:
                continue
            seen.add(cur_id)
            rec = await repo.get(cur_id)
            if rec is None:
                continue
            ancestors.append(rec)
            if depth >= _MAX_ASSET_LINEAGE_DEPTH:
                continue
            for next_id in (rec.source_asset_id, rec.content_duplicate_of_id):
                if next_id is not None and next_id not in seen:
                    queue.append((next_id, depth + 1))
        return ancestors

    async def assert_media_asset_deliverable(
        self,
        project_id: UUID,
        *,
        asset_sha256: str | None,
        asset_id: UUID | None = None,
        extra_sha256s: Sequence[str | None] = (),
        file_path: Path | None = None,
    ) -> None:
        """Block library media assets via Layer 1 (origin project & source_asset_id lineage) + Layer 2 (tenant SHA-256)."""
        effective_sha = asset_sha256 if _is_sha256_hex(asset_sha256) else None
        if effective_sha is None and file_path is not None:
            has_risk = bool(
                await self._repo.list_waivers_for_project(project_id)
                or await self._collect_tenant_blocked_sha256s()
            )
            if has_risk:
                try:
                    effective_sha = _compute_file_sha256(file_path)
                except OSError as exc:
                    raise ArtifactWaivedNotDeliverableError(
                        "Unable to verify media asset bytes against active waivers; download blocked."
                    ) from exc
        # Layer 1a: direct owning project.
        await self._assert_project_media_sha_deliverable(
            project_id,
            asset_sha256=effective_sha,
        )
        candidate_shas: list[str | None] = [effective_sha, *extra_sha256s]
        # Layer 1b: trace source_asset_id / content_duplicate_of_id lineage to root assets.
        if asset_id is not None:
            ancestors = await self._collect_media_asset_lineage(asset_id)
            for anc in ancestors:
                if anc.sha256:
                    candidate_shas.append(anc.sha256)
                await self._assert_project_media_sha_deliverable(
                    anc.source_project_id,
                    asset_sha256=anc.sha256,
                )
                if effective_sha and effective_sha != anc.sha256:
                    await self._assert_project_media_sha_deliverable(
                        anc.source_project_id,
                        asset_sha256=effective_sha,
                    )
        # Layer 2: tenant-wide SHA-256 fallback across all blocking waivers.
        await self.assert_sha256_not_tenant_waiver_blocked(*candidate_shas)

    async def is_media_asset_waiver_blocked(
        self,
        project_id: UUID | None,
        *,
        asset_sha256: str | None,
        asset_id: UUID | None = None,
        asset_kind: str | None = None,
        extra_sha256s: Sequence[str | None] = (),
    ) -> bool:
        """Single source of truth for media-asset waiver/freeze projection (F-ACC-013)."""
        try:
            if project_id is not None and (
                asset_kind in {"final_video", "video_clip", "voiceover_audio"}
                or asset_id is not None
            ):
                await self.assert_media_asset_deliverable(
                    project_id,
                    asset_sha256=asset_sha256,
                    asset_id=asset_id,
                    extra_sha256s=extra_sha256s,
                )
            else:
                await self.assert_sha256_not_tenant_waiver_blocked(asset_sha256, *extra_sha256s)
        except ArtifactWaivedNotDeliverableError:
            return True
        return False

    async def batch_media_asset_waiver_blocked(
        self,
        records: Sequence[Any],
    ) -> set[UUID]:
        """Return set of media_asset IDs blocked by waiver/freeze (same rules as 409 gate)."""
        if not records:
            return set()
        if not await self._repo.list_all_waivers_for_tenant():
            return set()
        blocked: set[UUID] = set()
        for rec in records:
            if await self.is_media_asset_waiver_blocked(
                rec.source_project_id,
                asset_sha256=rec.sha256,
                asset_id=rec.id,
                asset_kind=rec.asset_kind,
            ):
                blocked.add(rec.id)
        return blocked

    async def assert_project_asset_deliverable(
        self,
        project_id: UUID,
        *,
        asset_sha256: str | None,
        file_path: Path | None = None,
    ) -> None:
        """Block project asset files via Layer 1 (project + reused brief/sha lineage) + Layer 2 (tenant SHA-256)."""
        from app.adapters.db.media_asset_models import MediaAssetRecord
        from app.adapters.db.video_project_repository import VideoProjectRepository

        effective_sha = asset_sha256 if _is_sha256_hex(asset_sha256) else None
        if effective_sha is None and file_path is not None:
            has_risk = bool(
                await self._repo.list_waivers_for_project(project_id)
                or await self._collect_tenant_blocked_sha256s()
            )
            if has_risk:
                try:
                    effective_sha = _compute_file_sha256(file_path)
                except OSError as exc:
                    raise ArtifactWaivedNotDeliverableError(
                        "Unable to verify project asset bytes against active waivers; download blocked."
                    ) from exc

        # Layer 1a: owning project itself.
        await self._assert_project_media_sha_deliverable(
            project_id,
            asset_sha256=effective_sha,
        )
        candidate_shas: list[str | None] = [effective_sha]
        asset_sha256 = effective_sha
        seed_asset_ids: set[UUID] = set()
        fallback_source_projects: set[UUID] = set()

        # Locate origin from project.brief.reused_assets / reused_asset_ids.
        project = await VideoProjectRepository(
            self._session, tenant_id=self._repo.tenant_id
        ).get(project_id)
        if project is not None and isinstance(project.brief, dict):
            reused_list = project.brief.get("reused_assets")
            if isinstance(reused_list, list):
                for entry in reused_list:
                    if not isinstance(entry, dict):
                        continue
                    entry_sha = entry.get("sha256")
                    sha_matches = (
                        not asset_sha256
                        or not isinstance(entry_sha, str)
                        or not entry_sha
                        or entry_sha == asset_sha256
                    )
                    if not sha_matches:
                        continue
                    raw_aid = entry.get("asset_id")
                    if isinstance(raw_aid, str):
                        try:
                            seed_asset_ids.add(UUID(raw_aid))
                        except ValueError:
                            pass
                    raw_spid = entry.get("source_project_id")
                    if isinstance(raw_spid, str):
                        try:
                            fallback_source_projects.add(UUID(raw_spid))
                        except ValueError:
                            pass
            raw_ids = project.brief.get("reused_asset_ids")
            if isinstance(raw_ids, list):
                for raw_id in raw_ids:
                    if isinstance(raw_id, str):
                        try:
                            seed_asset_ids.add(UUID(raw_id))
                        except ValueError:
                            pass

        # Locate origin media_assets by SHA-256 within the tenant.
        if _is_sha256_hex(asset_sha256):
            matched_ids = (
                await self._session.scalars(
                    select(MediaAssetRecord.id).where(
                        MediaAssetRecord.tenant_id == self._repo.tenant_id,
                        MediaAssetRecord.sha256 == asset_sha256,
                    )
                )
            ).all()
            seed_asset_ids.update(matched_ids)

        visited: set[UUID] = set()
        for aid in seed_asset_ids:
            for anc in await self._collect_media_asset_lineage(aid, visited=visited):
                if anc.sha256:
                    candidate_shas.append(anc.sha256)
                await self._assert_project_media_sha_deliverable(
                    anc.source_project_id,
                    asset_sha256=anc.sha256,
                )
                if asset_sha256 and asset_sha256 != anc.sha256:
                    await self._assert_project_media_sha_deliverable(
                        anc.source_project_id,
                        asset_sha256=asset_sha256,
                    )
        for spid in fallback_source_projects:
            await self._assert_project_media_sha_deliverable(
                spid,
                asset_sha256=asset_sha256,
            )

        # Layer 2: tenant-wide SHA-256 fallback across all blocking waivers.
        await self.assert_sha256_not_tenant_waiver_blocked(*candidate_shas)

    def _quote_sell_for_operation(
        self,
        *,
        operation: LedgerOperation,
        units: Mapping[str, Any],
        resolution: str | None,
        version: str,
        aspect_ratio: str = "9:16",
    ) -> SellQuote:
        if operation == "video":
            secs = max(1, int(Decimal(str(units.get("seconds", 1)))))
            tier = self._sell_registry.quality_tier_for_resolution(resolution)
            return self._sell_registry.quote_shot_video(
                provider_duration_seconds=secs,
                quality_tier=tier,
                aspect_ratio=aspect_ratio,
                version=version,
            )
        if operation == "tts":
            return self._sell_registry.quote_shot_tts_assembly(version=version)
        if operation == "aspect_reframe":
            return self._sell_registry.quote_aspect_reframe(
                aspect_ratio=aspect_ratio,
                version=version,
            )
        if operation == "avatar_video":
            secs = max(1, int(Decimal(str(units.get("seconds", 1)))))
            tier = self._sell_registry.quality_tier_for_resolution(resolution)
            return self._sell_registry.quote_avatar_video(
                provider_duration_seconds=secs,
                quality_tier=tier,
                aspect_ratio=aspect_ratio,
                version=version,
            )
        if operation == "lip_sync":
            secs = max(1, int(Decimal(str(units.get("seconds", 1)))))
            return self._sell_registry.quote_lip_sync(
                provider_duration_seconds=secs,
                version=version,
            )
        if operation == "dubbing_tts":
            return self._sell_registry.quote_dubbing_tts(version=version)
        if operation == "translation":
            return self._sell_registry.quote_translation(
                target_locale=str(units.get("target_locale") or "en-US"),
                version=version,
            )
        # Text / image operations inside a video project are covered by storyboard/video pricing.
        card = self._sell_registry.get_card(version)
        return SellQuote(
            version=card.version,
            provisional=card.provisional,
            spec_key=f"{operation}:included",
            credits=0,
        )

    async def _resolve_billing_account_id(self) -> UUID | None:
        tenant = await TenantRepository(self._session).get_tenant(self._repo.tenant_id)
        return tenant.billing_account_id if tenant is not None else None

    async def _report_safe(self, record: PointsLedgerEntryRecord) -> None:
        payload = LedgerReportPayload(
            entry_id=record.id,
            reservation_id=record.reservation_id,
            tenant_id=record.tenant_id,
            billing_account_id=record.billing_account_id,
            entry_type=record.entry_type,  # type: ignore[arg-type]
            scope_type=record.scope_type,  # type: ignore[arg-type]
            operation=record.operation,  # type: ignore[arg-type]
            model=record.model,
            price_card_version=record.price_card_version,
            credits=record.credits,
            estimated_cost_cny=Decimal(str(record.estimated_cost_cny)),
            outcome=record.outcome,
            occurred_at=record.created_at or datetime.now(UTC),
        )
        await self._reporter.report(payload)

    async def reserve_viral_replication_stage(
        self,
        *,
        reservation_id: UUID,
        idempotency_key: str,
        stage: Literal["decompose", "adapt"],
        viral_job_id: UUID,
        provider: str,
        model: str,
        estimated_cost_cny: Decimal = Decimal(0),
        sell_price_card_version: str | None = None,
        lock_tenant: bool = True,
        metadata: dict[str, Any] | None = None,
    ) -> tuple[PointsLedgerEntryRecord, SellQuote]:
        """Reserve credits for one viral replication stage (decompose or adapt).

        Uses the sell price card version locked on the job, enforces D-75 cost cap
        and deducts MCP in-flight holds under tenant row lock (B7 / AD-10).
        """
        assert_live_charge_disabled_or_approved(
            live_charge_enabled=self._live_charge_enabled,
            live_adapter_registered=False,
        )
        card_ver = sell_price_card_version or settings.viral_replication_sell_price_card_version
        if stage == "decompose":
            sell_quote = self._sell_registry.quote_viral_replication_decompose(version=card_ver)
        else:
            sell_quote = self._sell_registry.quote_viral_replication_adapt(version=card_ver)

        self._sell_registry.assert_cost_within_cap(
            sell_credits=sell_quote.credits,
            estimated_cost_cny=estimated_cost_cny,
            version=sell_quote.version,
        )

        billing_account_id = await self._resolve_billing_account_id()
        if lock_tenant:
            await self._repo.lock_tenant_account(billing_account_id=billing_account_id)

        existing = await self._repo.get_by_idempotency(
            idempotency_key=idempotency_key,
            entry_type="reserve",
        )
        if existing is not None:
            return existing, sell_quote

        if sell_quote.credits > 0:
            # B8 Item #1 + B7 sync: always enforce daily/monthly/single-run credit quotas
            # whenever credits > 0, regardless of lock_tenant (lock_tenant=False only means
            # the caller already holds the tenant row lock).
            from app.application.tenant_quotas import TenantQuotaService

            await TenantQuotaService(
                self._session, tenant_id=self._repo.tenant_id
            ).enforce_credit_quotas(
                required_credits=sell_quote.credits,
                channel="viral_replication",
            )
            balance, in_flight_hold_after, _effective, _limit = (
                await self._repo.get_effective_balance_breakdown(
                    default_limit=settings.local_ledger_default_available_credits,
                    pending_reserve_credits=sell_quote.credits,
                )
            )
            effective_after = balance.available_credits - sell_quote.credits - in_flight_hold_after
            if effective_after < 0:
                raise InsufficientCreditsError(
                    f"Available credits {max(0, balance.available_credits - in_flight_hold_after)} "
                    f"are insufficient for required {sell_quote.credits} credits."
                )

        cost_per_credit = (
            (estimated_cost_cny / Decimal(sell_quote.credits)).quantize(Decimal("0.000001"))
            if sell_quote.credits > 0 and estimated_cost_cny > 0
            else Decimal("0.000000")
        )
        entry_meta = {
            "spec_key": sell_quote.spec_key,
            "viral_replication_job_id": str(viral_job_id),
            "viral_replication_stage": stage,
            **(metadata or {}),
        }
        record = await self._repo.append_entry(
            entry_id=uuid4(),
            reservation_id=reservation_id,
            idempotency_key=idempotency_key,
            entry_type="reserve",
            scope_type="standalone",
            operation="text",
            provider=provider,
            model=model,
            price_card_version=self._price_card_version,
            pricing_mode="synthetic",
            live_charge_applied=False,
            credits=sell_quote.credits,
            estimated_cost_cny=estimated_cost_cny,
            cost_per_credit_cny=cost_per_credit,
            units={"stage": stage},
            outcome="reserved",
            billing_account_id=billing_account_id,
            step_key=f"viral_replication_{stage}",
            reporting_mode=self._reporter.reporting_mode,
            metadata=entry_meta,
            pricing_kind="sell",
            sell_price_card_version=sell_quote.version,
            provisional=sell_quote.provisional,
            external_sync_status="local_only",
        )
        await self._report_safe(record)
        return record, sell_quote
