import json
import re
from typing import Any
from urllib.parse import urlparse

import httpx

from app.adapters.providers.tencent_cloud import (
    TencentCloudCredentials,
    tencent_cloud_headers,
)
from app.domain.providers.credentials import parse_tencent_vod_aigc_secret
from app.domain.providers.errors import ProviderCredentialInvalid
from app.ports.billing import (
    BillingPermissionRequired,
    BillingProductTotal,
    BillingRateLimited,
    BillingSummary,
    BillingTotal,
    BillingUnavailable,
)

_SERVICE = "billing"
_VERSION = "2018-07-09"
_MONTH_PATTERN = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")


class TencentBillingClient:
    def __init__(
        self,
        *,
        client: httpx.AsyncClient,
        base_url: str = "https://billing.tencentcloudapi.com",
        secret: str,
        timeout_seconds: float = 30.0,
    ) -> None:
        self.client = client
        self.base_url = base_url.rstrip("/")
        self.secret = secret
        self.timeout_seconds = timeout_seconds
        parsed = urlparse(self.base_url)
        self._host = parsed.netloc
        self._canonical_uri = parsed.path or "/"
        self._request_url = self.base_url + "/" if self._canonical_uri == "/" else self.base_url

    async def summary_by_product(self, month: str) -> BillingSummary:
        if _MONTH_PATTERN.fullmatch(month) is None:
            raise BillingUnavailable("The billing month must be YYYY-MM.")
        try:
            _sub_app_id, secret_id, secret_key = parse_tencent_vod_aigc_secret(self.secret)
        except ProviderCredentialInvalid as exc:
            raise BillingUnavailable("The Tencent Cloud credential is invalid.") from exc
        payload = {
            "BeginTime": month,
            "EndTime": month,
            "PayType": "consume",
        }
        body = json.dumps(
            payload,
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
        headers = tencent_cloud_headers(
            credentials=TencentCloudCredentials(secret_id, secret_key),
            service=_SERVICE,
            host=self._host,
            action="DescribeBillSummaryByProduct",
            payload=body,
            version=_VERSION,
            canonical_uri=self._canonical_uri,
        )
        try:
            response = await self.client.post(
                self._request_url,
                content=body,
                headers=headers,
                timeout=httpx.Timeout(self.timeout_seconds, connect=10),
            )
        except httpx.TimeoutException as exc:
            raise BillingUnavailable("The billing request timed out.") from exc
        except httpx.RequestError as exc:
            raise BillingUnavailable("The billing request failed.") from exc
        if response.status_code >= 400:
            _raise_for_status(response)
        try:
            envelope = response.json()
        except (json.JSONDecodeError, ValueError) as exc:
            raise BillingUnavailable("The billing provider returned non-JSON output.") from exc
        if not isinstance(envelope, dict):
            raise BillingUnavailable("The billing provider returned an unexpected payload.")
        result = envelope.get("Response")
        if not isinstance(result, dict):
            raise BillingUnavailable("The billing provider returned no Response object.")
        error = result.get("Error")
        if isinstance(error, dict):
            _raise_provider_error(
                error.get("Code") if isinstance(error.get("Code"), str) else None,
                error.get("Message") if isinstance(error.get("Message"), str) else None,
            )
        return _summary(month, result)


def _summary(month: str, result: dict[str, Any]) -> BillingSummary:
    total = result.get("SummaryTotal")
    overview = result.get("SummaryOverview")
    products: list[BillingProductTotal] = []
    if isinstance(overview, list):
        for item in overview:
            if not isinstance(item, dict):
                continue
            products.append(
                BillingProductTotal(
                    business_code=_text(item.get("BusinessCode")) or "",
                    business_code_name=_text(item.get("BusinessCodeName")) or "",
                    real_total_cost=_text(item.get("RealTotalCost")),
                    cash_pay_amount=_text(item.get("CashPayAmount")),
                    incentive_pay_amount=_text(item.get("IncentivePayAmount")),
                    voucher_pay_amount=_text(item.get("VoucherPayAmount")),
                    transfer_pay_amount=_text(item.get("TransferPayAmount")),
                    bill_month=_text(item.get("BillMonth")),
                    total_cost=_text(item.get("TotalCost")),
                )
            )
    ready = result.get("Ready")
    return BillingSummary(
        month=month,
        ready=ready if isinstance(ready, int) else None,
        total=(
            BillingTotal(
                real_total_cost=_text(total.get("RealTotalCost")),
                cash_pay_amount=_text(total.get("CashPayAmount")),
                incentive_pay_amount=_text(total.get("IncentivePayAmount")),
                voucher_pay_amount=_text(total.get("VoucherPayAmount")),
                transfer_pay_amount=_text(total.get("TransferPayAmount")),
                total_cost=_text(total.get("TotalCost")),
            )
            if isinstance(total, dict)
            else None
        ),
        products=products,
    )


def _text(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _raise_for_status(response: httpx.Response) -> None:
    if response.status_code == 429:
        raise BillingRateLimited("The billing provider rate limit was exceeded.")
    if response.status_code in (401, 403):
        raise BillingPermissionRequired(
            "The Tencent Cloud credential lacks billing read permission."
        )
    raise BillingUnavailable(f"The billing provider returned HTTP {response.status_code}.")


def _raise_provider_error(code: str | None, message: str | None) -> None:
    normalized = (code or "").lower()
    detail = message or code or "The billing provider rejected the request."
    if "authfailure" in normalized or "unauthorized" in normalized:
        raise BillingPermissionRequired(detail)
    if "requestlimit" in normalized or "throttl" in normalized:
        raise BillingRateLimited(detail)
    raise BillingUnavailable(detail)
