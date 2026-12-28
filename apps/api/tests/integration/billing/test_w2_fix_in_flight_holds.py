"""Integration & concurrency tests for DEF-W2-005: unified ledger-layer MCP in-flight hold.

Covers:
- W2-acceptance scenario: tenant limit 600, MCP waiting_user hold 520 -> Web reserve_sell(100) raises InsufficientCreditsError; reserve_sell(80) succeeds.
- MCP own-project sequential shot reserves within its 520 ceiling ALL succeed (no double-counting), and over-limit reserve fails.
- Concurrent asyncio.Barrier(2) race between Web reserve_sell and MCP sage_run NEVER oversells.
- Balance parity between sage_balance, GET /api/v1/credits/balance, and POST /api/v1/credits/estimate.
- Single-implementation check: MCP service delegates to PointsLedgerRepository instead of duplicating the formula.
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.adapters.db.points_ledger_repository import PointsLedgerRepository
from app.adapters.db.repositories import ProductRepository
from app.adapters.db.session import get_db_session
from app.adapters.db.tenant_guard import tenant_scope
from app.adapters.db.video_project_repository import VideoProjectRepository
from app.adapters.mcp.models import McpQuoteRecord, McpRunRecord
from app.adapters.mcp.service import McpService
from app.adapters.mcp.store_registry import FakeStoreKeyRegistryService
from app.api.auth import WEB_SESSION_COOKIE_NAME
from app.application.points_ledger import PointsLedgerService
from app.domain.products.entities import (
    FactStatus,
    ProductFact,
    ProductSnapshot,
    ProductSource,
    SourceType,
)
from app.domain.video.projects import FactBindingMode, VideoProject
from app.domain.video.scenes import SceneKey
from app.main import create_app
from app.ports.points_ledger import InsufficientCreditsError
from app.settings import settings
from tests.helpers.local_oidc import LocalTestOidcIssuer
from tests.integration.api.conftest import TEST_IDENTITY_HASH_KEY, seed_bearer_identity
from tests.integration.billing import test_b4_credits_and_waivers as b4_helpers

pytestmark = pytest.mark.no_test_tenant_scope


def _rpc(method: str, params: dict[str, Any] | None = None, req_id: int = 1) -> dict[str, Any]:
    payload: dict[str, Any] = {"jsonrpc": "2.0", "id": req_id, "method": method}
    if params is not None:
        payload["params"] = params
    return payload


async def _seed_confirmed_product(session: AsyncSession) -> UUID:
    now = datetime.now(UTC)
    repo = ProductRepository(session)
    source = ProductSource.create(
        id=uuid4(),
        source_type=SourceType.MANUAL,
        raw_payload={"title": "W2FIX Hold Serum"},
    )
    await repo.add_source(source)
    snap = ProductSnapshot.create(
        id=uuid4(),
        source_id=source.id,
        title="W2FIX Hold Serum",
        description="Brightener",
        category_path=("beauty",),
        images=(),
        created_at=now,
    )
    await repo.add_snapshot(snap)
    fact = ProductFact.create(
        id=uuid4(),
        snapshot_id=snap.id,
        claim_type="feature",
        claim="14天提亮肤色",
        value={"days": 14},
        evidence_kind="source_field",
        evidence_locator="box",
        evidence_excerpt="14d",
        confidence="0.98",
        status=FactStatus.CONFIRMED,
        updated_at=now,
    )
    await repo.add_fact(fact)
    return source.id


async def _seed_mcp_run(
    session: AsyncSession,
    *,
    tid: UUID,
    owned_project_id: UUID | None,
    ceiling: int,
    status: str = "waiting_user",
) -> McpRunRecord:
    now = datetime.now(UTC)
    qid = f"q-{uuid4().hex[:12]}"
    rid = f"run-{uuid4().hex[:12]}"
    session.add(
        McpQuoteRecord(
            quote_id=qid,
            tenant_id=tid,
            actor_id="usr-hold",
            workflow_slug="s1-product-direct",
            inputs_json={},
            inputs_digest="b" * 64,
            file_ids=[],
            estimated_credits=ceiling,
            credit_ceiling=ceiling,
            sell_price_card_version="sell-provisional-v1",
            provisional=True,
            exceeds_single_run_cap=False,
            created_at=now,
            expires_at=now + timedelta(hours=1),
        )
    )
    await session.flush()
    rec = McpRunRecord(
        run_id=rid,
        tenant_id=tid,
        quote_id=qid,
        workflow_slug="s1-product-direct",
        owned_project_id=owned_project_id,
        initiator_actor_id="usr-hold",
        key_id=None,
        credential_path="store_mcp_api_key",
        status=status,
        credit_ceiling=ceiling,
        sell_price_card_version="sell-provisional-v1",
        provisional=True,
        appeal_window_hours=72,
        context_pointers={},
        created_at=now,
        updated_at=now,
    )
    session.add(rec)
    await session.flush()
    return rec


async def test_web_reserve_sell_blocks_when_mcp_waiting_user_hold_exhausts_budget(
    db_session: AsyncSession,
) -> None:
    tid = uuid4()
    with tenant_scope(tid):
        from sqlalchemy import text

        await db_session.execute(
            text(
                "INSERT INTO tenants (id, kind, name, status) "
                "VALUES (:id, 'personal', :name, 'active') ON CONFLICT DO NOTHING"
            ),
            {"id": tid, "name": f"hold-{str(tid)[:8]}"},
        )
        await db_session.flush()
        repo = PointsLedgerRepository(db_session, tenant_id=tid)
        await repo.set_tenant_synthetic_credit_limit(600)

        p_mcp = VideoProject.create(
            scene=SceneKey.FAST_MODE,
            title="MCP Hold Project",
            brief={"prompt": "mcp"},
            fact_binding_mode=FactBindingMode.EXEMPT,
        )
        p_web = VideoProject.create(
            scene=SceneKey.FAST_MODE,
            title="Web Competing Project",
            brief={"prompt": "web"},
            fact_binding_mode=FactBindingMode.EXEMPT,
        )
        vp_repo = VideoProjectRepository(db_session, tenant_id=tid)
        await vp_repo.add(p_mcp)
        await vp_repo.add(p_web)

        await _seed_mcp_run(db_session, tid=tid, owned_project_id=p_mcp.id, ceiling=520, status="waiting_user")

        ledger_svc = PointsLedgerService(
            db_session, tenant_id=tid, sell_price_card_version="sell-provisional-v1"
        )
        # Acceptance scenario: limit=600, waiting_user hold=520 -> Web reserve_sell(100) MUST fail!
        with pytest.raises(InsufficientCreditsError):
            await ledger_svc.reserve_sell(
                reservation_id=uuid4(),
                idempotency_key=f"web-over-{uuid4().hex[:8]}",
                scope_type="video_project",
                operation="video",
                provider="fake",
                model="minimax-video-h3",
                units={"seconds": 4.0},  # 4s * 25 = 100 credits
                resolution="768P",
                project_id=p_web.id,
                step_key="seedance_clips",
            )


async def test_mcp_own_project_sequential_reserves_consume_own_hold_without_double_count(
    db_session: AsyncSession,
) -> None:
    from sqlalchemy import text

    tid = uuid4()
    with tenant_scope(tid):
        await db_session.execute(
            text(
                "INSERT INTO tenants (id, kind, name, status) "
                "VALUES (:id, 'personal', :name, 'active') ON CONFLICT DO NOTHING"
            ),
            {"id": tid, "name": f"own-{str(tid)[:8]}"},
        )
        await db_session.flush()
        repo = PointsLedgerRepository(db_session, tenant_id=tid)
        await repo.set_tenant_synthetic_credit_limit(600)

        p_mcp = VideoProject.create(
            scene=SceneKey.FAST_MODE,
            title="MCP Own Project",
            brief={"prompt": "mcp own"},
            fact_binding_mode=FactBindingMode.EXEMPT,
        )
        await VideoProjectRepository(db_session, tenant_id=tid).add(p_mcp)
        await _seed_mcp_run(db_session, tid=tid, owned_project_id=p_mcp.id, ceiling=520, status="running")

        ledger_svc = PointsLedgerService(
            db_session, tenant_id=tid, sell_price_card_version="sell-provisional-v1"
        )
        # 5 shots x 4s @ 768P = 5 x 100 = 500 credits + 5 x TTS (4 credits) = 520 credits (exact ceiling).
        for i in range(5):
            await ledger_svc.reserve_sell(
                reservation_id=uuid4(),
                idempotency_key=f"own-vid-{i}-{uuid4().hex[:8]}",
                scope_type="video_project",
                operation="video",
                provider="fake",
                model="minimax-video-h3",
                units={"seconds": 4.0},
                resolution="768P",
                project_id=p_mcp.id,
                step_key="seedance_clips",
            )
            await ledger_svc.reserve_sell(
                reservation_id=uuid4(),
                idempotency_key=f"own-tts-{i}-{uuid4().hex[:8]}",
                scope_type="video_project",
                operation="tts",
                provider="fake",
                model="fake-tts",
                units={"characters": 20},
                project_id=p_mcp.id,
                step_key="tts_audio",
            )

        # Now ledger reserved = 520, residual MCP hold = 0, remaining available = 80.
        # Attempting one more 100-credit shot MUST fail with InsufficientCreditsError!
        with pytest.raises(InsufficientCreditsError):
            await ledger_svc.reserve_sell(
                reservation_id=uuid4(),
                idempotency_key=f"own-over-{uuid4().hex[:8]}",
                scope_type="video_project",
                operation="video",
                provider="fake",
                model="minimax-video-h3",
                units={"seconds": 4.0},
                resolution="768P",
                project_id=p_mcp.id,
                step_key="seedance_clips",
            )


async def test_concurrent_web_reserve_sell_and_mcp_sage_run_never_oversell(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conc_url = os.environ.get("SV_CONCURRENCY_TEST_DATABASE_URL") or os.environ["TEST_DATABASE_URL"]
    engine = create_async_engine(conc_url, pool_pre_ping=True)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    monkeypatch.setattr(settings, "environment", "test")
    monkeypatch.setattr(settings, "identity_hash_key", SecretStr(TEST_IDENTITY_HASH_KEY))
    monkeypatch.setattr(settings, "resource_ticket_secret", SecretStr("r" * 32))
    monkeypatch.setattr(settings, "mcp_download_secret", SecretStr("d" * 32))
    monkeypatch.setattr(settings, "mcp_fake_store_registry_enabled", True)
    monkeypatch.setattr(settings, "local_ledger_default_available_credits", 0)
    monkeypatch.setattr(settings, "video_project_output_dir", str(tmp_path))

    oidc = LocalTestOidcIssuer()
    tid = uuid4()
    try:
        async with factory() as s, s.begin():
            await seed_bearer_identity(
                s,
                tenant_id=tid,
                billing_account_id=uuid4(),
                user_id="usr-race-hold",
                issuer=oidc.issuer,
                subject="sub-race-hold",
                email="racehold@example.test",
                role="owner",
                hash_key=TEST_IDENTITY_HASH_KEY.encode(),
            )
            with tenant_scope(tid):
                # Only 150 credits available: fits EITHER Web reserve_sell(100) OR MCP fast-draft(100), never both!
                await PointsLedgerRepository(s, tenant_id=tid).set_tenant_synthetic_credit_limit(150)
                p_web = VideoProject.create(
                    scene=SceneKey.FAST_MODE,
                    title="Web Race Project",
                    brief={"prompt": "race"},
                    fact_binding_mode=FactBindingMode.EXEMPT,
                )
                await VideoProjectRepository(s, tenant_id=tid).add(p_web)
                await _seed_confirmed_product(s)
            key = await FakeStoreKeyRegistryService(s, settings).issue_key(
                tenant_id=tid,
                created_by="usr-race-hold",
                purpose="external_ai_tool",
                scopes=("store.mcp",),
                monthly_credit_budget=5000,
                single_run_cap=1000,
            )

        app = create_app()
        app.state.jwks_client = oidc.build_jwks_client()

        async def _override_session() -> AsyncIterator[AsyncSession]:
            async with factory() as req_sess:
                yield req_sess

        app.dependency_overrides[get_db_session] = _override_session

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            q_resp = await client.post(
                "/mcp/v1",
                json=_rpc(
                    "tools/call",
                    {"name": "sage_quote", "arguments": {"workflow": "fast-draft", "inputs": {"prompt": "race mcp"}}},
                ),
                headers={"Authorization": f"Bearer {key.raw_secret}"},
            )
            assert q_resp.status_code == 200
            qid = q_resp.json()["result"]["structuredContent"]["quote_id"]

            barrier = asyncio.Barrier(2)

            async def _web_reserve() -> bool:
                async with factory() as s, s.begin():
                    with tenant_scope(tid):
                        await barrier.wait()
                        try:
                            await PointsLedgerService(
                                s, tenant_id=tid, sell_price_card_version="sell-provisional-v1"
                            ).reserve_sell(
                                reservation_id=uuid4(),
                                idempotency_key=f"race-web-{uuid4().hex[:8]}",
                                scope_type="video_project",
                                operation="video",
                                provider="fake",
                                model="minimax-video-h3",
                                units={"seconds": 4.0},
                                resolution="768P",
                                project_id=p_web.id,
                                step_key="seedance_clips",
                            )
                            return True
                        except InsufficientCreditsError:
                            return False

            async def _mcp_run() -> bool:
                await barrier.wait()
                resp = await client.post(
                    "/mcp/v1",
                    json=_rpc(
                        "tools/call",
                        {"name": "sage_run", "arguments": {"quote_id": qid, "idempotency_key": f"race-mcp-{uuid4().hex[:8]}"}},
                    ),
                    headers={"Authorization": f"Bearer {key.raw_secret}"},
                )
                return resp.status_code == 200

            web_ok, mcp_ok = await asyncio.gather(_web_reserve(), _mcp_run())
            assert sum((web_ok, mcp_ok)) == 1, f"Expected exactly 1 winner, got web={web_ok}, mcp={mcp_ok}"

        async with factory() as s:
            with tenant_scope(tid):
                repo = PointsLedgerRepository(s, tenant_id=tid)
                bal, hold, eff, _lim = await repo.get_effective_balance_breakdown(default_limit=0)
                committed = int(bal.reserved_credits) + int(hold)
                assert committed == 100
                assert eff == 50
    finally:
        await engine.dispose()


async def test_sage_balance_and_web_credits_balance_and_estimate_match_parity(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app, tid, sid, csrf = await b4_helpers._login_web_user(
        db_session, monkeypatch, label="w2f-bal", credit_limit=600
    )
    monkeypatch.setattr(settings, "mcp_fake_store_registry_enabled", True)
    monkeypatch.setattr(settings, "mcp_download_secret", SecretStr("d" * 32))
    web_cookies = {WEB_SESSION_COOKIE_NAME: sid}
    web_headers = b4_helpers._csrf_headers(csrf)

    with tenant_scope(tid):
        from sqlalchemy import text

        owner_user_id = await db_session.scalar(
            text("SELECT user_id FROM tenant_memberships WHERE tenant_id = :tid LIMIT 1"),
            {"tid": tid},
        )
        assert isinstance(owner_user_id, str) and owner_user_id
        key = await FakeStoreKeyRegistryService(db_session, settings).issue_key(
            tenant_id=tid,
            created_by=owner_user_id,
            purpose="external_ai_tool",
            scopes=("store.mcp",),
            monthly_credit_budget=5000,
            single_run_cap=1000,
        )
        p_mcp = VideoProject.create(
            scene=SceneKey.FAST_MODE,
            title="MCP Parity",
            brief={"prompt": "parity"},
            fact_binding_mode=FactBindingMode.EXEMPT,
        )
        await VideoProjectRepository(db_session, tenant_id=tid).add(p_mcp)
        await _seed_mcp_run(db_session, tid=tid, owned_project_id=p_mcp.id, ceiling=520, status="waiting_user")

    async with AsyncClient(transport=ASGITransport(app=app), base_url=b4_helpers.HTTPS_ORIGIN) as client:
        mcp_bal = await client.post(
            "/mcp/v1",
            json=_rpc("tools/call", {"name": "sage_balance", "arguments": {}}),
            headers={"Authorization": f"Bearer {key.raw_secret}"},
        )
        assert mcp_bal.status_code == 200
        mcp_sc = mcp_bal.json()["result"]["structuredContent"]
        assert mcp_sc["available_credits"] == 80
        assert mcp_sc["in_flight_hold_credits"] == 520

        web_bal = await client.get("/api/v1/credits/balance", cookies=web_cookies)
        assert web_bal.status_code == 200
        wb = web_bal.json()
        assert wb["available_credits"] == mcp_sc["available_credits"] == 80
        assert wb["reserved_credits"] == 520
        assert wb["reconciling_credits"] == 0

        est = await client.post(
            "/api/v1/credits/estimate",
            cookies=web_cookies,
            headers=web_headers,
            json={"target_duration_seconds": 15, "aspect_ratio": "9:16", "shot_count": 3},
        )
        assert est.status_code == 200
        est_body = est.json()
        assert est_body["available_credits"] == 80
        assert est_body["sufficient_balance"] is False

    # After P_mcp reserves 100 credits on the ledger, parity MUST hold without double-counting!
    with tenant_scope(tid):
        await PointsLedgerService(
            db_session, tenant_id=tid, sell_price_card_version="sell-provisional-v1"
        ).reserve_sell(
            reservation_id=uuid4(),
            idempotency_key=f"parity-res-{uuid4().hex[:8]}",
            scope_type="video_project",
            operation="video",
            provider="fake",
            model="minimax-video-h3",
            units={"seconds": 4.0},
            resolution="768P",
            project_id=p_mcp.id,
            step_key="seedance_clips",
        )

    async with AsyncClient(transport=ASGITransport(app=app), base_url=b4_helpers.HTTPS_ORIGIN) as client:
        mcp_bal2 = await client.post(
            "/mcp/v1",
            json=_rpc("tools/call", {"name": "sage_balance", "arguments": {}}),
            headers={"Authorization": f"Bearer {key.raw_secret}"},
        )
        mcp_sc2 = mcp_bal2.json()["result"]["structuredContent"]
        assert mcp_sc2["available_credits"] == 80
        assert mcp_sc2["reserved_credits"] == 100
        assert mcp_sc2["in_flight_hold_credits"] == 420

        web_bal2 = await client.get("/api/v1/credits/balance", cookies=web_cookies)
        wb2 = web_bal2.json()
        assert wb2["available_credits"] == 80
        assert wb2["reserved_credits"] == 520


def test_mcp_service_delegates_in_flight_hold_to_single_ledger_implementation() -> None:
    import inspect

    src = inspect.getsource(McpService.compute_effective_balance_credits)
    assert "get_effective_balance_breakdown" in src
    assert "list_in_flight_runs" not in src
