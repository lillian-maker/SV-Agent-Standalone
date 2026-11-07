import json
from typing import Any

import httpx
import pytest

from app.adapters.providers.tencent_billing import TencentBillingClient
from app.ports.billing import (
    BillingPermissionRequired,
    BillingRateLimited,
    BillingUnavailable,
)


def _provider(handler: Any) -> TencentBillingClient:
    return TencentBillingClient(
        client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        secret="1234567890:AKIDtest:test-secret",
    )


async def test_billing_summary_parses_product_totals() -> None:
    captured: dict[str, Any] = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        captured["path"] = request.url.path
        captured["headers"] = dict(request.headers)
        captured["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "Response": {
                    "Ready": 1,
                    "SummaryTotal": {
                        "RealTotalCost": "12.34",
                        "CashPayAmount": "10.00",
                    },
                    "SummaryOverview": [
                        {
                            "BusinessCode": "vod",
                            "BusinessCodeName": "云点播",
                            "RealTotalCost": "8.00",
                            "CashPayAmount": "8.00",
                            "BillMonth": "2026-11",
                        },
                        {
                            "BusinessCode": "mps",
                            "BusinessCodeName": "媒体处理",
                            "RealTotalCost": "4.34",
                            "CashPayAmount": "2.00",
                            "BillMonth": "2026-11",
                        },
                    ],
                }
            },
        )

    summary = await _provider(handler).summary_by_product("2026-11")

    assert captured["path"] == "/"
    assert captured["headers"]["x-tc-action"] == "DescribeBillSummaryByProduct"
    assert captured["headers"]["x-tc-version"] == "2018-07-09"
    assert captured["body"] == {
        "BeginTime": "2026-11",
        "EndTime": "2026-11",
        "PayType": "consume",
    }
    assert summary.ready == 1
    assert summary.total is not None
    assert summary.total.real_total_cost == "12.34"
    assert [product.business_code for product in summary.products] == [
        "vod",
        "mps",
    ]
    assert summary.products[1].real_total_cost == "4.34"


async def test_billing_permission_error_is_mapped() -> None:
    provider = _provider(
        lambda _request: httpx.Response(
            200,
            json={
                "Response": {
                    "Error": {
                        "Code": "AuthFailure.UnauthorizedOperation",
                        "Message": "no finance permission",
                    }
                }
            },
        )
    )

    with pytest.raises(BillingPermissionRequired):
        await provider.summary_by_product("2026-11")


@pytest.mark.parametrize(
    ("status_code", "expected"),
    [
        (403, BillingPermissionRequired),
        (429, BillingRateLimited),
        (500, BillingUnavailable),
    ],
)
async def test_billing_http_errors_are_mapped(status_code: int, expected: type[Exception]) -> None:
    provider = _provider(lambda _request: httpx.Response(status_code))

    with pytest.raises(expected):
        await provider.summary_by_product("2026-11")


async def test_billing_rejects_an_invalid_month_and_secret() -> None:
    provider = _provider(lambda _request: httpx.Response(200, json={}))

    with pytest.raises(BillingUnavailable):
        await provider.summary_by_product("2026-13")

    invalid = TencentBillingClient(
        client=httpx.AsyncClient(
            transport=httpx.MockTransport(lambda _request: httpx.Response(200, json={}))
        ),
        secret="not-a-secret",
    )
    with pytest.raises(BillingUnavailable):
        await invalid.summary_by_product("2026-11")
