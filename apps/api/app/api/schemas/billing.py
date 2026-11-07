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
        "provider receipts remain usage-only until resources are tagged."
    )
