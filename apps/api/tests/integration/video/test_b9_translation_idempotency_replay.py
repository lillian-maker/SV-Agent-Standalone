"""Integration tests for B9 legacy fix #1: translation & reserve_sell idempotency replay."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, text

from app.adapters.db.points_ledger_models import PointsLedgerEntryRecord
from app.adapters.db.tenant_guard import tenant_scope
from app.api.routes import studio_avatar_dubbing as b9_routes
from app.application.points_ledger import PointsLedgerService
from app.domain.identity.web_session import WEB_SESSION_COOKIE_NAME
from app.ports.translation_provider import (
    TranslatedSegment,
    TranslationRequest,
    TranslationResult,
    TranslationUsage,
)
from app.settings import settings
from tests.integration.api.test_studio_b3_features import (
    HTTPS_ORIGIN,
    _csrf,
    _seed_and_login_tenant,
    _setup_committed_app,
)
from tests.integration.video.test_b9_multilingual_dubbing_e2e import (
    _seed_product_for_tenant,
)


class _GatedTranslationProvider:
    provider_label = "fake-translation"

    def __init__(self) -> None:
        self.calls = 0
        self.entered = asyncio.Event()
        self.release = asyncio.Event()

    async def translate(self, request: TranslationRequest) -> TranslationResult:
        self.calls += 1
        self.entered.set()
        await self.release.wait()
        return TranslationResult(
            provider=self.provider_label,
            model=request.model,
            source_locale=request.source_locale,
            target_locale=request.target_locale,
            segments=[
                TranslatedSegment(
                    segment_id=seg.segment_id,
                    text="Gentle comfort for sensitive skin",
                    fact_id=seg.fact_id,
                )
                for seg in request.segments
            ],
            usage=TranslationUsage(prompt_tokens=20, completion_tokens=30, characters=33),
        )


class _FastTranslationProvider:
    provider_label = "fake-translation"

    def __init__(self) -> None:
        self.calls = 0

    async def translate(self, request: TranslationRequest) -> TranslationResult:
        self.calls += 1
        return TranslationResult(
            provider=self.provider_label,
            model=request.model,
            source_locale=request.source_locale,
            target_locale=request.target_locale,
            segments=[
                TranslatedSegment(
                    segment_id=seg.segment_id,
                    text="Gentle comfort for sensitive skin",
                    fact_id=seg.fact_id,
                )
                for seg in request.segments
            ],
            usage=TranslationUsage(prompt_tokens=20, completion_tokens=30, characters=33),
        )


async def test_translation_serial_replay_and_body_conflict(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "studio_feature_avatar_dubbing", True)
    app, factory, engine, oidc = await _setup_committed_app(monkeypatch)
    tid, _bid, _sub, sid, csrf = await _seed_and_login_tenant(
        app, factory, oidc, label="w4f1trser"
    )
    prod_id, _snap_id, _fact_id = await _seed_product_for_tenant(factory, tid)
    fast = _FastTranslationProvider()
    monkeypatch.setattr(b9_routes, "build_translation_provider", lambda _cfg: fast)
    try:
        idem_key = f"w4f1-ser-{uuid4().hex}"
        async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
            client.cookies.set(WEB_SESSION_COOKIE_NAME, sid)
            r1 = await client.post(
                f"/api/v1/products/{prod_id}/fact-translations/generate",
                headers=_csrf(csrf, idem=idem_key),
                json={"target_locale": "en-US", "target_region": "US"},
            )
            assert r1.status_code == 201

            r2 = await client.post(
                f"/api/v1/products/{prod_id}/fact-translations/generate",
                headers=_csrf(csrf, idem=idem_key),
                json={"target_locale": "en-US", "target_region": "US"},
            )
            assert r2.status_code == 201
            assert r2.json() == r1.json()

            r3 = await client.post(
                f"/api/v1/products/{prod_id}/fact-translations/generate",
                headers=_csrf(csrf, idem=idem_key),
                json={"target_locale": "en-US", "target_region": "CN"},
            )
            assert r3.status_code == 409
            assert r3.json()["code"] == "IDEMPOTENCY_CONFLICT"

        assert fast.calls == 1
        async with factory() as s:
            entries = list(
                (
                    await s.scalars(
                        select(PointsLedgerEntryRecord).where(
                            PointsLedgerEntryRecord.tenant_id == tid,
                            PointsLedgerEntryRecord.operation == "translation",
                        )
                    )
                ).all()
            )
        assert [e.entry_type for e in entries] == ["reserve", "settle"]
    finally:
        await engine.dispose()


async def test_translation_concurrent_in_flight_replay_returns_409_not_500(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "studio_feature_avatar_dubbing", True)
    app, factory, engine, oidc = await _setup_committed_app(monkeypatch)
    tid, _bid, _sub, sid, csrf = await _seed_and_login_tenant(
        app, factory, oidc, label="w4f1trconc"
    )
    prod_id, _snap_id, _fact_id = await _seed_product_for_tenant(factory, tid)
    gated = _GatedTranslationProvider()
    monkeypatch.setattr(b9_routes, "build_translation_provider", lambda _cfg: gated)
    try:
        idem_key = f"w4f1-conc-{uuid4().hex}"
        payload = {"target_locale": "en-US", "target_region": "US"}

        async def _send_first():
            async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as c1:
                c1.cookies.set(WEB_SESSION_COOKIE_NAME, sid)
                return await c1.post(
                    f"/api/v1/products/{prod_id}/fact-translations/generate",
                    headers=_csrf(csrf, idem=idem_key),
                    json=payload,
                )

        task_a = asyncio.create_task(_send_first())
        await asyncio.wait_for(gated.entered.wait(), timeout=5.0)

        # Second request arrives on a separate client/session while first is mid-provider-call.
        async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as c2:
            c2.cookies.set(WEB_SESSION_COOKIE_NAME, sid)
            r_b = await c2.post(
                f"/api/v1/products/{prod_id}/fact-translations/generate",
                headers=_csrf(csrf, idem=idem_key),
                json=payload,
            )

        assert r_b.status_code == 409, r_b.text
        assert r_b.json()["code"] == "IDEMPOTENCY_CONFLICT"

        gated.release.set()
        r_a = await asyncio.wait_for(task_a, timeout=5.0)
        assert r_a.status_code == 201, r_a.text

        # Serial replay after completion MUST return the original 201 response.
        async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as c3:
            c3.cookies.set(WEB_SESSION_COOKIE_NAME, sid)
            r_c = await c3.post(
                f"/api/v1/products/{prod_id}/fact-translations/generate",
                headers=_csrf(csrf, idem=idem_key),
                json=payload,
            )
        assert r_c.status_code == 201
        assert r_c.json() == r_a.json()
        assert gated.calls == 1

        async with factory() as s:
            reserves = list(
                (
                    await s.scalars(
                        select(PointsLedgerEntryRecord).where(
                            PointsLedgerEntryRecord.tenant_id == tid,
                            PointsLedgerEntryRecord.operation == "translation",
                            PointsLedgerEntryRecord.entry_type == "reserve",
                        )
                    )
                ).all()
            )
            settles = list(
                (
                    await s.scalars(
                        select(PointsLedgerEntryRecord).where(
                            PointsLedgerEntryRecord.tenant_id == tid,
                            PointsLedgerEntryRecord.operation == "translation",
                            PointsLedgerEntryRecord.entry_type == "settle",
                        )
                    )
                ).all()
            )
        assert len(reserves) == 1
        assert len(settles) == 1
    finally:
        gated.release.set()
        await engine.dispose()


async def test_translation_replay_after_crash_reserve_returns_409_not_500(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "studio_feature_avatar_dubbing", True)
    app, factory, engine, oidc = await _setup_committed_app(monkeypatch)
    tid, _bid, _sub, sid, csrf = await _seed_and_login_tenant(
        app, factory, oidc, label="w4f1trcrash"
    )
    prod_id, _snap_id, _fact_id = await _seed_product_for_tenant(factory, tid)
    fast = _FastTranslationProvider()
    monkeypatch.setattr(b9_routes, "build_translation_provider", lambda _cfg: fast)
    try:
        idem_key = f"w4f1-crash-{uuid4().hex}"
        async with factory() as s, s.begin():
            with tenant_scope(tid):
                await PointsLedgerService(
                    s, tenant_id=tid, sell_price_card_version="sell-provisional-v3"
                ).repository.append_entry(
                    entry_id=uuid4(),
                    reservation_id=uuid4(),
                    idempotency_key=f"translation:{idem_key}"[:128],
                    entry_type="reserve",
                    scope_type="standalone",
                    operation="translation",
                    provider="fake-translation",
                    model="fake-translation-v1",
                    price_card_version="synthetic-2026-12-v1",
                    pricing_mode="synthetic",
                    live_charge_applied=False,
                    credits=15,
                    estimated_cost_cny=Decimal("0.050000"),
                    cost_per_credit_cny=Decimal("0.003333"),
                    units={"prompt_tokens": 20, "completion_tokens": 20, "target_locale": "en-US"},
                    outcome="reserved",
                    step_key="b9_fact_translation",
                    pricing_kind="sell",
                    sell_price_card_version="sell-provisional-v3",
                    provisional=True,
                    created_at=datetime.now(UTC),
                )

        async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
            client.cookies.set(WEB_SESSION_COOKIE_NAME, sid)
            resp = await client.post(
                f"/api/v1/products/{prod_id}/fact-translations/generate",
                headers=_csrf(csrf, idem=idem_key),
                json={"target_locale": "en-US", "target_region": "US"},
            )
        assert resp.status_code == 409, resp.text
        assert resp.json()["code"] == "IDEMPOTENCY_CONFLICT"
        assert fast.calls == 0

        async with factory() as s:
            reserves = list(
                (
                    await s.scalars(
                        select(PointsLedgerEntryRecord).where(
                            PointsLedgerEntryRecord.tenant_id == tid,
                            PointsLedgerEntryRecord.operation == "translation",
                            PointsLedgerEntryRecord.entry_type == "reserve",
                        )
                    )
                ).all()
            )
        assert len(reserves) == 1
    finally:
        await engine.dispose()


async def test_reserve_sell_concurrent_same_key_and_same_reservation_idempotency() -> None:
    import os

    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from sqlalchemy.pool import NullPool

    from app.application.points_ledger import LedgerIdempotencyConflictError

    db_url = os.environ.get("SV_CONCURRENCY_TEST_DATABASE_URL") or os.environ["TEST_DATABASE_URL"]
    engine = create_async_engine(db_url, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    tid = uuid4()
    now = datetime.now(UTC)
    try:
        async with factory() as s, s.begin():
            await s.execute(
                text(
                    "INSERT INTO tenants (id, kind, name, status) "
                    "VALUES (:id, 'organization', 'W4F1 Ledger', 'active')"
                ),
                {"id": tid},
            )
            await s.execute(
                text(
                    "INSERT INTO tenant_points_accounts "
                    "(tenant_id, synthetic_credit_limit, updated_at) "
                    "VALUES (:id, 10000, :now)"
                ),
                {"id": tid, "now": now},
            )

        shared_key = f"translation:race-{uuid4().hex}"

        async def _try_reserve(res_id):
            async with factory() as s, s.begin():
                with tenant_scope(tid):
                    return await PointsLedgerService(
                        s,
                        tenant_id=tid,
                        sell_price_card_version="sell-provisional-v3",
                    ).reserve_sell(
                        reservation_id=res_id,
                        idempotency_key=shared_key,
                        scope_type="standalone",
                        operation="translation",
                        provider="fake-translation",
                        model="fake-translation-v1",
                        units={"prompt_tokens": 10, "completion_tokens": 10, "target_locale": "en-US"},
                    )

        res1_id, res2_id = uuid4(), uuid4()
        results = await asyncio.gather(
            _try_reserve(res1_id),
            _try_reserve(res2_id),
            return_exceptions=True,
        )
        ok = [r for r in results if not isinstance(r, BaseException)]
        conflicts = [r for r in results if isinstance(r, LedgerIdempotencyConflictError)]
        other_errs = [
            r
            for r in results
            if isinstance(r, BaseException) and not isinstance(r, LedgerIdempotencyConflictError)
        ]
        assert other_errs == []
        assert len(ok) == 1
        assert len(conflicts) == 1
        assert conflicts[0].code == "IDEMPOTENCY_CONFLICT"

        # Same idempotency_key AND same reservation_id returns existing entry idempotently.
        winner_entry = ok[0][0]
        replay_entry, _q, _sq = await _try_reserve(winner_entry.reservation_id)
        assert replay_entry.id == winner_entry.id

        async with factory() as s:
            rows = list(
                (
                    await s.scalars(
                        select(PointsLedgerEntryRecord).where(
                            PointsLedgerEntryRecord.tenant_id == tid,
                            PointsLedgerEntryRecord.idempotency_key == shared_key,
                        )
                    )
                ).all()
            )
        assert len(rows) == 1
    finally:
        await engine.dispose()
