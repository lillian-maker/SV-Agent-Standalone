"""API integration tests for M3-1 ledger, budget, projects-usage, and cross-tenant 404."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.video_project_repository import VideoProjectRepository
from app.domain.video.projects import FactBindingMode, VideoProject
from app.domain.video.scenes import SceneKey


async def test_ledger_api_and_cross_tenant_404_isolation(
    client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    # Seed a DIFFERENT tenant and project that the authenticated caller must never see.
    other_tenant_id = uuid4()
    await db_session.execute(
        text(
            "INSERT INTO tenants (id, kind, name, status) "
            "VALUES (:id, 'personal', 'Other Tenant', 'active')"
        ),
        {"id": other_tenant_id},
    )
    other_project_id = uuid4()
    await db_session.execute(
        text(
            "INSERT INTO video_projects ("
            "id, tenant_id, scene_key, title, brief, status, steps, "
            "current_step_index, revision, fact_binding_mode, "
            "selected_fact_ids, excluded_fact_ids, created_at, updated_at"
            ") VALUES ("
            ":pid, :tid, 'fast_mode', 'Secret tenant project', '{}'::jsonb, 'draft', "
            "'[]'::jsonb, 0, 1, 'exempt', '[]'::jsonb, '[]'::jsonb, :now, :now"
            ")"
        ),
        {"pid": other_project_id, "tid": other_tenant_id, "now": datetime.now(UTC)},
    )
    await db_session.flush()

    res_ledger = await client.get(f"/api/v1/video-projects/{other_project_id}/ledger")
    assert res_ledger.status_code == 404
    res_budget = await client.get(f"/api/v1/video-projects/{other_project_id}/budget")
    assert res_budget.status_code == 404

    res_usage = await client.get("/api/v1/billing/projects-usage")
    assert res_usage.status_code == 200
    body = res_usage.json()
    assert all(item["project_id"] != str(other_project_id) for item in body["projects"])
    assert body["live_charge_enabled"] is False
    assert body["currency"] == "CNY"


async def test_budget_endpoint_over_1000_events_matches_execution_layer(
    client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    project = VideoProject.create(
        scene=SceneKey.FAST_MODE,
        title="High event count project",
        brief={"prompt": "bottle"},
        fact_binding_mode=FactBindingMode.EXEMPT,
        now=datetime.now(UTC),
    )
    repo = VideoProjectRepository(db_session)
    await repo.add(project)
    for _ in range(1050):
        await repo.append_event(
            project.id,
            "video.project.provider_completed",
            {"operation": "image", "status": "failed", "units": {"images": 1}},
        )
    # 1051st event is succeeded: budget endpoint MUST include it (no limit=1000 truncation).
    await repo.append_event(
        project.id,
        "video.project.provider_completed",
        {"operation": "image", "status": "succeeded", "units": {"images": 2}},
    )
    await db_session.flush()

    res = await client.get(f"/api/v1/video-projects/{project.id}/budget")
    assert res.status_code == 200
    data = res.json()
    assert data["usage"]["images"] == 2
    assert data["is_legacy_unpriced"] is True
    assert data["pricing_mode"] == "legacy_unpriced"
    assert data["estimated_cost_cny"] is None
    assert data["live_charge_enabled"] is False
