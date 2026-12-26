"""Commit-free application service for append-only points ledger operations."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.points_ledger_models import PointsLedgerEntryRecord
from app.adapters.db.points_ledger_repository import PointsLedgerRepository
from app.adapters.db.tenant_repository import TenantRepository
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
from app.domain.video.budget import BudgetExceeded
from app.settings import settings

LOGGER = logging.getLogger(__name__)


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
    ) -> None:
        self._session = session
        self._repo = PointsLedgerRepository(session, tenant_id=tenant_id)
        self._price_card_version = price_card_version or settings.price_card_version
        self._registry = registry or get_default_price_card_registry(self._price_card_version)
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
        )
        await self._report_safe(record)
        return record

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
