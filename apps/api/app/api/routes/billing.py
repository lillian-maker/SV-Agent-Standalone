from typing import Annotated

import httpx
from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.session import get_db_session
from app.adapters.providers.tencent_billing import TencentBillingClient
from app.api.problems import ApiProblem
from app.api.schemas.billing import (
    BillingProductOutput,
    BillingSummaryOutput,
    BillingTotalOutput,
)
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

router = APIRouter(tags=["billing"])

_PERMISSION_DETAIL = (
    "The Tencent Cloud key cannot read billing data. Grant "
    "finance:DescribeBillSummaryByProduct (QcloudFinanceReadOnlyAccess) "
    "to the key used by Tencent VOD AIGC."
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
