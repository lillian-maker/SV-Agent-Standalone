from pydantic import BaseModel, ConfigDict


class BillingTotal(BaseModel):
    model_config = ConfigDict(frozen=True)

    real_total_cost: str | None = None
    cash_pay_amount: str | None = None
    incentive_pay_amount: str | None = None
    voucher_pay_amount: str | None = None
    transfer_pay_amount: str | None = None
    total_cost: str | None = None


class BillingProductTotal(BaseModel):
    model_config = ConfigDict(frozen=True)

    business_code: str
    business_code_name: str
    real_total_cost: str | None = None
    cash_pay_amount: str | None = None
    incentive_pay_amount: str | None = None
    voucher_pay_amount: str | None = None
    transfer_pay_amount: str | None = None
    bill_month: str | None = None
    total_cost: str | None = None


class BillingSummary(BaseModel):
    model_config = ConfigDict(frozen=True)

    month: str
    ready: int | None = None
    currency: str = "CNY"
    total: BillingTotal | None = None
    products: list[BillingProductTotal]


class BillingError(Exception):
    code = "BILLING_ERROR"


class BillingPermissionRequired(BillingError):
    code = "BILLING_PERMISSION_REQUIRED"


class BillingRateLimited(BillingError):
    code = "BILLING_RATE_LIMITED"


class BillingUnavailable(BillingError):
    code = "BILLING_UNAVAILABLE"
