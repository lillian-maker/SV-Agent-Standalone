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


async def test_projects_usage_utc_months_ledger_consistency_and_tenant_isolation(
    client: AsyncClient,
    db_session,
    oidc_issuer,
) -> None:
    from datetime import UTC, datetime
    from decimal import Decimal
    from uuid import uuid4

    from app.adapters.db.points_ledger_repository import PointsLedgerRepository
    from app.adapters.db.video_project_repository import VideoProjectRepository
    from app.api.routes.billing import utc_billing_months
    from app.domain.video.projects import FactBindingMode, VideoProject
    from app.domain.video.scenes import SceneKey

    now = datetime.now(UTC)
    expected_cur, expected_prev = utc_billing_months(now)

    # Capture any pre-existing committed credits on the shared test tenant.
    before_res = await client.get(f"/api/v1/billing/projects-usage?month={expected_cur}")
    assert before_res.status_code == 200
    before_body = before_res.json()
    before_settled = before_body["total_credits_settled"]
    before_cost = Decimal(before_body["total_estimated_cost_cny"])

    # Seed 1 legacy unpriced project + 1 ledger-priced project in Tenant A
    legacy_project = VideoProject.create(
        scene=SceneKey.FAST_MODE,
        title="Legacy unpriced project",
        brief={"prompt": "old"},
        fact_binding_mode=FactBindingMode.EXEMPT,
        now=now,
    )
    priced_project = VideoProject.create(
        scene=SceneKey.FAST_MODE,
        title="Ledger priced project",
        brief={"prompt": "new"},
        fact_binding_mode=FactBindingMode.EXEMPT,
        now=now,
    )
    vp_repo = VideoProjectRepository(db_session)
    await vp_repo.add(legacy_project)
    await vp_repo.add(priced_project)

    ledger_repo = PointsLedgerRepository(db_session)
    reservation_id = uuid4()
    await ledger_repo.append_entry(
        entry_id=uuid4(),
        reservation_id=reservation_id,
        idempotency_key=f"m33-billing-test:{reservation_id}",
        entry_type="reserve",
        scope_type="video_project",
        project_id=priced_project.id,
        step_key="seedance_clips",
        operation="video",
        provider="tokenhub",
        model="pixverse-video-c1",
        price_card_version="synthetic-2026-12-v1",
        pricing_mode="synthetic",
        live_charge_applied=False,
        credits=60,
        estimated_cost_cny=Decimal("1.200000"),
        cost_per_credit_cny=Decimal("0.020000"),
        units={"seconds": 5},
        outcome="reserved",
        created_at=now,
    )
    await ledger_repo.append_entry(
        entry_id=uuid4(),
        reservation_id=reservation_id,
        idempotency_key=f"m33-billing-test:{reservation_id}",
        entry_type="settle",
        scope_type="video_project",
        project_id=priced_project.id,
        step_key="seedance_clips",
        operation="video",
        provider="tokenhub",
        model="pixverse-video-c1",
        price_card_version="synthetic-2026-12-v1",
        pricing_mode="synthetic",
        live_charge_applied=False,
        credits=60,
        estimated_cost_cny=Decimal("1.200000"),
        cost_per_credit_cny=Decimal("0.020000"),
        units={"seconds": 5},
        outcome="succeeded",
        created_at=now,
    )
    await db_session.flush()

    # Filtered by current UTC month -> priced project matches ledger exactly
    res_month = await client.get(f"/api/v1/billing/projects-usage?month={expected_cur}")
    assert res_month.status_code == 200
    body_month = res_month.json()
    assert body_month["current_month"] == expected_cur
    assert body_month["previous_month"] == expected_prev
    assert body_month["period_timezone"] == "UTC"
    assert body_month["total_credits_settled"] == before_settled + 60
    assert Decimal(body_month["total_estimated_cost_cny"]) == before_cost + Decimal("1.200000")
    month_by_id = {row["project_id"]: row for row in body_month["projects"]}
    assert month_by_id[str(priced_project.id)]["credits_settled"] == 60

    # Unfiltered -> includes legacy unpriced project with estimated_cost_cny=None
    res_all = await client.get("/api/v1/billing/projects-usage")
    assert res_all.status_code == 200
    by_id = {row["project_id"]: row for row in res_all.json()["projects"]}
    assert by_id[str(legacy_project.id)]["is_legacy_unpriced"] is True
    assert by_id[str(legacy_project.id)]["estimated_cost_cny"] is None
    assert by_id[str(priced_project.id)]["credits_settled"] == 60

    # Tenant B cannot see Tenant A's usage or ledger (404)
    sub_b = f"billing-b-{uuid4()}"
    jwt_b = oidc_issuer.sign(sub=sub_b, email=f"{sub_b}@example.test")
    accounts_b = await client.get(
        "/api/v1/auth/accounts",
        headers={"Authorization": f"Bearer {jwt_b}"},
    )
    billing_b = accounts_b.json()["accounts"][0]["id"]
    headers_b = {
        "Authorization": f"Bearer {jwt_b}",
        "X-Billing-Account": billing_b,
    }
    res_b = await client.get("/api/v1/billing/projects-usage", headers=headers_b)
    assert res_b.status_code == 200
    assert res_b.json()["projects"] == []
    res_b_ledger = await client.get(
        f"/api/v1/video-projects/{priced_project.id}/ledger",
        headers=headers_b,
    )
    assert res_b_ledger.status_code == 404


def test_utc_billing_months_year_boundary() -> None:
    from datetime import UTC, datetime

    from app.api.routes.billing import utc_billing_months

    assert utc_billing_months(datetime(2027, 1, 1, 0, 0, tzinfo=UTC)) == ("2027-01", "2026-12")
    assert utc_billing_months(datetime(2026, 12, 31, 23, 59, tzinfo=UTC)) == ("2026-12", "2026-11")
