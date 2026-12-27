from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel


class BillingTotalOutput(BaseModel):
    real_total_cost: str | None = None
    cash_pay_amount: str | None = None
    incentive_pay_amount: str | None = None
    voucher_pay_amount: str | None = None
    transfer_pay_amount: str | None = None
    total_cost: str | None = None


class BillingProductOutput(BaseModel):
    business_code: str
    business_code_name: str
    real_total_cost: str | None = None
    cash_pay_amount: str | None = None
    incentive_pay_amount: str | None = None
    voucher_pay_amount: str | None = None
    transfer_pay_amount: str | None = None
    bill_month: str | None = None
    total_cost: str | None = None


class BillingSummaryOutput(BaseModel):
    month: str
    ready: int | None = None
    currency: str = "CNY"
    total: BillingTotalOutput | None = None
    products: list[BillingProductOutput]
    source: str = "tencent_billing"
    attention: str = (
        "Monthly product totals. This is not project-level attribution; "
        "use /api/v1/billing/projects-usage for project-level points and cost attribution."
    )


class ProjectUsageAttributionOutput(BaseModel):
    project_id: UUID
    project_title: str
    scene_key: str
    credits_reserved_active: int
    credits_settled: int
    credits_released: int
    estimated_cost_cny: str | None
    price_card_versions: list[str]
    pricing_mode: Literal["synthetic", "live", "legacy_unpriced"]
    is_legacy_unpriced: bool
    entry_count: int
    last_entry_at: datetime | None


class ProjectsUsageOutput(BaseModel):
    month: str | None = None
    current_month: str = ""
    previous_month: str = ""
    period_timezone: Literal["UTC"] = "UTC"
    currency: str = "CNY"
    live_charge_enabled: bool = False
    total_credits_reserved_active: int
    total_credits_settled: int
    total_credits_released: int
    total_estimated_cost_cny: str
    projects: list[ProjectUsageAttributionOutput]


class LedgerDiscrepancyOutput(BaseModel):
    kind: Literal[
        "dangling_reservation",
        "event_ledger_mismatch",
        "price_card_recalc_drift",
        "cost_cap_breach_post_hoc",
        "external_ledger_drift",
        "waiver_daily_limit_exceeded",
    ]
    reservation_id: UUID | None = None
    project_id: UUID | None = None
    job_id: UUID | None = None
    step_key: str | None = None
    operation: str | None = None
    detail: str
    metadata: dict[str, Any]


class LedgerReconciliationReportOutput(BaseModel):
    tenant_id: UUID
    report_date: str
    ok: bool
    total_entries_checked: int
    total_reservations_checked: int
    discrepancies: list[LedgerDiscrepancyOutput]
