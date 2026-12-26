from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated

import httpx
from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.points_ledger_repository import PointsLedgerRepository
from app.adapters.db.session import get_db_session
from app.adapters.providers.tencent_billing import TencentBillingClient
from app.api.problems import ApiProblem
from app.api.schemas.billing import (
    BillingProductOutput,
    BillingSummaryOutput,
    BillingTotalOutput,
    LedgerDiscrepancyOutput,
    LedgerReconciliationReportOutput,
    ProjectsUsageOutput,
    ProjectUsageAttributionOutput,
)
from app.application.points_reconciliation import PointsLedgerReconciliationService
from app.application.provider_credential_factory import (
    build_provider_credential_service,
)
from app.domain.providers.credentials import ProviderKey
from app.domain.providers.errors import (
    CredentialEncryptionUnavailable,
    ProviderCredentialInvalid,
)
from app.ports.billing import (
    BillingPermissionRequired,
    BillingRateLimited,
    BillingUnavailable,
)
from app.settings import settings

router = APIRouter(tags=["billing"])

_PERMISSION_DETAIL = (
    "The configured billing credential lacks read-only billing permission. "
    "Contact your administrator to verify read-only billing access."
)


@router.get(
    "/api/v1/billing/summary",
    response_model=BillingSummaryOutput,
)
async def billing_summary(
    month: Annotated[str, Query(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> BillingSummaryOutput:
    service = build_provider_credential_service(session)
    try:
        credential = await service.resolve(ProviderKey.TENCENT_VOD_AIGC)
    except CredentialEncryptionUnavailable as exc:
        raise ApiProblem(
            status=503,
            code="CREDENTIAL_ENCRYPTION_UNAVAILABLE",
            title="Credential encryption unavailable",
            detail="Set REM_CREDENTIAL_ENCRYPTION_KEY before reading billing.",
        ) from exc
    except ProviderCredentialInvalid as exc:
        raise ApiProblem(
            status=422,
            code="TENCENT_BILLING_CREDENTIAL_INVALID",
            title="Billing credential invalid",
            detail="The saved Tencent VOD AIGC credential is invalid.",
        ) from exc
    if credential is None:
        raise ApiProblem(
            status=422,
            code="TENCENT_BILLING_CREDENTIAL_MISSING",
            title="Billing credential missing",
            detail=("Save a Tencent VOD AIGC credential before reading billing."),
        )
    async with httpx.AsyncClient(timeout=30, trust_env=False) as client:
        billing = TencentBillingClient(
            client=client,
            secret=credential.api_key,
        )
        try:
            summary = await billing.summary_by_product(month)
        except BillingPermissionRequired as exc:
            raise ApiProblem(
                status=403,
                code=exc.code,
                title="Billing permission required",
                detail=_PERMISSION_DETAIL,
            ) from exc
        except BillingRateLimited as exc:
            raise ApiProblem(
                status=429,
                code=exc.code,
                title="Billing provider rate limited",
                detail="The billing provider rate limit was exceeded.",
            ) from exc
        except BillingUnavailable as exc:
            raise ApiProblem(
                status=502,
                code=exc.code,
                title="Billing provider unavailable",
                detail="The billing provider is unavailable. Try again later.",
            ) from exc
    return BillingSummaryOutput(
        month=summary.month,
        ready=summary.ready,
        currency=summary.currency,
        total=(
            BillingTotalOutput(
                real_total_cost=summary.total.real_total_cost,
                cash_pay_amount=summary.total.cash_pay_amount,
                incentive_pay_amount=summary.total.incentive_pay_amount,
                voucher_pay_amount=summary.total.voucher_pay_amount,
                transfer_pay_amount=summary.total.transfer_pay_amount,
                total_cost=summary.total.total_cost,
            )
            if summary.total is not None
            else None
        ),
        products=[
            BillingProductOutput(
                business_code=product.business_code,
                business_code_name=product.business_code_name,
                real_total_cost=product.real_total_cost,
                cash_pay_amount=product.cash_pay_amount,
                incentive_pay_amount=product.incentive_pay_amount,
                voucher_pay_amount=product.voucher_pay_amount,
                transfer_pay_amount=product.transfer_pay_amount,
                bill_month=product.bill_month,
                total_cost=product.total_cost,
            )
            for product in summary.products
        ],
    )


def utc_billing_months(now: datetime | None = None) -> tuple[str, str]:
    """Return (current_month, previous_month) in UTC matching PointsLedgerRepository."""
    current = (now or datetime.now(UTC)).astimezone(UTC)
    current_month = f"{current.year:04d}-{current.month:02d}"
    if current.month == 1:
        previous_month = f"{current.year - 1:04d}-12"
    else:
        previous_month = f"{current.year:04d}-{current.month - 1:02d}"
    return current_month, previous_month


@router.get(
    "/api/v1/billing/projects-usage",
    response_model=ProjectsUsageOutput,
)
async def billing_projects_usage(
    session: Annotated[AsyncSession, Depends(get_db_session)],
    month: Annotated[
        str | None, Query(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")
    ] = None,
) -> ProjectsUsageOutput:
    """Tenant-scoped project-level points and cost attribution for BillingPage (M3-3)."""
    current_month, previous_month = utc_billing_months()
    rows = await PointsLedgerRepository(session).list_tenant_project_usage(month=month)
    total_reserved = sum(item.credits_reserved_active for item in rows)
    total_settled = sum(item.credits_settled for item in rows)
    total_released = sum(item.credits_released for item in rows)
    total_cost = sum(
        (item.estimated_cost_cny for item in rows if item.estimated_cost_cny is not None),
        Decimal(0),
    ).quantize(Decimal("0.000001"))
    return ProjectsUsageOutput(
        month=month,
        current_month=current_month,
        previous_month=previous_month,
        period_timezone="UTC",
        currency="CNY",
        live_charge_enabled=settings.store_workflow_live_charge_enabled,
        total_credits_reserved_active=total_reserved,
        total_credits_settled=total_settled,
        total_credits_released=total_released,
        total_estimated_cost_cny=str(total_cost),
        projects=[
            ProjectUsageAttributionOutput(
                project_id=item.project_id,
                project_title=item.project_title,
                scene_key=item.scene_key,
                credits_reserved_active=item.credits_reserved_active,
                credits_settled=item.credits_settled,
                credits_released=item.credits_released,
                estimated_cost_cny=(
                    None if item.estimated_cost_cny is None else str(item.estimated_cost_cny)
                ),
                price_card_versions=list(item.price_card_versions),
                pricing_mode=item.pricing_mode,
                is_legacy_unpriced=item.is_legacy_unpriced,
                entry_count=item.entry_count,
                last_entry_at=item.last_entry_at,
            )
            for item in rows
        ],
    )


@router.get(
    "/api/v1/billing/ledger/reconciliation",
    response_model=LedgerReconciliationReportOutput,
)
async def billing_ledger_reconciliation(
    session: Annotated[AsyncSession, Depends(get_db_session)],
    report_date: Annotated[
        str | None,
        Query(alias="date", pattern=r"^\d{4}-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])$"),
    ] = None,
) -> LedgerReconciliationReportOutput:
    """Governance-only daily reconciliation report for points_ledger_entries."""
    report = await PointsLedgerReconciliationService(session).run(report_date=report_date)
    return LedgerReconciliationReportOutput(
        tenant_id=report.tenant_id,
        report_date=report.report_date,
        ok=report.ok,
        total_entries_checked=report.total_entries_checked,
        total_reservations_checked=report.total_reservations_checked,
        discrepancies=[
            LedgerDiscrepancyOutput(
                kind=item.kind,
                reservation_id=item.reservation_id,
                project_id=item.project_id,
                job_id=item.job_id,
                step_key=item.step_key,
                operation=item.operation,
                detail=item.detail,
                metadata=item.metadata,
            )
            for item in report.discrepancies
        ],
    )
