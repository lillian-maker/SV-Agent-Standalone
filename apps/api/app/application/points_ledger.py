"""Commit-free application service for append-only points ledger operations."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import select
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


class ArtifactWaivedNotDeliverableError(Exception):
    code = "ARTIFACT_WAIVED_NOT_DELIVERABLE"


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
        reserve_entry = await self._repo.get_reserve_entry(reservation_id)
        if reserve_entry is None:
            return None
        existing_terminal = await self._repo.get_terminal_entry(reservation_id)
        if existing_terminal is not None:
            quote = PricingQuote(
                price_card_version=existing_terminal.price_card_version,
                pricing_mode=(
                    "live" if existing_terminal.pricing_mode == "live" else "synthetic"
                ),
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
            return existing_terminal, quote

        effective_units = dict(actual_units) if actual_units is not None else dict(reserve_entry.units or {})
        effective_resolution = resolution
        if effective_resolution is None and isinstance(reserve_entry.entry_metadata, dict):
            raw_res = reserve_entry.entry_metadata.get("resolution")
            if isinstance(raw_res, str):
                effective_resolution = raw_res

        # Always settle using the reserve's locked price_card_version; never block
        # post-hoc accounting of an already-executed provider call.
        if reserve_entry.pricing_kind == "sell" and reserve_entry.sell_price_card_version:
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
            breach = settle_credits > 0 and cost_per_credit > card_obj.max_variable_cost_per_credit_cny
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
                **(metadata or {}),
            },
            pricing_kind=reserve_entry.pricing_kind,
            sell_price_card_version=reserve_entry.sell_price_card_version,
            provisional=bool(reserve_entry.provisional),
            external_reservation_id=reserve_entry.external_reservation_id,
            external_sync_status=reserve_entry.external_sync_status,
        )
        await self._report_safe(record)
        return record, quote

    async def release(
        self,
        *,
        reservation_id: UUID,
        outcome: str,
        reason_code: str | None = None,
        reconciliation_id: UUID | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> PointsLedgerEntryRecord | None:
        reserve_entry = await self._repo.get_reserve_entry(reservation_id)
        if reserve_entry is None:
            return None
        existing_terminal = await self._repo.get_terminal_entry(reservation_id)
        if existing_terminal is not None:
            return existing_terminal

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
            estimated_cost_cny=Decimal(str(reserve_entry.estimated_cost_cny)),
            cost_per_credit_cny=Decimal(str(reserve_entry.cost_per_credit_cny)),
            units=dict(reserve_entry.units or {}),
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
        cost_quote = self._registry.quote(
            operation=operation,
            model=model,
            units=units,
            resolution=resolution,
            version=self._price_card_version,
            enforce_cost_cap=False,
        )
        # 3. Enforce D-75 cost cap against sell credits (fails closed, never raises seller price).
        self._sell_registry.assert_cost_within_cap(
            sell_credits=sell_quote.credits,
            estimated_cost_cny=cost_quote.estimated_cost_cny,
            version=sell_quote.version,
        )

        billing_account_id = await self._resolve_billing_account_id()
        if lock_tenant:
            await self._repo.lock_tenant_account(billing_account_id=billing_account_id)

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

        # 5. Tenant balance check accounting for active reserves, freezes & waivers.
        if sell_quote.credits > 0:
            balance = await self._repo.get_tenant_balance_breakdown(
                default_limit=settings.local_ledger_default_available_credits
            )
            if balance.available_credits < sell_quote.credits:
                raise InsufficientCreditsError(
                    f"Available credits {balance.available_credits} are insufficient "
                    f"for required {sell_quote.credits} credits."
                )

        cost_per_credit = (
            (cost_quote.estimated_cost_cny / Decimal(sell_quote.credits)).quantize(
                Decimal("0.000001")
            )
            if sell_quote.credits > 0
            else Decimal("0.000000")
        )
        entry_meta = {
            "resolution": cost_quote.resolution,
            "cost_basis": cost_quote.cost_basis,
            "spec_key": sell_quote.spec_key,
            **(metadata or {}),
        }
        if credential_source:
            entry_meta["credential_source"] = credential_source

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
        settled = await self._session.scalar(
            select(PointsLedgerEntryRecord).where(
                PointsLedgerEntryRecord.tenant_id == self._repo.tenant_id,
                PointsLedgerEntryRecord.reservation_id == reservation_id,
                PointsLedgerEntryRecord.entry_type == "settle",
            )
        )
        if settled is None or settled.credits <= 0:
            return None
        return await self._repo.append_waiver_entry(
            waiver_id=uuid4(),
            original_reservation_id=reservation_id,
            credits=int(settled.credits),
            price_card_version=settled.sell_price_card_version or settled.price_card_version,
            waiver_status="waived",
            waiver_reason_code=reason_code,
            billing_account_id=settled.billing_account_id,
            project_id=settled.project_id,
            metadata=metadata,
        )

    async def waive_unqualified_project_charges(
        self,
        project_id: UUID,
        *,
        reason_code: str = "WAIVER_TECH_REVIEW_FAILED",
        now: datetime | None = None,
    ) -> ProjectWaiverResult:
        """Waive settled project charges on tech review failure with daily per-tenant cap.

        - NEVER waives unreconciled (outcome-unknown) reservations.
        - Enforces REM_CREDITS_DAILY_WAIVER_PROJECT_LIMIT per tenant per UTC day.
        - Over-cap projects are recorded as 'frozen_daily_cap' (not waived, not net settled)
          for manual reconciliation review.
        """
        current = now or datetime.now(UTC)
        # Lock tenant row so concurrent waiver triggers cannot exceed the daily cap.
        await self._repo.lock_tenant_account()
        entries = await self._repo.list_project_entries(project_id)
        if not entries:
            return ProjectWaiverResult(0, 0, 0, 0, 0)

        existing_waivers = await self._repo.list_waivers_for_project(project_id)
        already_waived_res_ids = {w.original_reservation_id for w in existing_waivers}
        already_counted_today = any(
            w.waiver_reason_code == "WAIVER_TECH_REVIEW_FAILED" for w in existing_waivers
        )

        # Skip any reservation whose submit attempt is unreconciled or external sync is unknown.
        attempt_ids = [e.attempt_id for e in entries if e.attempt_id is not None]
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

        settled_to_waive = [
            e
            for e in entries
            if e.entry_type == "settle"
            and e.credits > 0
            and e.reservation_id not in already_waived_res_ids
            and e.external_sync_status != "unknown"
        ]
        if not settled_to_waive:
            return ProjectWaiverResult(0, 0, skipped_unreconciled, 0, 0)

        daily_limit = settings.credits_daily_waiver_project_limit
        used_today = await self._repo.count_waived_projects_on_utc_day(current)
        over_cap = (not already_counted_today) and (used_today >= daily_limit)

        waived_count = 0
        frozen_count = 0
        waived_credits = 0
        frozen_credits = 0
        status_val: str = "frozen_daily_cap" if over_cap else "waived"
        eff_reason = "WAIVER_DAILY_LIMIT_EXCEEDED" if over_cap else reason_code
        for e in settled_to_waive:
            await self._repo.append_waiver_entry(
                waiver_id=uuid4(),
                original_reservation_id=e.reservation_id,
                credits=int(e.credits),
                price_card_version=e.sell_price_card_version or e.price_card_version,
                waiver_status="frozen_daily_cap" if over_cap else "waived",
                waiver_reason_code=eff_reason,
                billing_account_id=e.billing_account_id,
                project_id=project_id,
                metadata={
                    "trigger_reason": reason_code,
                    "daily_limit": daily_limit,
                    "used_today": used_today,
                    "waiver_status": status_val,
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

    async def assert_project_artifact_deliverable(self, project_id: UUID) -> None:
        """Block download/delivery of artifacts belonging to waived/frozen projects."""
        if await self._repo.has_blocking_waiver_for_project(project_id):
            raise ArtifactWaivedNotDeliverableError(
                "This artifact failed technical review and was waived or frozen; "
                "delivery and download are blocked."
            )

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
