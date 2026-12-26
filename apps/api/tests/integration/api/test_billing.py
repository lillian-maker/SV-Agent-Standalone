import pytest
from httpx import AsyncClient

from app.adapters.providers.tencent_billing import TencentBillingClient
from app.ports.billing import (
    BillingPermissionRequired,
    BillingProductTotal,
    BillingSummary,
    BillingTotal,
    BillingUnavailable,
)


async def _save_tencent_credential(client: AsyncClient) -> None:
    response = await client.put(
        "/api/v1/settings/providers/tencent_vod_aigc",
        json={
            "base_url": "https://vod.tencentcloudapi.com",
            "model": "OG:image2_high",
            "api_key": "1234567890:AKIDtest:test-secret",
            "enabled": True,
        },
        headers={"X-Settings-Token": "test-settings-write-token"},
    )
    assert response.status_code == 200


async def test_billing_summary_returns_product_totals(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _save_tencent_credential(client)

    async def fake_summary(
        self: TencentBillingClient,
        month: str,
    ) -> BillingSummary:
        return BillingSummary(
            month=month,
            ready=1,
            total=BillingTotal(
                real_total_cost="12.34",
                cash_pay_amount="10.00",
            ),
            products=[
                BillingProductTotal(
                    business_code="vod",
                    business_code_name="云点播",
                    real_total_cost="8.00",
                    cash_pay_amount="8.00",
                    bill_month=month,
                ),
                BillingProductTotal(
                    business_code="mps",
                    business_code_name="媒体处理",
                    real_total_cost="4.34",
                    cash_pay_amount="2.00",
                    bill_month=month,
                ),
            ],
        )

    monkeypatch.setattr(
        TencentBillingClient,
        "summary_by_product",
        fake_summary,
    )

    response = await client.get("/api/v1/billing/summary?month=2026-11")

    assert response.status_code == 200
    body = response.json()
    assert body["month"] == "2026-11"
    assert body["ready"] == 1
    assert body["total"]["real_total_cost"] == "12.34"
    assert [item["business_code"] for item in body["products"]] == [
        "vod",
        "mps",
    ]
    assert body["source"] == "tencent_billing"
    assert "not project-level" in body["attention"]


async def test_billing_permission_is_reported_without_leaking_account_ids(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _save_tencent_credential(client)

    async def fake_summary(
        self: TencentBillingClient,
        month: str,
    ) -> BillingSummary:
        raise BillingPermissionRequired(
            "resource (qcs::finance::uin/9999999999:*) has no permission"
        )

    monkeypatch.setattr(
        TencentBillingClient,
        "summary_by_product",
        fake_summary,
    )

    response = await client.get("/api/v1/billing/summary?month=2026-11")

    assert response.status_code == 403
    body = response.json()
    assert body["code"] == "BILLING_PERMISSION_REQUIRED"
    assert "read-only billing permission" in body["detail"]
    assert "DescribeBillSummaryByProduct" not in body["detail"]
    assert "QcloudFinanceReadOnlyAccess" not in body["detail"]
    assert "9999999999" not in response.text


async def test_billing_provider_error_is_not_forwarded(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _save_tencent_credential(client)

    async def fake_summary(
        self: TencentBillingClient,
        month: str,
    ) -> BillingSummary:
        raise BillingUnavailable("resource (qcs::finance::uin/9999999999:*) is unavailable")

    monkeypatch.setattr(
        TencentBillingClient,
        "summary_by_product",
        fake_summary,
    )

    response = await client.get("/api/v1/billing/summary?month=2026-11")

    assert response.status_code == 502
    body = response.json()
    assert body["code"] == "BILLING_UNAVAILABLE"
    assert "9999999999" not in response.text
    assert body["detail"] == "The billing provider is unavailable. Try again later."
